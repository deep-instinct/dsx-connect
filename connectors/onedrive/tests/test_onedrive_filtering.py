import pytest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import connectors.onedrive.onedrive_connector as od
from shared.models.connector_models import ScanRequestModel
from shared.models.status_responses import StatusResponse, StatusResponseEnum


@pytest.mark.asyncio
async def test_full_scan_filters(monkeypatch):
    # Fake recursive iterator returning files with paths
    async def fake_iter(base):
        yield {"id": "1", "path": "root/sub1/a.txt"}
        yield {"id": "2", "path": "root/sub1/deep/b.txt"}
        yield {"id": "3", "path": "root/sub2/c.txt"}

    calls = []

    async def fake_scan(req: ScanRequestModel):
        calls.append((req.location, req.metainfo))
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="ok")

    orig_base = od.config.resolved_asset_base
    orig_filter = od.config.filter
    orig_asset = od.config.asset
    od.config.resolved_asset_base = "root"
    od.config.filter = "sub1/*"
    od.config.asset = ""
    monkeypatch.setattr(od.client, "iter_files_recursive", fake_iter)
    monkeypatch.setattr(od.connector, "scan_file_request", fake_scan)

    try:
        resp = await od.full_scan_handler()
        assert resp.status.value == "success"
        assert [c[0] for c in calls] == ["1"]
        assert [c[1] for c in calls] == ["root/sub1/a.txt"]
    finally:
        od.config.resolved_asset_base = orig_base
        od.config.filter = orig_filter
        od.config.asset = orig_asset
