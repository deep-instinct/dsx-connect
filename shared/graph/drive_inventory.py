"""Paged inventory for independently deployed, single-drive Graph connectors.

Continuation state is authenticated and bound to the tenant, drive, configured
root, operation and filters. Each request does bounded Graph work; a page can be
empty and still have a continuation cursor.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import httpx

from shared.graph.cursors import encode_cursor, decode_cursor, InvalidCursor
from shared.file_ops import relpath_matches_filter
from shared.auth.contracts import AuthenticationError
from shared.models.connector_models import (
    AssetDiscoveryItem, AssetDiscoveryResponse, ObjectListingItem, ObjectListingResponse,
)


class InventoryInputError(ValueError):
    pass


def normalize_path(value: str) -> str:
    path = value.strip().strip("/")
    if any(part in {".", ".."} for part in path.split("/")) or "\\" in path:
        raise InventoryInputError("invalid_path")
    return path


def within(path: str, root: str) -> bool:
    return not root or path == root or path.startswith(root + "/")


def matches(value: str, mode: str | None, needle: str | None) -> bool:
    value, needle = value.casefold(), (needle or "").strip().casefold()
    mode = (mode or "").strip().lower().replace("-", "_")
    if not needle or not mode:
        return True
    if mode in {"begins_with", "starts_with", "prefix"}:
        return value.startswith(needle)
    if mode in {"ends_with", "suffix"}:
        return value.endswith(needle)
    if mode in {"contains", "substring"}:
        return needle in value
    raise InventoryInputError("unsupported_filter_mode")


@dataclass
class DriveInventory:
    client: object
    provider: str
    tenant_id: str
    drive_id: str
    root: str
    label: str
    cursor_key: str
    file_filter: str = ""
    max_requests: int = 10
    discovery_base: str = ""

    def __post_init__(self):
        self.root = normalize_path(self.root)
        if not self.tenant_id or not self.drive_id or not self.cursor_key:
            raise InventoryInputError("configured_drive_not_set")

    @property
    def prefix(self):
        return f"{self.provider}://{quote(self.tenant_id, safe='')}/{quote(self.drive_id, safe='')}"

    def selector(self, path):
        return self.prefix + "/" + quote(path, safe="/")

    def scope_path(self, scope):
        # Existing configured paths are accepted for backwards compatibility.
        if "://" in scope:
            if scope == self.prefix:
                path = ""
            elif scope.startswith(self.prefix + "/"):
                path = normalize_path(unquote(scope[len(self.prefix) + 1:]))
            else:
                raise InventoryInputError("scope_not_served_by_connector")
        else:
            path = normalize_path(scope) if scope else self.root
        if not within(path, self.root):
            raise InventoryInputError("scope_outside_configured_root")
        return path

    def item_url(self, path):
        address = "root:/" + quote(path, safe="/") + ":" if path else "root"
        return self.client.graph_url(f"drives/{quote(self.drive_id, safe='')}/{address}")

    def children_url(self, path, limit):
        return self.item_url(path) + "/children?$select=id,name,folder,file,size,eTag,lastModifiedDateTime,remoteItem,deleted&$top=" + str(min(limit, 200))

    def validate_url(self, url):
        expected = urlsplit(self.client.graph_url(f"drives/{quote(self.drive_id, safe='')}/"))
        actual = urlsplit(url)
        # Graph may return literal reserved characters (such as ! in drive IDs)
        # even when the request encoded them. Compare decoded path segments so
        # equivalent IDs match without weakening the origin or drive boundary.
        expected_parts = [unquote(part) for part in expected.path.rstrip("/").split("/")]
        actual_parts = [unquote(part) for part in actual.path.split("/")]
        if ((actual.scheme, actual.netloc) != (expected.scheme, expected.netloc)
                or actual_parts[:len(expected_parts)] != expected_parts
                or len(actual_parts) <= len(expected_parts)
                or any(part in {".", ".."} or "/" in part or "\\" in part for part in actual_parts)
                or actual.fragment):
            raise InventoryInputError("invalid_graph_continuation")

    async def get(self, url):
        self.validate_url(url)
        session = await self.client.get_client()
        response = await session.get(url, headers=await self.client.auth_headers())
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise InventoryInputError("invalid_graph_response")
        return payload

    def binding(self, operation, scope, mode=None, needle=None):
        return [self.provider, self.tenant_id, self.drive_id, self.root, self.file_filter,
                operation, scope, mode, needle]

    def encode(self, state, binding):
        try:
            return encode_cursor(state, binding, self.cursor_key)
        except InvalidCursor as exc:
            raise InventoryInputError(str(exc)) from None

    def decode(self, cursor, binding):
        try:
            return decode_cursor(cursor, binding, self.cursor_key)
        except InvalidCursor as exc:
            raise InventoryInputError(str(exc)) from None

    async def walk(self, state, *, limit, recursive, include, root, emit_folders=False, descend=None):
        """Depth-first children traversal; retain page offsets if Graph exceeds $top."""
        output = []
        requests = 0
        while state["stack"] and len(output) < limit and requests < self.max_requests:
            frame = state["stack"][-1]
            page = await self.get(frame["url"])
            requests += 1
            items = page.get("value")
            if not isinstance(items, list):
                raise InventoryInputError("invalid_graph_response")
            descended = False
            while frame["offset"] < len(items) and len(output) < limit:
                item = items[frame["offset"]]
                frame["offset"] += 1
                name = item.get("name") or ""
                if not name or "/" in name or "\\" in name or name in {".", ".."}:
                    continue
                path = (frame["path"] + "/" + name).strip("/")
                # Remote shortcuts can point outside this drive or configured root.
                if item.get("deleted") is not None or item.get("remoteItem") is not None:
                    continue
                if "folder" in item and recursive:
                    if descend is not None and not descend(path):
                        continue
                    if emit_folders:
                        accepted = include(item, path, root)
                        if accepted is not None:
                            output.append(accepted)
                    state["stack"].append({"path": path, "url": self.children_url(path, limit), "offset": 0})
                    descended = True
                    break
                accepted = include(item, path, root)
                if accepted is not None:
                    output.append(accepted)
            if descended:
                continue
            if frame["offset"] == len(items):
                following = page.get("@odata.nextLink")
                if following:
                    self.validate_url(following)
                    if following == frame["url"]:
                        raise InventoryInputError("graph_cursor_did_not_advance")
                    frame.update(url=following, offset=0)
                else:
                    state["stack"].pop()
        return output

    def asset(self, path, *, configured=False):
        selector = self.selector(path)
        relative = path[len(self.root):].strip("/") if self.root else path
        name = self.label + (" / " + relative if relative else "")
        return AssetDiscoveryItem(id=selector, selector=selector, display_name=name,
                                  metadata={"provider": self.provider, "tenant_id": self.tenant_id,
                                            "drive_id": self.drive_id, "path": path,
                                            "discovery_path": "/".join(p for p in (self.discovery_base, path) if p),
                                            "configured_root": configured, "access_verified": True})

    async def discover(self, *, source="all", limit=100, cursor=None, mode=None, needle=None):
        if source not in {"all", "inventory_enumeration", "configured_asset"}:
            raise InventoryInputError("unsupported_source")
        if not 1 <= limit <= 1000:
            raise InventoryInputError("invalid_limit")
        matches("", mode, needle)  # Validate even on an empty drive.
        if source == "configured_asset":
            if cursor:
                raise InventoryInputError("invalid_cursor")
            asset = self.asset(self.root, configured=True)
            asset.metadata["access_verified"] = False
            return AssetDiscoveryResponse(asset_type="folder", source=source,
                                          assets=[asset] if matches(asset.display_name, mode, needle) else [])
        binding = self.binding("discovery:" + source, self.root, mode, needle)
        state = self.decode(cursor, binding) if cursor else {
            "stack": [{"path": self.root, "url": self.children_url(self.root, limit), "offset": 0}],
            "root_returned": False,
        }
        assets = []
        if not state["root_returned"]:
            item = await self.get(self.item_url(self.root))
            if "folder" not in item or "remoteItem" in item:
                raise InventoryInputError("configured_root_is_not_folder")
            state["root_returned"] = True
            asset = self.asset(self.root, configured=True)
            if source == "all" and matches(asset.display_name, mode, needle):
                assets.append(asset)

        def include(item, path, root):
            asset = self.asset(path)
            return asset if "folder" in item and matches(asset.display_name, mode, needle) else None

        if len(assets) < limit:
            assets += await self.walk(state, limit=limit - len(assets), recursive=False, include=include, root=self.root)
        return AssetDiscoveryResponse(asset_type="folder", source=source, assets=assets,
                                      next_cursor=self.encode(state, binding) if state["stack"] else None)

    async def objects(self, *, scope="", limit=1000, cursor=None, protection_policy=None, restriction=""):
        if not 1 <= limit <= 5000:
            raise InventoryInputError("invalid_limit")
        path = self.scope_path(scope)
        from shared.protection.filters import EffectiveSelection
        selection = EffectiveSelection(protection_policy, restriction) if protection_policy is not None or restriction else None
        binding = self.binding("objects", path)
        binding += ["rsync-filter-v3", protection_policy or {}, restriction]
        state = self.decode(cursor, binding) if cursor else {
            "stack": [{"path": path, "url": self.children_url(path, limit), "offset": 0}],
        }

        def include(item, item_path, root):
            relative = item_path[len(self.root):].strip("/") if self.root else item_path
            if "file" not in item or not item.get("id") or not relpath_matches_filter(relative, self.file_filter):
                return None
            scope_relative = item_path[len(path):].strip("/") if path else item_path
            if selection is not None and not selection.allows(scope_relative, repository_path=self.selector(item_path)):
                return None
            location = (f"spitem://{quote(self.tenant_id, safe='')}/{quote(self.drive_id, safe='')}/{quote(item['id'], safe='')}"
                        if getattr(self.client, "tenant_inventory_enabled", False) else item["id"])
            return ObjectListingItem(identity=self.selector(item_path), location=location,
                                     display_name=item_path, size_in_bytes=item.get("size"),
                                     metadata={"provider": self.provider, "tenant_id": self.tenant_id,
                                               "drive_id": self.drive_id, "path": item_path,
                                               "etag": item.get("eTag"), "last_modified": item.get("lastModifiedDateTime")})

        objects = await self.walk(
            state, limit=limit, recursive=True, include=include, root=path,
            descend=(lambda item_path: selection.traverses(
                item_path[len(path):].strip("/") if path else item_path,
                repository_path=self.selector(item_path))) if selection is not None else None)
        return ObjectListingResponse(scope=scope or self.selector(path), selection_applied=protection_policy is not None, objects=objects,
                                     next_cursor=self.encode(state, binding) if state["stack"] else None)


def inventory_error(exc):
    """Do not expose Graph response bodies, token acquisition errors or cursors."""
    if isinstance(exc, AuthenticationError):
        return "authentication_error", exc.code
    if isinstance(exc, InventoryInputError):
        if str(exc) == "configured_drive_not_set":
            return "not_configured", str(exc)
        if str(exc) == "sharepoint_rest_inventory_not_supported":
            return "unsupported", str(exc)
        return "error", str(exc)
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in {401, 403}:
            return "permission_denied", "graph_access_denied"
        if code == 429:
            return "error", "graph_throttled_retry_later"
        if code == 404:
            return "error", "graph_scope_not_found"
    return "error", "graph_inventory_failed"


async def discover_drive_assets(client, asset_type="folder", source="configured_asset", limit=100,
                                cursor=None, asset_filter_mode=None, asset_filter_value=None):
    kind = (asset_type or "folder").strip().lower()
    source = (source or "configured_asset").strip().lower()
    if ":" in kind:
        kind, source = kind.split(":", 1)
    # Older v2 control planes default unknown platforms to "bucket". This is
    # a request alias only; M365 inventory responses always identify folders.
    if kind not in {"asset", "folder", "folders", "bucket"} or source not in {"configured_asset", "inventory_enumeration", "all"}:
        return AssetDiscoveryResponse(asset_type=kind, source=source, status="unsupported",
                                      unsupported=True, message="unsupported_asset_type_or_source")
    try:
        inventory = await client.inventory()
        return await inventory.discover(source=source, limit=limit, cursor=cursor,
                                        mode=asset_filter_mode, needle=asset_filter_value)
    except Exception as exc:
        status, message = inventory_error(exc)
        return AssetDiscoveryResponse(asset_type="folder", source=source, status=status,
                                      unsupported=status == "unsupported", message=message)


async def list_drive_objects(client, scope="", limit=1000, cursor=None, *, protection_policy=None, restriction=""):
    try:
        inventory = await client.inventory(scope=scope) if getattr(client, "tenant_inventory_enabled", False) else await client.inventory()
        return await inventory.objects(scope=scope, limit=limit, cursor=cursor, protection_policy=protection_policy, restriction=restriction)
    except Exception as exc:
        status, message = inventory_error(exc)
        return ObjectListingResponse(scope=scope, status=status, unsupported=status == "unsupported", message=message)
