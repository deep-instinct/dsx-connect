"""Bounded SharePoint site -> library -> folder discovery, without file-content reads."""
from urllib.parse import quote, unquote, urlsplit
import hashlib
from shared.discovery.filters import DiscoveryFilter, normalize_path

from shared.graph.cursors import encode_cursor, decode_cursor, InvalidCursor
from shared.graph.drive_inventory import DriveInventory, InventoryInputError, matches
from shared.models.connector_models import AssetDiscoveryResponse


class SharePointInventory:
    def __init__(self, client, *, tenant_id, hostname, cursor_key, sites=(), include_folders=False, file_filter="", discovery_filter=""):
        self.client, self.tenant_id, self.hostname = client, tenant_id, hostname.lower()
        self.cursor_key, self.sites = cursor_key, list(sites)
        self.include_folders, self.file_filter = include_folders, file_filter
        self.discovery_rules = DiscoveryFilter(discovery_filter)
        self.discovery_binding = hashlib.sha256(discovery_filter.encode()).hexdigest()
        if not tenant_id or not hostname:
            raise InventoryInputError("tenant_or_hostname_not_set")

    async def get(self, url):
        expected, actual = urlsplit(self.client.graph_url("")), urlsplit(url)
        if (actual.scheme, actual.netloc) != (expected.scheme, expected.netloc) or not actual.path.startswith(expected.path) or actual.fragment:
            raise InventoryInputError("invalid_graph_continuation")
        response = await (await self.client.get_client()).get(url)
        response.raise_for_status()
        return response.json()

    def site_url(self, site):
        if site.startswith("https://"):
            url = urlsplit(site)
            if url.hostname != self.hostname or url.query or url.fragment or url.username or url.password or url.port:
                raise InventoryInputError("site_not_served_by_connector")
            path = unquote(url.path).rstrip("/")
            return self.client.graph_url(f"sites/{self.hostname}:" + quote(path, safe="/") if path else f"sites/{self.hostname}")
        return self.client.graph_url("sites/" + quote(site, safe=","))

    def serves_site(self, site):
        url = urlsplit(site.get("webUrl") or "")
        return url.hostname == self.hostname and not url.path.startswith("/contentstorage/")

    def site_path(self, site):
        return normalize_path(unquote(urlsplit(site.get("webUrl") or "").path))

    def discovery_site(self, site):
        return self.serves_site(site) and self.discovery_rules.allows(self.site_path(site))

    def drive_inventory(self, drive_id, label="", discovery_base=""):
        return DriveInventory(self.client, "sharepoint", self.tenant_id, drive_id, "", label,
                              self.cursor_key, file_filter=self.file_filter, max_requests=1, discovery_base=discovery_base)

    async def discover(self, *, source="all", limit=100, cursor=None, mode=None, needle=None):
        if source not in {"all", "inventory_enumeration"}:
            return AssetDiscoveryResponse(asset_type="folder", source=source, status="not_configured",
                                          message="tenant_mode_has_no_configured_library")
        if not 1 <= limit <= 1000:
            raise InventoryInputError("invalid_limit")
        matches("", mode, needle)
        binding = ["sharepoint-tenant", self.tenant_id, self.hostname, self.sites,
                   self.include_folders, self.discovery_binding, source, mode, needle]
        try:
            state = decode_cursor(cursor, binding, self.cursor_key) if cursor else {
                "sites_next": self.client.graph_url("sites?search=*&$top=100") if not self.sites else None,
                "seed_offset": 0, "sites": [], "site": None,
                "drives_next": None, "drives": [], "active": None,
            }
        except InvalidCursor as exc:
            raise InventoryInputError(str(exc)) from None
        assets, requests = [], 0
        while len(assets) < limit and requests < 4:
            active = state["active"]
            if active:
                inv = self.drive_inventory(active["id"], active["label"], active["discovery_path"])
                if not active["root_returned"]:
                    active["root_returned"] = True
                    asset = inv.asset("", configured=False)
                    asset.metadata.update(kind="document_library", site_id=active["site_id"])
                    if matches(asset.display_name, mode, needle):
                        assets.append(asset)
                if self.include_folders and len(assets) < limit:
                    def include(item, path, root):
                        if "folder" not in item:
                            return None
                        asset = inv.asset(path)
                        asset.metadata.update(kind="folder", site_id=active["site_id"])
                        return asset if self.discovery_rules.allows(asset.metadata["discovery_path"]) and matches(asset.display_name, mode, needle) else None
                    assets += await inv.walk(active, limit=limit-len(assets), recursive=True,
                                             include=include, root="", emit_folders=True)
                    requests += 1
                if not self.include_folders or not active["stack"]:
                    state["active"] = None
                elif len(assets) == limit:
                    break
                continue
            if state["drives"]:
                drive = state["drives"].pop(0)
                if not drive.get("id") or drive.get("driveType") != "documentLibrary":
                    continue
                label = state["site"]["name"] + " / " + drive.get("name", "Documents")
                discovery_path = "/".join(p for p in (state["site"]["path"], drive.get("name", "Documents")) if p)
                if not self.discovery_rules.allows(discovery_path):
                    continue
                inv = self.drive_inventory(drive["id"], label, discovery_path)
                state["active"] = {"id": drive["id"], "label": label,
                                   "site_id": state["site"]["id"], "discovery_path": discovery_path, "root_returned": False,
                                   "stack": [{"path": "", "url": inv.children_url("", limit), "offset": 0}]}
                continue
            if state["drives_next"]:
                url = state["drives_next"]
                page = await self.get(url); requests += 1
                if not isinstance(page.get("value"), list):
                    raise InventoryInputError("invalid_graph_response")
                state["drives"] = [{k: d.get(k) for k in ("id", "name", "driveType")} for d in page.get("value", [])]
                state["drives_next"] = page.get("@odata.nextLink")
                if state["drives_next"] == url:
                    raise InventoryInputError("graph_cursor_did_not_advance")
                continue
            if state["sites"]:
                state["site"] = state["sites"].pop(0)
                state["drives_next"] = self.client.graph_url("sites/" + quote(state["site"]["id"], safe=",") + "/drives?$top=100")
                continue
            if state["seed_offset"] < len(self.sites):
                site = await self.get(self.site_url(self.sites[state["seed_offset"]])); requests += 1
                state["seed_offset"] += 1
                if not self.serves_site(site):
                    raise InventoryInputError("site_not_served_by_connector")
                if self.discovery_site(site):
                    state["sites"] = [{"id": site["id"], "name": site.get("displayName") or site.get("name") or site["webUrl"], "path": self.site_path(site)}]
                continue
            if state["sites_next"]:
                url = state["sites_next"]
                page = await self.get(url); requests += 1
                if not isinstance(page.get("value"), list):
                    raise InventoryInputError("invalid_graph_response")
                state["sites"] = [{"id": s["id"], "name": s.get("displayName") or s.get("name") or s["webUrl"], "path": self.site_path(s)}
                                  for s in page.get("value", []) if self.discovery_site(s)]
                state["sites_next"] = page.get("@odata.nextLink")
                if state["sites_next"] == url:
                    raise InventoryInputError("graph_cursor_did_not_advance")
                continue
            break
        more = (state["active"] or state["drives"] or state["drives_next"] or state["sites"] or state["sites_next"]
                or state["seed_offset"] < len(self.sites))
        try:
            following = encode_cursor(state, binding, self.cursor_key) if more else None
        except InvalidCursor as exc:
            raise InventoryInputError(str(exc)) from None
        return AssetDiscoveryResponse(asset_type="folder", source=source, assets=assets, next_cursor=following)

    async def resolve_drive(self, selector):
        url = urlsplit(selector)
        parts = url.path.strip("/").split("/", 1)
        if url.scheme != "sharepoint" or unquote(url.netloc) != self.tenant_id or not parts[0] or url.query or url.fragment:
            raise InventoryInputError("scope_not_served_by_connector")
        drive_id = unquote(parts[0])
        drive = await self.get(self.client.graph_url("drives/" + quote(drive_id, safe="") + "?$select=id,name,webUrl,driveType,sharepointIds"))
        if drive.get("driveType") != "documentLibrary":
            raise InventoryInputError("scope_not_served_by_connector")
        # Verify host and explicit seed boundaries from Graph's site relationship,
        # rather than accepting an arbitrary drive ID embedded in a selector.
        site = await self.get(self.client.graph_url("drives/" + quote(drive_id, safe="") + "/list?$select=parentReference"))
        full_site_id = site.get("parentReference", {}).get("siteId")
        if not full_site_id:
            raise InventoryInputError("drive_site_relationship_missing")
        site = await self.get(self.client.graph_url("sites/" + quote(full_site_id, safe=",")))
        if not self.serves_site(site):
            raise InventoryInputError("scope_not_served_by_connector")
        if self.sites:
            allowed = False
            for seed in self.sites:
                if seed == full_site_id or seed.rstrip("/").lower() == site.get("webUrl", "").rstrip("/").lower():
                    allowed = True
                    break
            if not allowed:
                raise InventoryInputError("scope_outside_discovery_sites")
        discovery_path = "/".join(p for p in (self.site_path(site), drive.get("name", "Documents")) if p)
        return self.drive_inventory(drive_id, site.get("displayName", "") + " / " + drive.get("name", "Documents"), discovery_path)
