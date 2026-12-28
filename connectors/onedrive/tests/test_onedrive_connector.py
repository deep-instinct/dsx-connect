import pytest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import connectors.onedrive.onedrive_connector as od
from shared.models.connector_models import ScanRequestModel, ItemActionEnum
from shared.models.status_responses import StatusResponse, StatusResponseEnum
from starlette.responses import StreamingResponse


@pytest.mark.asyncio
async def test_repo_check_success(monkeypatch):
    async def fake_test_connection():
        return True

    monkeypatch.setattr(od.client, "test_connection", fake_test_connection)
    resp = await od.repo_check_handler()
    assert resp.status.value == "success"


@pytest.mark.asyncio
async def test_repo_check_failure(monkeypatch):
    async def fake_test_connection():
        return False

    monkeypatch.setattr(od.client, "test_connection", fake_test_connection)
    resp = await od.repo_check_handler()
    assert resp.status.value == "error"


@pytest.mark.asyncio
async def test_read_file_streams_content(monkeypatch):
    class DummyResp:
        async def aiter_bytes(self):
            yield b"chunk1"
            yield b"chunk2"

    async def fake_download(item_id):
        return DummyResp()

    monkeypatch.setattr(od.client, "download_file", fake_download)

    out = await od.read_file_handler(ScanRequestModel(location="abc", metainfo="file.txt"))
    assert isinstance(out, StreamingResponse)


@pytest.mark.asyncio
async def test_read_file_error_returns_status(monkeypatch):
    async def fake_download(item_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(od.client, "download_file", fake_download)

    out = await od.read_file_handler(ScanRequestModel(location="abc", metainfo="file.txt"))
    assert isinstance(out, StatusResponse)
    assert out.status.value == "error"


@pytest.mark.asyncio
async def test_item_action_delete_success(monkeypatch):
    orig_action = od.config.item_action
    od.config.item_action = ItemActionEnum.DELETE

    async def fake_delete(item_id: str):
        return None

    monkeypatch.setattr(od.client, "delete_file", fake_delete)
    try:
        resp = await od.item_action_handler(ScanRequestModel(location="abc", metainfo="file.txt"))
        assert resp.status.value == "success"
        assert resp.item_action == ItemActionEnum.DELETE
    finally:
        od.config.item_action = orig_action


@pytest.mark.asyncio
async def test_item_action_move_tag_uses_requested_destination(monkeypatch):
    orig_action = od.config.item_action
    orig_target = od.config.item_action_move_metainfo
    orig_base = od.config.resolved_asset_base
    od.config.item_action = ItemActionEnum.NOTHING
    od.config.item_action_move_metainfo = "fallback-target"
    od.config.resolved_asset_base = "root"

    calls = []

    async def fake_move(item_id: str, dest_folder: str, new_name=None, conflict_behavior="rename"):
        calls.append((item_id, dest_folder, new_name, conflict_behavior))
        return {"id": item_id}

    monkeypatch.setattr(od.client, "move_file", fake_move)
    try:
        resp = await od.item_action_handler(
            ScanRequestModel(
                location="abc",
                metainfo="file.txt",
                requested_action={
                    "type": "movetag",
                    "destination": {"path": "tenant-quarantine"},
                },
            )
        )
        assert resp.status.value == "success"
        assert resp.item_action == ItemActionEnum.MOVE_TAG
        assert "Tagging skipped" in resp.message
        assert calls == [("abc", "root/tenant-quarantine", None, "rename")]
    finally:
        od.config.item_action = orig_action
        od.config.item_action_move_metainfo = orig_target
        od.config.resolved_asset_base = orig_base


@pytest.mark.asyncio
async def test_item_action_move_with_filename(monkeypatch):
    orig_action = od.config.item_action
    od.config.item_action = ItemActionEnum.MOVE

    calls = []

    async def fake_move(item_id: str, dest_folder: str, new_name=None, conflict_behavior="rename"):
        calls.append((item_id, dest_folder, new_name))
        return {"id": item_id}

    monkeypatch.setattr(od.client, "move_file", fake_move)
    try:
        resp = await od.item_action_handler(
            ScanRequestModel(
                location="abc",
                metainfo="file.txt",
                requested_action={
                    "type": "move",
                    "destination": {"path": "quarantine", "filename": "file.txt_tagged"},
                },
            )
        )
        assert resp.status.value == "success"
        assert resp.item_action == ItemActionEnum.MOVE
        assert calls and calls[0][2] == "file.txt_tagged"
    finally:
        od.config.item_action = orig_action


@pytest.mark.asyncio
async def test_item_action_tag_requested_returns_not_supported(monkeypatch):
    orig_action = od.config.item_action
    od.config.item_action = ItemActionEnum.DELETE

    try:
        resp = await od.item_action_handler(
            ScanRequestModel(
                location="abc",
                metainfo="file.txt",
                requested_action={
                    "type": "tag",
                    "tags": {"Verdict": "Malicious"},
                },
            )
        )
        assert resp.status.value == "nothing"
        assert resp.item_action == ItemActionEnum.TAG
        assert "not supported" in resp.message
    finally:
        od.config.item_action = orig_action


@pytest.mark.asyncio
async def test_full_scan_enqueues(monkeypatch):
    async def fake_iter_files_recursive(path: str):
        yield {"id": "1", "name": "a.txt"}
        yield {"id": "2", "name": "b.txt"}

    calls = []

    async def fake_scan(req: ScanRequestModel):
        calls.append(req)
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="ok")

    monkeypatch.setattr(od.client, "iter_files_recursive", fake_iter_files_recursive)
    monkeypatch.setattr(od.connector, "scan_file_request", fake_scan)

    resp = await od.full_scan_handler()
    assert resp.status.value == "success"
    assert len(calls) == 2
    assert calls[0].location == "1"
    assert calls[1].location == "2"


@pytest.mark.asyncio
async def test_full_scan_enqueues_in_batches(monkeypatch):
    async def fake_iter_files_recursive(path: str):
        yield {"id": "1", "name": "a.txt"}
        yield {"id": "2", "name": "b.txt"}
        yield {"id": "3", "name": "c.txt"}

    calls = []

    async def fake_scan_batch(requests):
        calls.append(requests)
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="ok")

    monkeypatch.setattr(od.client, "iter_files_recursive", fake_iter_files_recursive)
    monkeypatch.setattr(od.connector, "scan_file_request_batch", fake_scan_batch)

    resp = await od.full_scan_handler(batch=True, batch_size=2)
    assert resp.status.value == "success"
    assert len(calls) == 2
    assert [req.location for req in calls[0]] == ["1", "2"]
    assert [req.location for req in calls[1]] == ["3"]


@pytest.mark.asyncio
async def test_full_scan_respects_limit(monkeypatch):
    async def fake_iter_files_recursive(path: str):
        for i in range(5):
            yield {"id": str(i), "name": f"f{i}.txt"}

    calls = []

    async def fake_scan(req: ScanRequestModel):
        calls.append(req)
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="ok")

    monkeypatch.setattr(od.client, "iter_files_recursive", fake_iter_files_recursive)
    monkeypatch.setattr(od.connector, "scan_file_request", fake_scan)

    resp = await od.full_scan_handler(limit=3)
    assert resp.status.value == "success"
    assert len(calls) == 3
