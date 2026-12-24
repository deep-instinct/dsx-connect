"""Poll Graph deltas only for enabled protected monitor scopes.

Discovery never queues scans. Checkpoints advance only after changed files have
been accepted by DSX. Delivery is at least once across retries.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import quote

from shared.protection.filters import EffectiveSelection
from shared.graph.drive import build_drive_item_path
from shared.graph.drive_inventory import InventoryInputError, within
from shared.file_ops import relpath_matches_filter
from shared.models.connector_models import ScanRequestModel


class SharePointScopeMonitor:
    def __init__(self, client_getter, scopes_getter, enqueue, state_directory, *, restriction=""):
        self.client_getter, self.scopes_getter, self.enqueue = client_getter, scopes_getter, enqueue
        self.restriction = restriction
        self.directory = Path(state_directory) / "sharepoint-deltas"

    def path(self, tenant, drive):
        digest = hashlib.sha256((tenant + ":" + drive).encode()).hexdigest()
        return self.directory / (digest + ".json")

    def save(self, path, url):
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"cursor": url}, stream)
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    async def poll_once(self):
        client = self.client_getter()
        groups = {}
        for scope in await self.scopes_getter():
            if not scope.get("enabled") or scope.get("mode") != "monitor":
                continue
            selector = scope["resource_selector"]
            inv = await client.inventory(scope=selector)
            group = groups.setdefault(inv.drive_id, {"inventory": inv, "scopes": []})
            selection = EffectiveSelection(scope.get("protection_policy", scope.get("post_scan_policy")), self.restriction)
            group["scopes"].append((scope["scope_id"], inv.scope_path(selector), selection))
        queued = 0
        for drive, group in groups.items():
            inv = group["inventory"]
            path = self.path(inv.tenant_id, drive)
            if not path.exists():
                page = await inv.get(client.graph_url(f"drives/{quote(drive, safe='')}/root/delta?token=latest"))
                cursor = page.get("@odata.deltaLink")
                if not cursor:
                    raise InventoryInputError("delta_checkpoint_missing")
                inv.validate_url(cursor)
                self.save(path, cursor)
                continue
            cursor = json.loads(path.read_text())["cursor"]
            for _ in range(4):
                page = await inv.get(cursor)
                batches = {}
                for item in page.get("value", []):
                    if "file" not in item or "deleted" in item or "remoteItem" in item or not item.get("id"):
                        continue
                    parent = item.get("parentReference") or {}
                    if parent.get("driveId") not in (None, drive):
                        continue
                    if not parent.get("path"):
                        # Do not commit a checkpoint when scope membership cannot
                        # be determined: doing so could silently lose a change.
                        raise InventoryInputError("delta_item_parent_path_missing")
                    item_path = build_drive_item_path(parent, item.get("name") or "")
                    matches = [(scope_id, root, selection) for scope_id, root, selection in group["scopes"] if within(item_path, root)]
                    if not matches or not relpath_matches_filter(item_path, inv.file_filter):
                        continue
                    scope_id, root, selection = max(matches, key=lambda value: len(value[1]))
                    relative = item_path[len(root):].strip("/") if root else item_path
                    if not selection.allows(relative, repository_path=inv.selector(item_path)):
                        continue
                    request = ScanRequestModel(
                        location=f"spitem://{quote(inv.tenant_id, safe='')}/{quote(drive, safe='')}/{quote(item['id'], safe='')}",
                        metainfo=inv.selector(item_path), size_in_bytes=item.get("size"), scan_source="connector_monitor",
                    )
                    batches.setdefault(scope_id, []).append(request)
                for requests in batches.values():
                    result = await self.enqueue(requests)
                    status = getattr(result.status, "value", result.status)
                    if status != "success":
                        raise InventoryInputError("monitor_enqueue_failed")
                    queued += len(requests)
                following = page.get("@odata.nextLink") or page.get("@odata.deltaLink")
                if not following:
                    raise InventoryInputError("delta_checkpoint_missing")
                inv.validate_url(following)
                if page.get("@odata.nextLink") == cursor:
                    raise InventoryInputError("graph_cursor_did_not_advance")
                self.save(path, following)
                cursor = following
                if not page.get("@odata.nextLink"):
                    break
        return queued
