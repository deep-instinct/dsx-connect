from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from dsx_connect_v2.app import create_app
from dsx_connect_v2.api.routes.ui import _scan_source_label
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.models import ConnectorInstanceRegister, IntegrationCreate, ProtectedScopeCreate
from dsx_connect_v2.jobs.models import BatchJobSubmitRequest, StageUpdateRequest
from dsx_connect_v2.version import DSX_CONNECT_VERSION


@pytest.fixture(autouse=True)
def force_memory_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "control_plane_backend", "memory")
    monkeypatch.setattr(settings, "job_bus_backend", "memory")


def test_scan_source_labels_gateway_submissions_as_application_submission() -> None:
    assert _scan_source_label("desktop_transfer") == "Application submission"
    assert _scan_source_label("file_gateway_api") == "Application submission"


def test_dashboard_history_uses_persisted_scans_and_validates_period() -> None:
    client = TestClient(create_app())
    assert client.post("/api/v1/ui/demo/seed").status_code == 200
    for days, buckets in [(1, 24), (7, 7), (30, 30)]:
        response = client.get(f"/api/v1/ui/dashboard/history?days={days}")
        assert response.status_code == 200
        data = response.json()
        assert len(data["series"]) == buckets
        assert data["total_scans"] == 3
        assert data["throughput_per_minute"] >= 0
        assert data["backlog"] >= 0
        assert "p95_seconds" in data["latency"]
        assert all("backlog" in bucket and "median_seconds" in bucket for bucket in data["series"])
        assert sum(b["benign"] for b in data["series"]) == 1
        assert sum(b["malicious"] for b in data["series"]) == 1
    assert client.get("/api/v1/ui/dashboard/history?days=365").status_code == 422


def test_operator_console_page_renders() -> None:
    client = TestClient(create_app())

    response = client.get("/api/v1/ui/")

    assert response.status_code == 200
    assert "DSX-Connect Operator Console" in response.text
    assert "DSX-Connect v2.0.0 Operator Console" not in response.text
    assert "Add Repository Connector" in response.text
    assert "Preconfigure a repository boundary before a runtime instance registers." in response.text
    assert 'id="connectors-table"' in response.text
    assert "function renderDataTable" in response.text
    assert 'href="/api/v1/ui-static/icons/dsx-connect-icon-squircle.svg"' in response.text
    assert 'src="/api/v1/ui-static/icons/dsx-connect-icon-squircle.svg"' in response.text
    assert 'href="/api/v1/ui-static/manifest.webmanifest"' in response.text
    assert 'class="rail-item" type="button" data-tab="assets"' in response.text
    assert 'id="connector-drawer"' in response.text
    assert 'id="protected-filter-source"' not in response.text
    assert 'id="refresh-protected-assets"' in response.text
    assert 'class="refresh-progress"' in response.text
    assert 'id="scan-results-poll-countdown"' not in response.text
    assert "Load Assets" not in response.text
    assert 'id="open-add-connector"' not in response.text
    assert "function reloadProtectedAssetsFromFilters" in response.text
    assert 'id="protected-filter-asset-value"' in response.text
    assert 'clearFilterButton("protected-filter-asset-value"' in response.text
    assert 'id="protected-filter-asset-mode"' not in response.text
    assert "function protectedConnectorFilterOptions" in response.text
    assert """'<option value="">all</option>'""" in response.text
    assert 'popovertarget="selected-scan-menu"' in response.text
    assert 'id="start-selected-scans" aria-label="Start selected scans">Start' in response.text
    assert 'id="stop-selected-scans" aria-label="Stop selected scans">Stop' in response.text
    assert 'id="clear-protected-filters"' in response.text
    assert 'data-action="scan-asset-scope"' in response.text
    assert "Cancel Full Scan" in response.text
    assert "Default Protected Entity" in response.text
    assert "Protected Entity" in response.text
    assert "set-default-protected-entity" in response.text
    assert "set-scope-protected-entity" in response.text
    assert "scanner-binding" in response.text
    assert "expand-toggle" not in response.text
    assert "View scan sample" not in response.text
    assert "Hide scan sample" not in response.text
    assert "toggle-scan-item-json" in response.text
    assert "Item Details" not in response.text
    assert "Raw JSON" not in response.text
    assert "Protection Profile Editor" in response.text
    assert "Default Protection Profile" in response.text
    assert 'id="protected-filter-type"' not in response.text
    assert 'id="create-policy"' in response.text
    assert 'id="policy-editor-drawer"' in response.text
    assert 'id="policy-editor-save"' in response.text
    assert 'id="policy-editor-cancel"' in response.text
    assert "Malicious detections take priority" in response.text
    assert "Detect Only" in response.text
    assert "Quarantine folder path" in response.text
    assert 'id="theme-mode"' not in response.text
    assert '<option value="operations">Operations</option>' not in response.text
    assert '<option value="security">Security Console</option>' not in response.text
    assert 'id="stat-dsxa"' in response.text
    assert 'dsxaStatus: "/api/v1/ui/dsxa/status"' in response.text


def test_operator_console_page_renders_at_root() -> None:
    client = TestClient(create_app())

    response = client.get("/")

    assert response.status_code == 200
    assert "DSX-Connect Operator Console" in response.text
    assert 'class="view" id="view-dashboard"' in response.text
    assert 'data-tab="dashboard" aria-selected="true"' in response.text
    assert 'class="view hidden" id="view-assets"' in response.text
    assert "Loading dashboard data…" in response.text
    assert 'dsxaStatus: "/api/v1/ui/dsxa/status"' in response.text


def test_operator_console_serves_icon_assets() -> None:
    client = TestClient(create_app())
    charts = client.get("/api/v1/ui-static/dashboard-charts.js")
    assert charts.status_code == 200
    assert "function renderDashboardUnderLoad" in charts.text

    svg_response = client.get("/api/v1/ui-static/icons/dsx-connect-icon-squircle.svg")
    png_response = client.get("/api/v1/ui-static/icons/dsx-connect-icon-squircle-32.png")
    manifest_response = client.get("/api/v1/ui-static/manifest.webmanifest")

    assert svg_response.status_code == 200
    assert "image/svg+xml" in svg_response.headers["content-type"]
    assert "<svg" in svg_response.text
    assert png_response.status_code == 200
    assert png_response.headers["content-type"] == "image/png"
    assert manifest_response.status_code == 200
    assert manifest_response.json()["short_name"] == "DSX-Connect"


def test_ui_meta_returns_display_version() -> None:
    client = TestClient(create_app())

    response = client.get("/api/v1/ui/meta")

    assert response.status_code == 200
    assert response.json() == {
        "product": "DSX-Connect",
        "version": DSX_CONNECT_VERSION,
        "display_name": f"DSX-Connect v{DSX_CONNECT_VERSION}",
        "scanner_protected_entity": None,
    }


def test_ui_dsxa_status_reports_stub(monkeypatch) -> None:
    monkeypatch.setattr(settings.scanner, "mode", "stub")
    monkeypatch.setattr(settings.scanner, "base_url", "")
    client = TestClient(create_app())

    response = client.get("/api/v1/ui/dsxa/status")

    assert response.status_code == 200
    assert response.json()["state"] == "stub"
    assert response.json()["label"] == "DSXA stub"


def test_ui_dsxa_status_reports_unreachable(monkeypatch) -> None:
    from urllib import error as urllib_error

    from dsx_connect_v2.api.routes import ui as ui_routes

    def fail_urlopen(*args, **kwargs):
        raise urllib_error.URLError("connection refused")

    monkeypatch.setattr(settings.scanner, "mode", "dsxa")
    monkeypatch.setattr(settings.scanner, "base_url", "http://scanner.local:15000")
    monkeypatch.setattr(ui_routes.urllib_request, "urlopen", fail_urlopen)
    client = TestClient(create_app())

    response = client.get("/api/v1/ui/dsxa/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "unreachable"
    assert payload["label"] == "DSXA can't reach"
    assert payload["endpoint"] == "http://scanner.local:15000/"


def test_ui_dsxa_status_reports_scheme_mismatch_when_http_answers(monkeypatch) -> None:
    from urllib import error as urllib_error

    from dsx_connect_v2.api.routes import ui as ui_routes

    class Response:
        status = 404

        def __enter__(self):
            raise urllib_error.HTTPError(
                url="http://scanner.local:15000/",
                code=404,
                msg="not found",
                hdrs=None,
                fp=None,
            )

        def __exit__(self, exc_type, exc, traceback):
            return False

    def fake_urlopen(request, *args, **kwargs):
        if request.full_url.startswith("https://"):
            raise urllib_error.URLError("_ssl.c:983: The handshake operation timed out")
        return Response()

    monkeypatch.setattr(settings.scanner, "mode", "dsxa")
    monkeypatch.setattr(settings.scanner, "base_url", "https://scanner.local:15000")
    monkeypatch.setattr(settings.scanner, "verify_tls", False)
    monkeypatch.setattr(ui_routes.urllib_request, "urlopen", fake_urlopen)
    client = TestClient(create_app())

    response = client.get("/api/v1/ui/dsxa/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "scheme_mismatch"
    assert payload["label"] == "DSXA use HTTP"
    assert payload["endpoint"] == "http://scanner.local:15000/"
    assert payload["details"]["configured_endpoint"] == "https://scanner.local:15000/"


def test_ui_integrations_summary_includes_scope_counts_and_health(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            capability_remediate=True,
            config={
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8630",
                        "connector_name": "google-cloud-storage-connector",
                    },
                },
                "remediation": {
                    "supports_move": True,
                    "supports_tag": True,
                    "supports_movetag": True,
                },
            },
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a/prefix",
            display_name="Bucket A",
            mode="full_scan",
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    monkeypatch.setattr(
        ui_routes,
        "_probe_connector_health",
        lambda base_url, connector_name: ui_routes.ConnectorHealthStatus(
            status="healthy",
            endpoint=f"{base_url}/{connector_name}/healthz",
            details={"ok": True},
        ),
    )

    client = TestClient(app)
    response = client.get("/api/v1/ui/integrations")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["integration"]["integration_id"] == "gcs-a"
    assert payload[0]["scope_count"] == 1
    assert payload[0]["health"]["status"] == "healthy"
    assert payload[0]["proxy_base_url"] == "http://127.0.0.1:8630"
    assert payload[0]["connector_name"] == "google-cloud-storage-connector"


def test_ui_integrations_summary_prefers_registered_connector_health() -> None:
    app = create_app()
    service = app.state.control_plane_service
    connector = service.register_connector_instance(
        ConnectorInstanceRegister(
            connector_instance_id="gcs-pod-1",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            connector_name="google-cloud-storage-connector",
            connector_version="0.5.55",
            base_url="http://gcs:80",
            capabilities={"discover": True, "read": True, "write": True},
            health="healthy",
            labels={"namespace": "dsx-connect"},
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id=connector.integration_id,
            scope_type="path",
            resource_selector="bucket-a/prefix",
            display_name="Bucket A",
            mode="full_scan",
        )
    )

    client = TestClient(app)
    response = client.get("/api/v1/ui/integrations")

    assert response.status_code == 200
    payload = response.json()
    assert payload[0]["connector_instance_count"] == 1
    assert payload[0]["connector_instances"][0]["connector_instance_id"] == "gcs-pod-1"
    assert payload[0]["connector_instances"][0]["connector_version"] == "0.5.55"
    assert payload[0]["health"]["status"] == "healthy"
    assert payload[0]["health"]["endpoint"] == "http://gcs:80"
    assert payload[0]["health"]["details"]["connector_instance_id"] == "gcs-pod-1"


def test_ui_assets_connectors_returns_tab_aligned_connector_summary(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="fs-a",
            platform="filesystem",
            platform_key="local",
            display_name="Filesystem A",
            config={},
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    monkeypatch.setattr(
        ui_routes,
        "_probe_connector_health",
        lambda base_url, connector_name: ui_routes.ConnectorHealthStatus(status="unknown", details={"reason": "test"}),
    )

    client = TestClient(app)
    response = client.get("/api/v1/ui/assets/connectors")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["connectors"]) == 1
    assert payload["connectors"][0]["integration"]["integration_id"] == "fs-a"
    assert payload["connectors"][0]["integration"]["platform"] == "filesystem"


def test_ui_overview_returns_integrations_scopes_and_jobs(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="fs-a",
            platform="filesystem",
            platform_key="local-fs",
            display_name="Filesystem A",
            config={},
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    monkeypatch.setattr(
        ui_routes,
        "_probe_connector_health",
        lambda base_url, connector_name: ui_routes.ConnectorHealthStatus(status="unknown", details={"reason": "test"}),
    )

    client = TestClient(app)
    response = client.get("/api/v1/ui/overview")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["integrations"]) == 1
    assert payload["integrations"][0]["integration"]["integration_id"] == "fs-a"
    assert payload["scopes"] == []
    assert payload["jobs"] == []


def test_ui_scope_scan_submits_batch_for_scope_selector(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={},
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="BadMojoResume",
            display_name="Bad Mojo",
            mode="full_scan",
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    monkeypatch.setattr(
        ui_routes,
        "_probe_connector_health",
        lambda base_url, connector_name: ui_routes.ConnectorHealthStatus(status="unknown", details={"reason": "test"}),
    )

    client = TestClient(app)
    response = client.post("/api/v1/ui/scopes/scope-a/scan", json={"reader_strategy": "proxy"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["job"]["integration_id"] == "gcs-a"
    assert payload["job"]["scope_id"] == "scope-a"
    assert payload["job"]["payload"]["source"] == "ui_scope_scan"
    assert payload["job"]["payload"]["enumerationMode"] == "selector_only"
    assert payload["item_summary"]["total"] == 1

    job_id = payload["job"]["job_id"]
    items = client.get(f"/api/v1/execution/jobs/{job_id}/items").json()
    assert items[0]["object_identity"] == "BadMojoResume"
    assert items[0]["payload"]["readerStrategy"] == "proxy"
    assert items[0]["payload"]["path"] == "BadMojoResume"

    progress = client.get(f"/api/v1/execution/jobs/{job_id}/progress").json()
    assert progress["job_id"] == job_id
    assert progress["total_items"] == 1
    assert progress["item_summary"]["total"] == 1
    assert progress["backlog"]["queued"] == 1
    assert progress["derived_from_item_count"] == 1


def test_ui_scope_scan_uses_connector_preview_items(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8630",
                        "connector_name": "google-cloud-storage-connector",
                    },
                },
            },
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a",
            display_name="Bucket A",
            mode="full_scan",
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    monkeypatch.setattr(
        ui_routes,
        "_fetch_connector_preview",
        lambda base_url, connector_name, *, limit: ["bucket-a/eicar.com", "bucket-a/clean.txt"],
    )

    client = TestClient(app)
    response = client.post("/api/v1/ui/scopes/scope-a/scan", json={"reader_strategy": "proxy", "limit": 10})

    assert response.status_code == 200
    payload = response.json()
    assert payload["job"]["payload"]["enumerationMode"] == "connector_preview"
    assert payload["job"]["payload"]["itemCount"] == 2
    assert payload["item_summary"]["total"] == 2

    job_id = payload["job"]["job_id"]
    items = client.get(f"/api/v1/execution/jobs/{job_id}/items").json()
    assert [item["object_identity"] for item in items] == ["bucket-a/eicar.com", "bucket-a/clean.txt"]
    assert [item["payload"]["path"] for item in items] == ["eicar.com", "clean.txt"]


def test_ui_scope_scan_uses_connector_object_listing(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8630",
                        "connector_name": "google-cloud-storage-connector",
                    },
                },
            },
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a",
            display_name="Bucket A",
            mode="full_scan",
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    monkeypatch.setattr(
        ui_routes,
        "_fetch_connector_object_listing",
        lambda base_url, connector_name, *, scope, max_items, accept=None: (
            [
                {"identity": "bucket-a/one.pdf", "location": "one.pdf", "size_in_bytes": 123, "display_name": "Original filename.pdf"},
                {"identity": "bucket-a/nested/two.docx", "location": "nested/two.docx"},
            ],
            True,
            2,
        ),
    )

    client = TestClient(app)
    response = client.post("/api/v1/ui/scopes/scope-a/scan", json={"reader_strategy": "proxy", "limit": 10})

    assert response.status_code == 200
    payload = response.json()
    assert payload["job"]["payload"]["enumerationMode"] == "connector_object_listing"
    assert payload["job"]["payload"]["enumerationPages"] == 2
    assert payload["job"]["payload"]["itemCount"] == 2

    job_id = payload["job"]["job_id"]
    items = client.get(f"/api/v1/execution/jobs/{job_id}/items").json()
    assert [item["object_identity"] for item in items] == ["bucket-a/one.pdf", "bucket-a/nested/two.docx"]
    assert [item["payload"]["path"] for item in items] == ["one.pdf", "nested/two.docx"]
    assert items[0]["payload"]["sizeInBytes"] == 123
    assert items[0]["payload"]["metainfo"] == "Original filename.pdf"
    assert items[0]["payload"]["attribution"]["file_name"] == "Original filename.pdf"
    from dsx_connect_v2.api.routes.ui import _summarize_job_item
    from dsx_connect_v2.jobs.models import JobItemRecord
    assert _summarize_job_item(JobItemRecord.model_validate(items[0])).file_name == "Original filename.pdf"


def test_ui_asset_discovery_reconciles_protected_scopes(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8630",
                        "connector_name": "google-cloud-storage-connector",
                    },
                },
            },
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a",
            display_name="Bucket A",
            mode="full_scan",
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    def fake_fetch_assets(
        base_url,
        connector_name,
        *,
        asset_type,
        source,
        limit,
        cursor,
        asset_filter_mode=None,
        asset_filter_value=None,
    ):
        return {
            "asset_type": "bucket",
            "source": source,
            "status": "success",
            "assets": [
                {"id": "bucket-a", "display_name": "Bucket A", "selector": "bucket-a", "metadata": {"provider": "gcs"}},
                {"id": "bucket-b", "display_name": "Bucket B", "selector": "bucket-b", "metadata": {"provider": "gcs"}},
            ],
            "next_cursor": None,
        }

    monkeypatch.setattr(ui_routes, "_fetch_connector_assets", fake_fetch_assets)

    client = TestClient(app)
    response = client.get("/api/v1/ui/integrations/gcs-a/assets?type=bucket&source=inventory_enumeration")

    assert response.status_code == 200
    payload = response.json()
    assert payload["integration_id"] == "gcs-a"
    assert payload["asset_type"] == "bucket"
    assert payload["source"] == "inventory_enumeration"
    assert payload["status"] == "success"
    assert payload["assets"][0]["selector"] == "bucket-a"
    assert payload["assets"][0]["coverage_state"] == "protected"
    assert payload["assets"][0]["matching_scope_id"] == "scope-a"
    assert payload["assets"][1]["selector"] == "bucket-b"
    assert payload["assets"][1]["coverage_state"] == "unprotected"


def test_ui_assets_protected_aggregates_discovered_assets_with_policy(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8630",
                        "connector_name": "google-cloud-storage-connector",
                    },
                },
            },
        )
    )
    service.create_integration(
        IntegrationCreate(
            integration_id="fs-a",
            platform="filesystem",
            platform_key="local",
            display_name="Filesystem A",
            config={},
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a",
            display_name="Bucket A",
            mode="full_scan",
            post_scan_policy={"malicious": "quarantine"},
        )
    )
    job_service = app.state.job_service
    batch = asyncio.run(
        job_service.submit_batch_job(
            BatchJobSubmitRequest(
                job_id="job-asset-last-scan",
                integration_id="gcs-a",
                scope_id="scope-a",
                payload={"source": "ui_scope_scan", "scopeSelector": "bucket-a"},
                items=[
                    {"object_identity": "bucket-a/clean.pdf"},
                    {"object_identity": "bucket-a/malware.exe"},
                ],
            )
        )
    )
    clean, malicious = job_service.list_job_items(job_id=batch.job.job_id, limit=10)
    job_service.complete_scan_only(
        clean.job_item_id,
        StageUpdateRequest(
            state="completed",
            result={
                "verdict": "Benign",
                "scanGuid": "scan-clean",
                "fileInfo": {"file_hash": "sha256-clean", "file_type": "pdf"},
            },
        ),
    )
    job_service.update_remediation_stage(
        clean.job_item_id,
        StageUpdateRequest(state="skipped", result={"reason": "benign_verdict"}),
    )
    job_service.complete_scan_only(
        malicious.job_item_id,
        StageUpdateRequest(state="completed", result={"verdict": "Malicious", "scanGuid": "scan-malicious"}),
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    def fake_fetch(
        base_url,
        connector_name,
        *,
        asset_type,
        source,
        limit,
        cursor,
        asset_filter_mode=None,
        asset_filter_value=None,
    ):
        assert asset_type == "bucket"
        return {
            "asset_type": "bucket",
            "source": source,
            "status": "success",
            "assets": [
                {"id": "bucket-a", "display_name": "Bucket A", "selector": "bucket-a"},
                {"id": "bucket-b", "display_name": "Bucket B", "selector": "bucket-b"},
            ],
            "next_cursor": "next-page",
        }

    monkeypatch.setattr(ui_routes, "_fetch_connector_assets", fake_fetch)

    client = TestClient(app)
    response = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket&source=inventory_enumeration")

    assert response.status_code == 200
    payload = response.json()
    assert payload["unsupported_integrations"] == []
    assert payload["failed_integrations"] == []
    assert payload["next_cursors"] == {"gcs-a": "next-page"}
    assert [asset["selector"] for asset in payload["assets"]] == ["bucket-a", "bucket-b"]
    assert payload["assets"][0]["integration_id"] == "gcs-a"
    assert payload["assets"][0]["platform"] == "gcs"
    assert payload["assets"][0]["coverage_state"] == "protected"
    assert payload["assets"][0]["matching_scope_id"] == "scope-a"
    assert payload["assets"][0]["policy"] == {"malicious": "quarantine"}
    assert payload["assets"][0]["last_scan"]["job_id"] == "job-asset-last-scan"
    assert payload["assets"][0]["last_scan"]["state"] == "completed"
    assert payload["assets"][0]["last_scan"]["terminal_items"] == 2
    assert payload["assets"][0]["findings"]["clean"] == 1
    assert payload["assets"][0]["findings"]["malicious"] == 1
    assert payload["assets"][1]["coverage_state"] == "unprotected"
    assert payload["assets"][1]["policy"] == {}
    assert payload["assets"][1]["last_scan"] is None
    assert payload["assets"][1]["findings"] == {}

    protected_only = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket&coverage_state=protected")
    assert protected_only.status_code == 200
    assert [asset["selector"] for asset in protected_only.json()["assets"]] == ["bucket-a"]

    all_coverage = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket&coverage_state=all")
    assert all_coverage.status_code == 200
    assert [asset["selector"] for asset in all_coverage.json()["assets"]] == ["bucket-a", "bucket-b"]


def test_ui_assets_protected_uses_implicit_default_profile_for_policyless_protected_scope(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={},
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a",
            display_name="Bucket A",
            mode="full_scan",
            post_scan_policy={"gateway": {"classification": "internal"}},
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    def fake_fetch(
        base_url,
        connector_name,
        *,
        asset_type,
        source,
        limit,
        cursor,
        asset_filter_mode=None,
        asset_filter_value=None,
    ):
        return {
            "asset_type": "bucket",
            "source": source,
            "status": "success",
            "assets": [{"id": "bucket-a", "display_name": "Bucket A", "selector": "bucket-a"}],
        }

    monkeypatch.setattr(ui_routes, "_fetch_connector_assets", fake_fetch)

    client = TestClient(app)
    response = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket")

    assert response.status_code == 200
    asset = response.json()["assets"][0]
    assert asset["coverage_state"] == "protected"
    assert asset["policy"]["policy_id"] == "policy-1"
    assert asset["policy"]["display_name"] == "Default Protection Profile"
    assert asset["policy"]["source"] == "implicit_default"
    assert asset["policy"]["malicious_verdict"]["action"] == "detect_only"
    assert asset["policy"]["gateway"] == {"classification": "internal"}


def test_ui_assets_protected_uses_registered_connector_instance_endpoint(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    connector = service.register_connector_instance(
        ConnectorInstanceRegister(
            connector_instance_id="gcs-pod-1",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            connector_name="google-cloud-storage-connector",
            base_url="http://gcs/google-cloud-storage-connector",
            capabilities={"discover": True, "read": True},
            health="healthy",
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    def fake_fetch(
        base_url,
        connector_name,
        *,
        asset_type,
        source,
        limit,
        cursor,
        asset_filter_mode=None,
        asset_filter_value=None,
    ):
        assert base_url == "http://gcs/google-cloud-storage-connector"
        assert connector_name is None
        assert source == "all"
        assert limit == 250
        return {
            "asset_type": asset_type,
            "source": source,
            "status": "success",
            "assets": [{"id": "bucket-a", "display_name": "Bucket A", "selector": "bucket-a"}],
        }

    monkeypatch.setattr(ui_routes, "_fetch_connector_assets", fake_fetch)

    client = TestClient(app)
    response = client.get(
        f"/api/v1/ui/assets/protected?integration_id={connector.integration_id}&type=bucket&limit=250"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["assets"][0]["selector"] == "bucket-a"
    assert payload["assets"][0]["coverage_state"] == "unprotected"


def test_ui_assets_protected_includes_scopes_when_asset_discovery_is_unsupported(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    integration = service.create_integration(
        IntegrationCreate(
            integration_id="fs-local",
            platform="filesystem",
            platform_key="local-filesystem",
            display_name="Filesystem Local",
            capability_read=True,
            capability_remediate=True,
        )
    )
    service.create_scope(
        ProtectedScopeCreate(
            scope_id="fs-scope",
            integration_id=integration.integration_id,
            scope_type="path",
            resource_selector="/tmp/dsx-connect-scan",
            display_name="Local Scan Folder",
            mode="full_scan",
            enabled=True,
            post_scan_policy={"malicious_verdict": {"action": "detect_only"}},
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    def fake_fetch(
        base_url,
        connector_name,
        *,
        asset_type,
        source,
        limit,
        cursor,
        asset_filter_mode=None,
        asset_filter_value=None,
    ):
        return {
            "asset_type": asset_type,
            "source": source,
            "status": "unsupported",
            "unsupported": True,
            "assets": [],
        }

    monkeypatch.setattr(ui_routes, "_fetch_connector_assets", fake_fetch)

    client = TestClient(app)
    response = client.get(
        "/api/v1/ui/assets/protected?connector_type=filesystem&type=auto&source=inventory_enumeration"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["unsupported_integrations"] == ["fs-local"]
    assert [asset["selector"] for asset in payload["assets"]] == ["/tmp/dsx-connect-scan"]
    assert payload["assets"][0]["asset_type"] == "folder"
    assert payload["assets"][0]["display_name"] == "Local Scan Folder"
    assert payload["assets"][0]["coverage_state"] == "protected"
    assert payload["assets"][0]["matching_scope_id"] == "fs-scope"
    assert payload["assets"][0]["policy"] == {"malicious_verdict": {"action": "detect_only"}}
    assert payload["assets"][0]["metadata"] == {"source": "protected_scope"}


def test_ui_assets_protected_forwards_paging_and_asset_filter(monkeypatch) -> None:
    app = create_app()
    service = app.state.control_plane_service
    connector = service.register_connector_instance(
        ConnectorInstanceRegister(
            connector_instance_id="gcs-pod-1",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            connector_name="google-cloud-storage-connector",
            base_url="http://gcs/google-cloud-storage-connector",
            capabilities={"discover": True, "read": True},
            health="healthy",
        )
    )

    from dsx_connect_v2.api.routes import ui as ui_routes

    def fake_fetch(
        base_url,
        connector_name,
        *,
        asset_type,
        source,
        limit,
        cursor,
        asset_filter_mode=None,
        asset_filter_value=None,
    ):
        assert limit == 15
        assert cursor == "page-2"
        assert asset_filter_mode == "begins_with"
        assert asset_filter_value == "prod"
        return {
            "asset_type": asset_type,
            "source": source,
            "status": "success",
            "assets": [
                {"id": "prod-a", "display_name": "prod-a", "selector": "prod-a"},
                {"id": "dev-a", "display_name": "dev-a", "selector": "dev-a"},
            ],
            "next_cursor": "page-3",
        }

    monkeypatch.setattr(ui_routes, "_fetch_connector_assets", fake_fetch)

    client = TestClient(app)
    response = client.get(
        f"/api/v1/ui/assets/protected?integration_id={connector.integration_id}"
        "&type=bucket&source=inventory_enumeration&limit=15&cursor=page-2"
        "&asset_filter_mode=begins_with&asset_filter_value=prod"
    )

    assert response.status_code == 200
    payload = response.json()
    assert [asset["selector"] for asset in payload["assets"]] == ["prod-a"]
    assert payload["next_cursors"] == {connector.integration_id: "page-3"}


def test_ui_scan_results_returns_operator_summary() -> None:
    app = create_app()
    control_plane = app.state.control_plane_service
    control_plane.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={},
        )
    )
    control_plane.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a",
            display_name="Bucket A",
            mode="full_scan",
        )
    )
    job_service = app.state.job_service
    batch = asyncio.run(
        job_service.submit_batch_job(
            BatchJobSubmitRequest(
                job_id="job-ui-results",
                integration_id="gcs-a",
                scope_id="scope-a",
                payload={"source": "ui_scope_scan", "scopeSelector": "bucket-a"},
                items=[
                    {"object_identity": "bucket-a/clean.pdf"},
                    {"object_identity": "bucket-a/malware.exe"},
                    {"object_identity": "bucket-a/not-scanned.zip"},
                    {"object_identity": "bucket-a/pending.docx"},
                ],
            )
        )
    )
    items = job_service.list_job_items(job_id=batch.job.job_id, limit=10)
    clean, malicious, not_scanned, _pending = items
    job_service.complete_scan_only(
        clean.job_item_id,
        StageUpdateRequest(
            state="completed",
            result={
                "verdict": "Benign",
                "scanGuid": "scan-clean",
                "scanDurationUs": 1000,
                "fileInfo": {"file_hash": "sha256-clean", "file_type": "pdf"},
            },
            metadata={
                "contentLength": 1000,
                "requestElapsedMs": 20,
                "readElapsedMs": 5,
                "dsxaElapsedMs": 10,
            },
        ),
    )
    job_service.complete_scan_only(
        malicious.job_item_id,
        StageUpdateRequest(
            state="completed",
            result={"verdict": "Malicious", "scanGuid": "scan-malicious", "scanDurationUs": 3000},
            metadata={
                "contentLength": 3000,
                "requestElapsedMs": 30,
                "readElapsedMs": 6,
                "dsxaElapsedMs": 15,
            },
        ),
    )
    job_service.complete_scan_only(
        not_scanned.job_item_id,
        StageUpdateRequest(
            state="completed",
            result={"verdict": "Not Scanned", "scanGuid": "scan-not-scanned", "scanDurationUs": 2000},
            metadata={
                "contentLength": 2000,
                "requestElapsedMs": 10,
                "readElapsedMs": 4,
                "dsxaElapsedMs": 8,
            },
        ),
    )
    job_service.update_remediation_stage(
        malicious.job_item_id,
        StageUpdateRequest(state="completed", result={"action": "quarantine", "outcome": "success"}),
    )

    client = TestClient(app)
    response = client.get("/api/v1/ui/scan-results?integration_id=gcs-a&item_limit=10")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["results"]) == 1
    result = payload["results"][0]
    assert result["job"]["job_id"] == "job-ui-results"
    assert result["target"]["integration_id"] == "gcs-a"
    assert result["target"]["scope_id"] == "scope-a"
    assert result["target"]["source"] == "ui_scope_scan"
    assert result["target"]["source_label"] == "Manual scan"
    assert result["target"]["label"] == "bucket-a"
    assert result["progress"]["total_items"] == 4
    assert result["progress"]["terminal_items"] == 3
    assert result["progress"]["completed_items"] == 3
    assert result["findings"]["clean"] == 1
    assert result["findings"]["malicious"] == 1
    assert result["findings"]["not_scanned"] == 1
    assert result["findings"]["unknown"] == 1
    assert result["findings"]["sampled_items"] == 4
    assert result["stats"]["total_bytes"] == 6000
    assert result["stats"]["measured_items"] == 3
    assert result["stats"]["avg_bytes_per_file"] == 2000.0
    assert result["stats"]["avg_request_ms"] == 20.0
    assert result["stats"]["avg_read_ms"] == 5.0
    assert result["stats"]["avg_dsxa_ms"] == 11.0
    assert result["stats"]["avg_engine_ms"] == 2.0
    assert result["stats"]["scan_bytes_per_second"] == 1000000.0
    assert result["stats"]["request_bytes_per_second"] == 100000.0
    assert result["stats"]["scan_ms_per_byte"] == 0.001
    assert result["latest_items"][0]["verdict"] == "Benign"
    assert result["latest_items"][0]["file_hash"] == "sha256-clean"
    assert result["latest_items"][0]["file_type"] == "pdf"
    assert result["latest_items"][0]["remediation"] == "skipped"
    assert result["latest_items"][0]["remediation_reason"] == "scan_only"
    assert result["latest_items"][0]["scan_result"] == {
        "verdict": "Benign",
        "scanGuid": "scan-clean",
        "scanDurationUs": 1000,
        "fileInfo": {"file_hash": "sha256-clean", "file_type": "pdf"},
    }
    assert result["remediation"]["completed"] == 1
    assert payload["stats"]["jobs"] == 1
    assert payload["stats"]["total_bytes"] == 6000
    assert payload["stats"]["avg_file_size_bytes"] == 2000.0
    assert payload["stats"]["avg_request_ms"] == 20.0
    assert result["cancel"]["mode"] == "cooperative"
    assert result["cancel"]["immediate_file_level_cancel"] is False
    assert "in-memory scan batch" in result["cancel"]["message"]


def test_ui_scan_results_samples_completed_items_first_with_limit() -> None:
    app = create_app()
    control_plane = app.state.control_plane_service
    control_plane.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={},
        )
    )
    job_service = app.state.job_service
    batch = asyncio.run(
        job_service.submit_batch_job(
            BatchJobSubmitRequest(
                job_id="job-ui-samples",
                integration_id="gcs-a",
                items=[{"object_identity": f"bucket-a/item-{index}.txt"} for index in range(12)],
            )
        )
    )
    items = job_service.list_job_items(job_id=batch.job.job_id, limit=20)
    for item in items[6:12]:
        job_service.complete_scan_only(
            item.job_item_id,
            StageUpdateRequest(state="completed", result={"verdict": "Benign", "scanGuid": f"scan-{item.item_index}"}),
        )

    client = TestClient(app)
    response = client.get("/api/v1/ui/scan-results?integration_id=gcs-a&item_limit=12")

    assert response.status_code == 200
    latest = response.json()["results"][0]["latest_items"]
    assert len(latest) == 10
    assert [item["object_identity"] for item in latest[:6]] == [f"bucket-a/item-{index}.txt" for index in range(6, 12)]
    assert [item["scan"] for item in latest[:6]] == ["completed"] * 6
    assert [item["object_identity"] for item in latest[6:]] == [f"bucket-a/item-{index}.txt" for index in range(4)]


def test_ui_scan_results_state_filter() -> None:
    app = create_app()
    control_plane = app.state.control_plane_service
    control_plane.create_integration(
        IntegrationCreate(
            integration_id="fs-a",
            platform="filesystem",
            platform_key="local",
            display_name="Filesystem A",
            config={},
        )
    )
    job_service = app.state.job_service
    asyncio.run(
        job_service.submit_batch_job(
            BatchJobSubmitRequest(
                job_id="job-visible",
                integration_id="fs-a",
                items=[{"object_identity": "/tmp/a.txt"}],
            )
        )
    )
    cancelled = asyncio.run(
        job_service.submit_batch_job(
            BatchJobSubmitRequest(
                job_id="job-cancelled",
                integration_id="fs-a",
                items=[{"object_identity": "/tmp/b.txt"}],
            )
        )
    )
    job_service.cancel_job(cancelled.job.job_id)

    client = TestClient(app)
    response = client.get("/api/v1/ui/scan-results?state=cancelled")

    assert response.status_code == 200
    payload = response.json()
    assert [result["job"]["job_id"] for result in payload["results"]] == ["job-cancelled"]
    assert payload["results"][0]["progress"]["cancelled_items"] == 1


def test_ui_policies_lists_scope_and_integration_assignments() -> None:
    app = create_app()
    control_plane = app.state.control_plane_service
    control_plane.create_integration(
        IntegrationCreate(
            integration_id="gcs-a",
            platform="gcs",
            platform_key="tenant-a",
            display_name="GCS A",
            config={
                "policy": {
                    "policy_id": "policy-default-gcs",
                    "malicious_verdict": {"action": "detect_only"},
                }
            },
        )
    )
    control_plane.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-a",
            display_name="Bucket A",
            mode="full_scan",
            post_scan_policy={
                "policy_id": "policy-quarantine",
                "malicious_verdict": {"action": "quarantine", "tag_on_quarantine": True},
                "auto_dianna_on_verdicts": ["malicious"],
                "outcome_triggers": {"malicious": True, "not_scanned": True, "non_compliant": True},
                "non_compliance": {"blocked_file_types": ["windows_executable"]},
            },
        )
    )
    control_plane.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-b",
            integration_id="gcs-a",
            scope_type="path",
            resource_selector="bucket-b",
            display_name="Bucket B",
            mode="full_scan",
        )
    )

    client = TestClient(app)
    response = client.get("/api/v1/ui/policies")

    assert response.status_code == 200
    policies = {policy["policy_id"]: policy for policy in response.json()["policies"]}
    assert set(policies) == {"policy-default-gcs", "policy-quarantine"}
    assert policies["policy-quarantine"]["assigned_assets"] == 1
    assert policies["policy-quarantine"]["assignments"][0]["scope_id"] == "scope-a"
    assert policies["policy-quarantine"]["assignments"][0]["source"] == "scope"
    assert policies["policy-quarantine"]["outcome_rules"]["malicious_action"] == "quarantine"
    assert policies["policy-quarantine"]["outcome_rules"]["auto_dianna_on_verdicts"] == ["malicious"]
    assert policies["policy-quarantine"]["outcome_rules"]["outcome_triggers"]["not_scanned"] is True
    assert policies["policy-quarantine"]["outcome_rules"]["non_compliance"]["blocked_file_types"] == ["windows_executable"]
    assert policies["policy-default-gcs"]["assigned_assets"] == 1
    assert policies["policy-default-gcs"]["assignments"][0]["scope_id"] == "scope-b"
    assert policies["policy-default-gcs"]["assignments"][0]["source"] == "integration"


def test_ui_scope_policy_update_assigns_policy_to_protected_scope() -> None:
    app = create_app()
    control_plane = app.state.control_plane_service
    control_plane.create_integration(
        IntegrationCreate(
            integration_id="fs-a",
            platform="filesystem",
            platform_key="local",
            display_name="Filesystem A",
            config={},
        )
    )
    control_plane.create_scope(
        ProtectedScopeCreate(
            scope_id="scope-a",
            integration_id="fs-a",
            scope_type="path",
            resource_selector="/finance",
            display_name="Finance",
            mode="full_scan",
        )
    )

    client = TestClient(app)
    response = client.put(
        "/api/v1/ui/scopes/scope-a/policy",
        json={
            "policy": {
                "policy_id": "policy-finance",
                "malicious_verdict": {"action": "quarantine"},
                "non_compliant_treatment": "treat_as_malicious",
            }
        },
    )

    assert response.status_code == 200
    scope = response.json()
    assert scope["post_scan_policy"]["policy_id"] == "policy-finance"
    assert scope["post_scan_policy"]["malicious_verdict"]["action"] == "quarantine"

    policies = client.get("/api/v1/ui/policies").json()["policies"]
    assert len(policies) == 1
    assert policies[0]["policy_id"] == "policy-finance"
    assert policies[0]["assigned_assets"] == 1
    assert policies[0]["assignments"][0]["selector"] == "/finance"


def test_ui_operator_workflow_smoke_assets_policy_scan_results(monkeypatch) -> None:
    app = create_app()

    from dsx_connect_v2.api.routes import ui as ui_routes

    monkeypatch.setattr(
        ui_routes,
        "_probe_connector_health",
        lambda base_url, connector_name: ui_routes.ConnectorHealthStatus(
            status="healthy",
            endpoint=f"{base_url}/{connector_name}/healthz",
            details={"ok": True},
        ),
    )
    def fake_fetch_assets(
        base_url,
        connector_name,
        *,
        asset_type,
        source,
        limit,
        cursor,
        asset_filter_mode=None,
        asset_filter_value=None,
    ):
        return {
            "asset_type": asset_type,
            "source": source,
            "status": "success",
            "assets": [
                {"id": "bucket-a", "display_name": "Bucket A", "selector": "bucket-a"},
                {"id": "bucket-b", "display_name": "Bucket B", "selector": "bucket-b"},
            ],
            "next_cursor": None,
        }

    monkeypatch.setattr(ui_routes, "_fetch_connector_assets", fake_fetch_assets)

    client = TestClient(app)
    integration = client.post(
        "/api/v1/ui/integrations",
        json={
            "integration_id": "gcs-a",
            "platform": "gcs",
            "platform_key": "tenant-a",
            "display_name": "GCS A",
            "config": {
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8630",
                        "connector_name": "google-cloud-storage-connector",
                    },
                },
                "policy": {
                    "policy_id": "policy-default-gcs",
                    "malicious_verdict": {"action": "detect_only"},
                },
            },
        },
    )
    assert integration.status_code == 200

    connectors = client.get("/api/v1/ui/assets/connectors").json()["connectors"]
    assert connectors[0]["integration"]["integration_id"] == "gcs-a"
    assert connectors[0]["health"]["status"] == "healthy"

    before_scope = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket")
    assert before_scope.status_code == 200
    assert [asset["coverage_state"] for asset in before_scope.json()["assets"]] == ["unprotected", "unprotected"]

    toggle_integration = client.post("/api/v1/ui/integrations/gcs-a/enabled", json={"enabled": False})
    assert toggle_integration.status_code == 200
    assert toggle_integration.json()["enabled"] is False
    toggle_integration = client.post("/api/v1/ui/integrations/gcs-a/enabled", json={"enabled": True})
    assert toggle_integration.status_code == 200
    assert toggle_integration.json()["enabled"] is True

    scanner_binding = client.patch("/api/v1/ui/integrations/gcs-a/scanner-binding", json={"protected_entity": 77})
    assert scanner_binding.status_code == 200
    assert scanner_binding.json()["config"]["scanner"]["protected_entity"] == 77

    scope_response = client.post(
        "/api/v1/ui/assets/protected",
        json={
            "scope_id": "scope-bucket-a",
            "integration_id": "gcs-a",
            "scope_type": "bucket",
            "resource_selector": "bucket-a",
            "display_name": "Bucket A",
            "mode": "full_scan",
        },
    )
    assert scope_response.status_code == 200
    assert scope_response.json()["scope_type"] == "path"

    after_scope = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket")
    protected_asset = next(asset for asset in after_scope.json()["assets"] if asset["matching_scope_id"] == "scope-bucket-a")
    assert protected_asset["protected_entity"] is None
    assert protected_asset["inherited_protected_entity"] == 77
    assert protected_asset["effective_protected_entity"] == 77
    assert protected_asset["policy"]["policy_id"] == "policy-default-gcs"
    assert protected_asset["policy"]["malicious_verdict"]["action"] == "detect_only"
    scope_binding = client.patch("/api/v1/ui/scopes/scope-bucket-a/scanner-binding", json={"protected_entity": 88})
    assert scope_binding.status_code == 200
    assert scope_binding.json()["post_scan_policy"]["scanner"]["protected_entity"] == 88
    after_override = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket")
    protected_asset = next(asset for asset in after_override.json()["assets"] if asset["matching_scope_id"] == "scope-bucket-a")
    assert protected_asset["protected_entity"] == 88
    assert protected_asset["inherited_protected_entity"] == 77
    assert protected_asset["effective_protected_entity"] == 88
    scope_binding = client.patch("/api/v1/ui/scopes/scope-bucket-a/scanner-binding", json={"protected_entity": None})
    assert scope_binding.status_code == 200
    assert "scanner" not in scope_binding.json()["post_scan_policy"]
    after_clear = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket")
    protected_asset = next(asset for asset in after_clear.json()["assets"] if asset["matching_scope_id"] == "scope-bucket-a")
    assert protected_asset["protected_entity"] is None
    assert protected_asset["effective_protected_entity"] == 77
    scanner_binding = client.patch("/api/v1/ui/integrations/gcs-a/scanner-binding", json={"protected_entity": None})
    assert scanner_binding.status_code == 200
    assert "scanner" not in scanner_binding.json()["config"]

    toggle_scope = client.post("/api/v1/ui/scopes/scope-bucket-a/enabled", json={"enabled": False})
    assert toggle_scope.status_code == 200
    assert toggle_scope.json()["enabled"] is False
    toggle_scope = client.post("/api/v1/ui/scopes/scope-bucket-a/enabled", json={"enabled": True})
    assert toggle_scope.status_code == 200
    assert toggle_scope.json()["enabled"] is True

    policy_response = client.put(
        "/api/v1/ui/scopes/scope-bucket-a/policy",
        json={
            "policy": {
                "policy_id": "policy-quarantine-malware",
                "malicious_verdict": {"action": "quarantine", "tag_on_quarantine": True},
                "auto_dianna_on_verdicts": ["malicious"],
            }
        },
    )
    assert policy_response.status_code == 200
    assert client.post("/api/v1/ui/scopes/scope-bucket-a/enabled", json={"enabled": False}).status_code == 200
    applied = client.patch("/api/v1/ui/scopes/scope-bucket-a", json={
        "enabled": True,
        "post_scan_policy": policy_response.json()["post_scan_policy"],
    })
    assert applied.status_code == 200
    assert applied.json()["enabled"] is True
    assert applied.json()["post_scan_policy"]["policy_id"] == "policy-quarantine-malware"

    protected = client.get("/api/v1/ui/assets/protected?connector_type=gcs&type=bucket").json()["assets"]
    assert protected[0]["selector"] == "bucket-a"
    assert protected[0]["coverage_state"] == "protected"
    assert protected[0]["matching_scope_id"] == "scope-bucket-a"
    assert protected[0]["policy"]["policy_id"] == "policy-quarantine-malware"
    assert protected[1]["coverage_state"] == "unprotected"

    policies = client.get("/api/v1/ui/policies").json()["policies"]
    assert len(policies) == 1
    assert policies[0]["policy_id"] == "policy-quarantine-malware"
    assert policies[0]["assignments"][0]["selector"] == "bucket-a"
    assert policies[0]["outcome_rules"]["malicious_action"] == "quarantine"

    scan_response = client.post(
        "/api/v1/ui/scopes/scope-bucket-a/scan",
        json={"reader_strategy": "proxy", "path": "bucket-a/malware.exe"},
    )
    assert scan_response.status_code == 200
    job_id = scan_response.json()["job"]["job_id"]

    job_service = app.state.job_service
    scanned_item = job_service.list_job_items(job_id=job_id, limit=1)[0]
    job_service.complete_scan_only(
        scanned_item.job_item_id,
        StageUpdateRequest(state="completed", result={"verdict": "Malicious", "scanGuid": "scan-malware"}),
    )
    job_service.update_remediation_stage(
        scanned_item.job_item_id,
        StageUpdateRequest(state="completed", result={"action": "quarantine", "outcome": "success"}),
    )

    scan_results = client.get("/api/v1/ui/scan-results?integration_id=gcs-a&item_limit=10")
    assert scan_results.status_code == 200
    result = scan_results.json()["results"][0]
    assert result["job"]["job_id"] == job_id
    assert result["target"]["scope_id"] == "scope-bucket-a"
    assert result["target"]["label"] == "bucket-a"
    assert result["progress"]["percent_complete"] == 100.0
    assert result["findings"]["malicious"] == 1
    assert result["remediation"]["completed"] == 1
    assert result["cancel"]["immediate_file_level_cancel"] is False


def test_ui_demo_seed_creates_repeatable_local_preview_data() -> None:
    app = create_app()
    client = TestClient(app)

    first = client.post("/api/v1/ui/demo/seed")
    second = client.post("/api/v1/ui/demo/seed")

    assert first.status_code == 200
    assert second.status_code == 200
    first_payload = first.json()
    second_payload = second.json()
    assert [row["integration_id"] for row in first_payload["integrations"]] == ["demo-gcs", "demo-filesystem"]
    assert [row["integration_id"] for row in second_payload["integrations"]] == ["demo-gcs", "demo-filesystem"]
    assert [row["scope_id"] for row in first_payload["scopes"]] == ["demo-scope-gcs-finance", "demo-scope-fs-legal"]
    assert [row["job"]["job_id"] for row in first_payload["jobs"]] == ["demo-job-gcs-scan", "demo-job-fs-cancelled"]

    connectors = client.get("/api/v1/ui/assets/connectors").json()["connectors"]
    assert [row["integration"]["integration_id"] for row in connectors] == ["demo-gcs", "demo-filesystem"]

    policies = client.get("/api/v1/ui/policies").json()["policies"]
    policy_ids = {policy["policy_id"] for policy in policies}
    assert {"demo-detect-only", "demo-quarantine-malware"} <= policy_ids

    results = client.get("/api/v1/ui/scan-results?item_limit=10").json()["results"]
    assert [result["job"]["job_id"] for result in results] == ["demo-job-fs-cancelled", "demo-job-gcs-scan"]
    gcs_result = next(result for result in results if result["job"]["job_id"] == "demo-job-gcs-scan")
    assert gcs_result["findings"]["clean"] == 1
    assert gcs_result["findings"]["suspicious"] == 1
    assert gcs_result["findings"]["malicious"] == 1
    assert gcs_result["remediation"]["completed"] == 1


def test_ui_demo_seed_rejects_non_dev_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "environment", "prod")
    app = create_app()
    client = TestClient(app)

    response = client.post("/api/v1/ui/demo/seed")

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "demo_seed_disabled"


def test_jira_issue_scan_intersects_scope_and_validates_keys(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from pydantic import ValidationError
    from dsx_connect_v2.api.routes import ui

    with pytest.raises(ValidationError):
        ui.UIScopeScanRequest(issue_keys=['RD-1) OR project = OTHER'])
    assert ui.UIScopeScanRequest(issue_keys=[' rd-1 ', 'RD-1']).issue_keys == ['RD-1']
    scope = SimpleNamespace(integration_id='jira', resource_selector='project = RD', scope_id='rd', enabled=True, post_scan_policy={})
    cp = SimpleNamespace(get_scope_or_404=lambda _: scope,
                         get_integration_or_404=lambda _: SimpleNamespace(platform='jira', config={}),
                         list_connector_instances=lambda **kwargs: [])
    monkeypatch.setattr(ui, '_connector_asset_endpoint', lambda *args: ('http://jira', 'jira'))
    def listing(*args, **kwargs):
        assert kwargs['scope'] == '(project = RD) AND (key in (RD-1))'
        return [{'identity': 'jira/1', 'location': '1', 'display_name': 'original.txt'}], True, 1
    monkeypatch.setattr(ui, '_fetch_connector_object_listing', listing)
    service = SimpleNamespace(
        repo=SimpleNamespace(scope_scan_guard=lambda _: nullcontext()),
        submit_batch_job=AsyncMock(return_value='submitted'),
    )
    result = asyncio.run(ui.scan_scope_selector('rd', ui.UIScopeScanRequest(issue_keys=['RD-1']), cp, service))
    assert result == 'submitted'
    submitted = service.submit_batch_job.call_args.args[0]
    assert submitted.scope_id == 'rd'
    assert submitted.items[0].payload['path'] == '1'
    monkeypatch.setattr(ui, '_fetch_connector_object_listing', lambda *args, **kwargs: ([], True, 1))
    from fastapi import HTTPException
    with pytest.raises(HTTPException, match='No eligible attachments'):
        asyncio.run(ui.scan_scope_selector('rd', ui.UIScopeScanRequest(issue_keys=['RD-2']), cp, service))
    assert service.submit_batch_job.call_count == 1


def test_scan_results_resolve_human_readable_target_names():
    app = create_app()
    client = TestClient(app)
    assert client.post('/api/v1/ui/demo/seed').status_code == 200
    integrations = {i.integration_id: i.display_name for i in app.state.control_plane_service.list_integrations()}
    scopes = {s.scope_id: s.display_name for s in app.state.control_plane_service.list_scopes()}
    results = client.get('/api/v1/ui/scan-results').json()['results']
    assert results
    for row in results:
        target = row['target']
        assert target['connector_name'] == integrations.get(row['job']['integration_id'])
        assert target['scope_name'] == scopes.get(row['job']['scope_id'])
        scope = app.state.control_plane_service.repo.get_scope(row['job']['scope_id']) if row['job']['scope_id'] else None
        if scope:
            integration = app.state.control_plane_service.get_integration_or_404(scope.integration_id)
            expected = scope.resource_selector if integration.platform in {'gcs','s3','aws_s3','azure','azure_blob','azure_blob_storage'} else scope.display_name
            assert target['asset_name'] == expected



def test_dashboard_scan_drilldown_returns_bucket_scans_and_validates_interval() -> None:
    from datetime import datetime, timedelta

    client = TestClient(create_app())
    assert client.post("/api/v1/ui/demo/seed").status_code == 200
    history = client.get("/api/v1/ui/dashboard/history?days=7").json()
    bucket = next(bucket for bucket in history["series"] if bucket["total"])
    start = datetime.fromisoformat(bucket["at"])
    params = {"start": start.isoformat(), "end": (start + timedelta(days=1)).isoformat(), "limit": 1}
    data = client.get("/api/v1/ui/dashboard/scans", params=params).json()
    assert data["total"] == bucket["total"]
    assert len(data["scans"]) == 1
    assert data["scans"][0]["job_id"]
    assert data["scans"][0]["object_identity"]
    params["end"] = start.isoformat()
    assert client.get("/api/v1/ui/dashboard/scans", params=params).status_code == 422
    params["end"] = (start + timedelta(days=2)).isoformat()
    assert client.get("/api/v1/ui/dashboard/scans", params=params).status_code == 422
    params.update(start="2026-10-30T00:00:00", end="2026-10-31T00:00:00")
    assert client.get("/api/v1/ui/dashboard/scans", params=params).status_code == 422


def test_scan_results_time_link_finds_matching_jobs_beyond_recent_list(monkeypatch) -> None:
    from datetime import datetime, timedelta

    app = create_app()
    client = TestClient(app)
    assert client.post("/api/v1/ui/demo/seed").status_code == 200
    history = client.get("/api/v1/ui/dashboard/history?days=7").json()
    bucket = next(bucket for bucket in history["series"] if bucket["total"])
    start = datetime.fromisoformat(bucket["at"])
    params = {"completed_start": start.isoformat(), "completed_end": (start + timedelta(days=1)).isoformat()}
    details = client.get("/api/v1/ui/dashboard/scans", params={"start": params["completed_start"], "end": params["completed_end"]}).json()
    expected = {row["job_id"] for row in details["scans"]}
    # The interval lookup must use persisted scans, not the recent-jobs list.
    monkeypatch.setattr(app.state.job_service, "list_jobs", lambda **kwargs: [])
    response = client.get("/api/v1/ui/scan-results", params=params)
    assert response.status_code == 200
    payload = response.json()
    assert {result["job"]["job_id"] for result in payload["results"]} == expected
    assert payload["matching_jobs"] == len(expected)
    integration_id = payload["results"][0]["job"]["integration_id"]
    comparison = client.get("/api/v1/ui/scan-results", params={
        **params, "integration_ids": [integration_id, "outside-the-chart"],
    })
    assert comparison.status_code == 200
    assert {row["job"]["job_id"] for row in comparison.json()["results"]} == {
        row["job"]["job_id"] for row in payload["results"] if row["job"]["integration_id"] == integration_id
    }
    job_id = next(iter(expected))
    result = client.get("/api/v1/ui/scan-results", params={**params, "job_id": job_id}).json()
    assert [row["job"]["job_id"] for row in result["results"]] == [job_id]
    assert client.get("/api/v1/ui/scan-results", params={"job_id": job_id}).json()["results"][0]["job"]["job_id"] == job_id
    assert client.get("/api/v1/ui/scan-results", params={"completed_start": params["completed_start"]}).status_code == 422
    assert client.get("/api/v1/ui/scan-results", params={**params, "completed_end": params["completed_start"]}).status_code == 422
    future = start + timedelta(days=10)
    assert client.get("/api/v1/ui/scan-results", params={"completed_start": future.isoformat(), "completed_end": (future + timedelta(days=1)).isoformat()}).json()["results"] == []


@pytest.mark.parametrize(
    "page,expected",
    [
        ({"objects": [{"identity": "bucket/a"}, {"identity": "bucket/b"}]}, {"count": 2, "exact": True}),
        ({"objects": [], "next_cursor": "more"}, {"count": 0, "exact": False}),
        ({"objects": []}, {"count": 0, "exact": True}),
        ({"unsupported": True}, {"count": None, "exact": False}),
        (None, {"count": None, "exact": False}),
        ({"status": "error"}, {"count": None, "exact": False}),
    ],
)
def test_scan_preview_is_bounded_and_does_not_submit_jobs(monkeypatch, page, expected) -> None:
    from dsx_connect_v2.api.routes import ui as ui_routes

    app = create_app()
    service = app.state.control_plane_service
    service.create_integration(IntegrationCreate(
        integration_id="preview-gcs", platform="gcs", platform_key="preview", display_name="Preview",
    ))
    service.create_scope(ProtectedScopeCreate(
        scope_id="preview-scope", integration_id="preview-gcs", scope_type="path",
        resource_selector="bucket", display_name="Bucket", mode="full_scan",
    ))
    calls = []

    def listing(base_url, connector_name, *, scope, limit, cursor):
        calls.append((scope, limit, cursor))
        return page

    monkeypatch.setattr(ui_routes, "_fetch_connector_objects_page", listing)
    client = TestClient(app)
    before = client.get("/api/v1/ui/scan-results").json()
    response = client.get("/api/v1/ui/scopes/preview-scope/scan-preview")
    assert response.status_code == 200
    assert response.json() == {**expected, "scan_limit": 10000}
    assert calls == [("bucket", 1000, None)]
    assert client.get("/api/v1/ui/scan-results").json() == before


def test_scan_results_conditional_requests_skip_unchanged_summaries(monkeypatch):
    from datetime import datetime, timezone
    from dsx_connect_v2.api.routes import ui
    from dsx_connect_v2.control_plane.models import IntegrationUpdate
    from dsx_connect_v2.jobs.models import JobCreate, JobItemCreate, StageRecord

    app = create_app()
    cp = app.state.control_plane_service
    cp.create_integration(IntegrationCreate(
        integration_id="conditional", platform="gcs", platform_key="conditional", display_name="Before",
    ))
    repo = app.state.job_service.repo
    job = repo.create_job(JobCreate(job_type="scan.batch", state="completed", integration_id="conditional"))
    now = datetime.now(timezone.utc)
    repo.update_job_state(job.job_id, state="completed", completed_at=now)
    item = repo.create_job_item(JobItemCreate(
        job_id=job.job_id, item_index=0, object_identity="bucket/file", state="completed",
        scan_stage=StageRecord(state="completed", started_at=now, completed_at=now, result={"verdict": "Benign"}),
    ))
    original = ui._summarize_scan_result
    calls = []

    def summarize(*args, **kwargs):
        calls.append(args[1].job_id)
        return original(*args, **kwargs)

    monkeypatch.setattr(ui, "_summarize_scan_result", summarize)
    client = TestClient(app)
    url = "/api/v1/ui/scan-results"
    first = client.get(url)
    assert first.status_code == 200
    etag = first.headers["etag"]
    unchanged = client.get(url, headers={"If-None-Match": etag})
    assert unchanged.status_code == 304
    assert unchanged.content == b""
    assert calls == [job.job_id]
    assert client.get(url).json() == first.json()
    assert calls == [job.job_id]

    parent_updated = repo.get_job(job.job_id).updated_at
    repo.update_job_item_stage(item.job_item_id, stage_name="scan_stage", state="completed", stage_record=StageRecord(
        state="completed", started_at=now, completed_at=now, result={"verdict": "Malicious"},
    ))
    assert repo.get_job(job.job_id).updated_at == parent_updated
    changed = client.get(url, headers={"If-None-Match": etag})
    assert changed.status_code == 200
    assert changed.headers["etag"] != etag
    assert changed.json()["results"][0]["findings"]["malicious"] == 1
    assert calls == [job.job_id, job.job_id]

    cp.update_integration("conditional", IntegrationUpdate(display_name="After"))
    renamed = client.get(url, headers={"If-None-Match": changed.headers["etag"]})
    assert renamed.status_code == 200
    assert renamed.json()["results"][0]["target"]["connector_name"] == "After"
    assert calls == [job.job_id, job.job_id]
    assert client.get(url + "?item_limit=1", headers={"If-None-Match": renamed.headers["etag"]}).status_code == 200
    repo.update_job_state(job.job_id, state="cancelled")
    cancelled = client.get(url, headers={"If-None-Match": renamed.headers["etag"]})
    assert cancelled.status_code == 200
    assert cancelled.json()["results"][0]["job"]["state"] == "cancelled"



def test_scan_results_empty_revision_changes_when_job_added():
    from dsx_connect_v2.jobs.models import JobCreate

    app = create_app()
    client = TestClient(app)
    first = client.get("/api/v1/ui/scan-results")
    assert client.get("/api/v1/ui/scan-results", headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    app.state.job_service.repo.create_job(JobCreate(job_type="scan.batch", state="queued"))
    changed = client.get("/api/v1/ui/scan-results", headers={"If-None-Match": first.headers["etag"]})
    assert changed.status_code == 200
    assert len(changed.json()["results"]) == 1


def test_dashboard_widget_revisions_are_selective_and_track_item_changes(monkeypatch):
    from dsx_connect_v2.jobs.models import JobCreate, JobItemCreate

    app = create_app()
    client = TestClient(app)
    repo = app.state.job_service.repo
    # An empty layout does not query jobs or control-plane records.
    def unexpected(*args, **kwargs):
        raise AssertionError("Unrequested data source was checked")

    with monkeypatch.context() as scoped:
        scoped.setattr(repo, "dashboard_revision", unexpected)
        scoped.setattr(app.state.control_plane_service, "list_integrations", unexpected)
        assert client.get("/api/v1/ui/dashboard/changes").json() == {"widgets": {}, "sources": {}}

    with monkeypatch.context() as scoped:
        scoped.setattr(repo, "dashboard_revision", unexpected)
        connectors = client.get("/api/v1/ui/dashboard/changes?widgets=dashboard-connectors")
        assert connectors.status_code == 200
        assert set(connectors.json()["sources"]) == {"connectors"}

    params = [("widgets", "dashboard-worker-time"), ("days", "7")]
    before = client.get("/api/v1/ui/dashboard/changes", params=params).json()
    assert list(before["widgets"]) == ["dashboard-worker-time"]
    assert set(before["sources"]) == {"worker_time"}
    assert client.get("/api/v1/ui/dashboard/changes", params=params).json() == before
    job = repo.create_job(JobCreate(job_type="scan.batch", state="queued"))
    item = repo.create_job_item(JobItemCreate(job_id=job.job_id, item_index=0, object_identity="file", state="queued"))
    after = client.get("/api/v1/ui/dashboard/changes", params=params).json()
    assert after["widgets"]["dashboard-worker-time"]["revision"] != before["widgets"]["dashboard-worker-time"]["revision"]
    repo.update_job_item_state(item.job_item_id, state="scanning")
    changed = client.get("/api/v1/ui/dashboard/changes", params=params).json()
    assert changed["sources"]["worker_time"] != after["sources"]["worker_time"]
    assert client.get("/api/v1/ui/dashboard/changes?widgets=unknown").status_code == 422
    assert client.get("/api/v1/ui/dashboard/changes?widgets=dashboard-worker-time&days=2").status_code == 422


def test_coverage_widget_is_independent_and_current_memory_baseline_is_explicit():
    client = TestClient(create_app())
    data = client.get('/api/v1/ui/dashboard/coverage?days=7').json()
    assert data['durable_history'] is False
    assert data['recording_started_at']
    assert data['current']['unprotected'] >= 0
    assert client.get('/api/v1/ui/dashboard/coverage?days=2').status_code == 422
    versions = client.get('/api/v1/ui/dashboard/changes?widgets=dashboard-coverage').json()
    assert versions['widgets']['dashboard-coverage']['sources'] == ['coverage']
    assert set(versions['sources']) == {'coverage'}


def test_coverage_snapshot_rejects_ambiguous_timestamps_and_unavailable_history():
    client = TestClient(create_app())
    endpoint = '/api/v1/ui/dashboard/coverage/snapshot'
    assert client.get(endpoint, params={'at':'2026-11-19T12:00:00'}).status_code == 422
    assert client.get(endpoint, params={'at':'2099-01-01T00:00:00Z'}).status_code == 422
    assert client.get(endpoint, params={'at':'2020-01-01T00:00:00Z'}).status_code == 409


def test_discovery_settings_memory_backend_is_explicitly_unavailable():
    client = TestClient(create_app())
    response = client.get('/api/v1/ui/settings/discovery')
    assert response.status_code == 200
    assert response.json()['available'] is False
    assert client.post('/api/v1/ui/settings/discovery/refresh', json={}).status_code == 409
    assert client.put('/api/v1/ui/settings/discovery', json={
        'settings': {'concurrency': 17}, 'expected_revision': 1}).status_code == 422


def test_manual_discovery_endpoint_only_queues_work(monkeypatch):
    from types import SimpleNamespace
    from dsx_connect_v2.api.routes import ui
    queued = []
    store = SimpleNamespace(request=lambda ids: queued.extend(ids) or [{'request_id':'queued'}])
    monkeypatch.setattr(ui, '_discovery_settings_store', lambda _: store)
    app = create_app()
    app.dependency_overrides[ui.get_control_plane_service] = lambda: SimpleNamespace(
        list_integrations=lambda: [SimpleNamespace(integration_id='eligible', enabled=True, capability_discover=True),
                                   SimpleNamespace(integration_id='disabled', enabled=False, capability_discover=True)])
    client = TestClient(app)
    response = client.post('/api/v1/ui/settings/discovery/refresh', json={})
    assert response.status_code == 202
    assert response.json()['queued_connectors'] == 1
    assert queued == ['eligible']


def test_protected_asset_count_deduplicates_configured_selectors_and_excludes_disabled_connectors():
    from types import SimpleNamespace as Row
    from dsx_connect_v2.api.routes.ui import _protected_asset_count
    control = Row(repo=Row())
    integrations = [Row(integration_id='enabled', enabled=True), Row(integration_id='disabled', enabled=False)]
    scopes = [Row(integration_id='enabled', resource_selector=selector, enabled=enabled)
              for selector, enabled in [('bucket', True), (' /bucket/ ', True), ('other', False)]]
    scopes.append(Row(integration_id='disabled', resource_selector='bucket', enabled=True))
    assert _protected_asset_count(control, integrations, scopes) == 1


def test_management_settings_are_explicitly_unavailable_without_postgres():
    client=TestClient(create_app())
    response=client.get('/api/v1/ui/settings/management')
    assert response.status_code==200 and response.json()['available'] is False
    assert client.put('/api/v1/ui/settings/management',json={'settings':{},'expected_revision':1}).status_code==409
    assert client.get('/api/v1/ui/dashboard/daily-aggregates').status_code==409
    assert client.get('/api/v1/ui/dashboard/daily-aggregates?days=9999').status_code==422


def test_policy_assignments_are_searchable_and_paged_without_inline_payload() -> None:
    app = create_app()
    cp = app.state.control_plane_service
    cp.create_integration(IntegrationCreate(integration_id='assignment-test', platform='gcs',
        platform_key='assignment-test', display_name='Assignments Lab'))
    for i in range(31):
        cp.create_scope(ProtectedScopeCreate(scope_id=f'assignment-{i:02}',
            integration_id='assignment-test', scope_type='path', resource_selector=f'bucket-{i:02}',
            display_name=f'Asset {i:02}', mode='full_scan', enabled=i != 0, post_scan_policy={
                'policy_id':'shared-profile', 'display_name':'Shared assignment profile', 'malicious_verdict':{'action':'detect_only'}}))
    client = TestClient(app)
    rows = client.get('/api/v1/ui/policies?include_assignments=false').json()['policies']
    profile = next(row for row in rows if row['policy_id'] == 'shared-profile')
    assert profile['assigned_assets'] == 31 and profile['assignments'] == []
    assert profile['display_name'] == 'Shared assignment profile'
    first = client.get('/api/v1/ui/policies/shared-profile/assignments?limit=25').json()
    last = client.get('/api/v1/ui/policies/shared-profile/assignments?limit=25&offset=25').json()
    assert first['total'] == last['total'] == 31
    assert len(first['assignments']) == 25 and len(last['assignments']) == 6
    assert not set(row['scope_id'] for row in first['assignments']) & set(row['scope_id'] for row in last['assignments'])
    assert first['assignments'][0]['enabled'] is False
    found = client.get('/api/v1/ui/policies/shared-profile/assignments', params={'query':'Asset 30'}).json()
    assert found['total'] == 1 and found['assignments'][0]['scope_id'] == 'assignment-30'
    assert client.get('/api/v1/ui/policies/shared-profile/assignments?query=missing').json()['total'] == 0
    assert client.get('/api/v1/ui/policies/shared-profile/assignments?limit=101').status_code == 422
