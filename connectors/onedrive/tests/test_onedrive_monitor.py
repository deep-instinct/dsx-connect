import asyncio
import contextlib
from pathlib import Path
import sys
from uuid import uuid4

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import connectors.onedrive.onedrive_connector as od
from shared.models.connector_models import ConnectorInstanceModel, ConnectorStatusEnum
from shared.models.status_responses import StatusResponse, StatusResponseEnum


@pytest.fixture
def kv_store(monkeypatch):
    """In-memory replacement for the connector-state KV helpers."""
    store: dict[str, str] = {}

    async def fake_get(key: str):
        return store.get(key)

    async def fake_put(key: str, value: str):
        store[key] = value

    monkeypatch.setattr(od, "_kv_get", fake_get)
    monkeypatch.setattr(od, "_kv_put", fake_put)
    return store


@pytest.fixture
def scan_calls(monkeypatch):
    calls = []

    async def fake_scan(req):
        calls.append(req)
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="ok")

    monkeypatch.setattr(od.connector, "scan_file_request", fake_scan)
    return calls


def _delta_item(item_id: str, path: str, *, folder: bool = False) -> dict:
    item = {"id": item_id, "name": path.rsplit("/", 1)[-1], "path": path}
    if folder:
        item["folder"] = {"childCount": 0}
    else:
        item["file"] = {"mimeType": "text/plain"}
    return item


@pytest.fixture
def scope(monkeypatch):
    """Scope the connector to the 'Protected' base path."""
    monkeypatch.setattr(od.config, "asset", "Protected")
    monkeypatch.setattr(od.config, "resolved_asset_base", None)
    monkeypatch.setattr(od.config, "filter", "")


@pytest.mark.asyncio
async def test_initialize_delta_cursor_baselines_without_enqueue(kv_store, scan_calls, monkeypatch):
    calls = []

    async def fake_delta(cursor):
        calls.append(cursor)
        assert cursor is None
        return ([_delta_item("f1", "Protected/a.txt")], "cursor-1")

    monkeypatch.setattr(od.client, "delta_changes", fake_delta)

    await od._initialize_delta_cursor()

    assert kv_store[od._DELTA_STATE_KEY] == "cursor-1"
    assert calls == [None]
    assert scan_calls == []


@pytest.mark.asyncio
async def test_run_delta_sync_baselines_when_no_cursor(kv_store, scan_calls, monkeypatch, scope):
    async def fake_delta(cursor):
        assert cursor is None
        return ([_delta_item("f1", "Protected/a.txt")], "cursor-1")

    monkeypatch.setattr(od.client, "delta_changes", fake_delta)

    enqueued = await od._run_delta_sync(reason="monitor")

    assert enqueued == 0
    assert kv_store[od._DELTA_STATE_KEY] == "cursor-1"
    assert scan_calls == []


@pytest.mark.asyncio
async def test_run_delta_sync_enqueues_in_scope_only_and_persists_cursor(
    kv_store, scan_calls, monkeypatch, scope
):
    kv_store[od._DELTA_STATE_KEY] = "cursor-1"
    seen_cursors = []

    async def fake_delta(cursor):
        seen_cursors.append(cursor)
        return (
            [
                _delta_item("f1", "Protected/a.txt"),
                _delta_item("f2", "Other/b.txt"),
                _delta_item("d1", "Protected/sub", folder=True),
                _delta_item("f3", "Protected/deep/c.txt"),
            ],
            "cursor-2",
        )

    monkeypatch.setattr(od.client, "delta_changes", fake_delta)

    enqueued = await od._run_delta_sync(reason="monitor")

    assert seen_cursors == ["cursor-1"]
    assert enqueued == 2
    assert [c.location for c in scan_calls] == ["f1", "f3"]
    assert scan_calls[0].metainfo == "Protected/a.txt"
    assert kv_store[od._DELTA_STATE_KEY] == "cursor-2"


@pytest.mark.asyncio
async def test_run_delta_sync_existing_cursor_skips_baseline(kv_store, scan_calls, monkeypatch, scope):
    kv_store[od._DELTA_STATE_KEY] = "cursor-9"

    async def fake_delta(cursor):
        assert cursor == "cursor-9"
        return ([ _delta_item("f1", "Protected/a.txt") ], "cursor-10")

    monkeypatch.setattr(od.client, "delta_changes", fake_delta)

    await od._initialize_delta_cursor()
    # Baseline init must not overwrite an existing cursor.
    assert kv_store[od._DELTA_STATE_KEY] == "cursor-9"


@pytest.mark.asyncio
async def test_delta_expiry_resyncs_baseline_without_enqueue(kv_store, scan_calls, monkeypatch, scope):
    kv_store[od._DELTA_STATE_KEY] = "stale-cursor"
    calls = []

    def _http_error(status: int, code: str | None = None) -> httpx.HTTPStatusError:
        body = {"error": {"code": code or "", "message": "expired"}} if code else {}
        request = httpx.Request("GET", "https://graph.microsoft.com/v1.0/drives/x/root/delta")
        response = httpx.Response(status, json=body, request=request)
        return httpx.HTTPStatusError("err", request=request, response=response)

    async def fake_delta(cursor):
        calls.append(cursor)
        if cursor == "stale-cursor":
            raise _http_error(410)
        assert cursor is None
        return ([_delta_item("old", "Protected/old.txt")], "fresh-cursor")

    monkeypatch.setattr(od.client, "delta_changes", fake_delta)

    enqueued = await od._run_delta_sync(reason="monitor")

    assert enqueued == 0
    assert calls == ["stale-cursor", None]
    assert kv_store[od._DELTA_STATE_KEY] == "fresh-cursor"
    assert scan_calls == []


@pytest.mark.asyncio
async def test_delta_expiry_via_error_code_resyncs(kv_store, scan_calls, monkeypatch, scope):
    kv_store[od._DELTA_STATE_KEY] = "stale-cursor"
    calls = []

    def _http_error(status: int, code: str) -> httpx.HTTPStatusError:
        request = httpx.Request("GET", "https://graph.microsoft.com/v1.0/drives/x/root/delta")
        response = httpx.Response(status, json={"error": {"code": code}}, request=request)
        return httpx.HTTPStatusError("err", request=request, response=response)

    async def fake_delta(cursor):
        calls.append(cursor)
        if cursor == "stale-cursor":
            raise _http_error(400, "resyncRequired")
        return ([], "fresh-cursor")

    monkeypatch.setattr(od.client, "delta_changes", fake_delta)

    enqueued = await od._run_delta_sync(reason="monitor")

    assert enqueued == 0
    assert calls == ["stale-cursor", None]
    assert kv_store[od._DELTA_STATE_KEY] == "fresh-cursor"


@pytest.mark.asyncio
async def test_delta_sync_generic_failure_keeps_cursor(kv_store, scan_calls, monkeypatch, scope):
    kv_store[od._DELTA_STATE_KEY] = "cursor-1"

    async def fake_delta(cursor):
        raise RuntimeError("network down")

    monkeypatch.setattr(od.client, "delta_changes", fake_delta)

    enqueued = await od._run_delta_sync(reason="monitor")

    assert enqueued == 0
    assert kv_store[od._DELTA_STATE_KEY] == "cursor-1"
    assert scan_calls == []


@pytest.mark.asyncio
async def test_startup_starts_and_shutdown_stops_monitor(monkeypatch, kv_store, scan_calls, scope):
    async def fake_ensure_drive():
        return None

    async def fake_delta(cursor):
        return ([], "cursor-1")

    async def fake_close():
        return None

    monkeypatch.setattr(od.client, "_ensure_drive", fake_ensure_drive)
    monkeypatch.setattr(od.client, "delta_changes", fake_delta)
    monkeypatch.setattr(od.client, "close", fake_close)
    monkeypatch.setattr(od.config, "monitor", True)
    monkeypatch.setattr(od.config, "monitor_interval_seconds", 30)
    monkeypatch.setattr(od.config, "webhook_enabled", False)

    try:
        base = ConnectorInstanceModel(
            name="onedrive-connector",
            uuid=uuid4(),
            url="http://localhost:8660",
            status=ConnectorStatusEnum.READY,
        )
        await od.startup_event(base)
        assert od._monitor_task is not None
        assert not od._monitor_task.done()
        # Let the loop run its first iteration, then shut down.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        await od.shutdown_event()
        assert od._monitor_task is None
    finally:
        task = od._monitor_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        od._monitor_task = None
