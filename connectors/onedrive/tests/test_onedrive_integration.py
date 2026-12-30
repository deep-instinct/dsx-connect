import os
import uuid
import pytest
from pathlib import Path

try:
    # Load .dev.env early if integration is requested, to populate env vars
    from shared.dev_env import load_devenv
except Exception:
    load_devenv = None

from connectors.onedrive.config import OneDriveConnectorConfig
from connectors.onedrive.onedrive_client import OneDriveClient


def _env(name: str) -> str | None:
    val = os.getenv(name)
    return val.strip() if val else None


def _env_alias(*names: str) -> str | None:
    """Return the first non-empty env var value among aliases."""
    for n in names:
        v = _env(n)
        if v:
            return v
    return None


RUN_INTEGRATION = (_env("RUN_OD_INTEGRATION") or "").lower() in {"1", "true", "yes"}

# Auto-load connectors/onedrive/.dev.env if present and integration is enabled
if RUN_INTEGRATION and load_devenv is not None:
    try:
        dev_env_path = Path(__file__).resolve().parents[1] / ".dev.env"
        load_devenv(dev_env_path)
    except Exception:
        # Non-fatal: keep going; skip will trigger if envs missing
        pass
REQUIRED_ENVS = [
    "ONEDRIVE_TENANT_ID | DSXCONNECTOR_ONEDRIVE_TENANT_ID",
    "ONEDRIVE_CLIENT_ID | DSXCONNECTOR_ONEDRIVE_CLIENT_ID",
    "ONEDRIVE_CLIENT_SECRET | DSXCONNECTOR_ONEDRIVE_CLIENT_SECRET",
    "ONEDRIVE_USER_ID | DSXCONNECTOR_ONEDRIVE_USER_ID",
]


def _missing_envs() -> list[str]:
    missing: list[str] = []
    if not _env_alias("ONEDRIVE_TENANT_ID", "DSXCONNECTOR_ONEDRIVE_TENANT_ID"):
        missing.append("ONEDRIVE_TENANT_ID | DSXCONNECTOR_ONEDRIVE_TENANT_ID")
    if not _env_alias("ONEDRIVE_CLIENT_ID", "DSXCONNECTOR_ONEDRIVE_CLIENT_ID"):
        missing.append("ONEDRIVE_CLIENT_ID | DSXCONNECTOR_ONEDRIVE_CLIENT_ID")
    if not _env_alias("ONEDRIVE_CLIENT_SECRET", "DSXCONNECTOR_ONEDRIVE_CLIENT_SECRET"):
        missing.append("ONEDRIVE_CLIENT_SECRET | DSXCONNECTOR_ONEDRIVE_CLIENT_SECRET")
    if not _env_alias("ONEDRIVE_USER_ID", "DSXCONNECTOR_ONEDRIVE_USER_ID"):
        missing.append("ONEDRIVE_USER_ID | DSXCONNECTOR_ONEDRIVE_USER_ID")
    return missing


pytestmark = pytest.mark.skipif(
    not RUN_INTEGRATION or _missing_envs(),
    reason=(
        "OneDrive integration test skipped. Set RUN_OD_INTEGRATION=true and provide required envs: "
        + ", ".join(REQUIRED_ENVS)
    ),
)


@pytest.mark.asyncio
async def test_onedrive_live_roundtrip(tmp_path, capsys):
    """
    WARNING: This test can perform live operations against your OneDrive tenant.

    Modes (opt-in via env):
    - Read-only (default): downloads an existing file by ID/path or the first file in a folder.
      Provide OD_TEST_ITEM_ID or OD_TEST_ITEM_PATH, or OD_TEST_FOLDER to scan for a file.
    - Write mode (OD_TEST_ALLOW_CREATE=true): creates a small file under OD_TEST_FOLDER
      (default 'dsxconnect-integration-tests/') and deletes it afterwards.

    Enable by setting RUN_OD_INTEGRATION=true and providing required env vars.
    """
    allow_create = (_env("OD_TEST_ALLOW_CREATE") or "").lower() in {"1", "true", "yes"}
    if allow_create:
        print(
            "[WARN] Running LIVE OneDrive integration test (WRITE MODE). It will create and delete a small file "
            "under the folder specified by OD_TEST_FOLDER (default 'dsxconnect-integration-tests/')."
        )
    else:
        print(
            "[WARN] Running LIVE OneDrive integration test (READ-ONLY MODE). It will download an existing file."
        )

    # NB: pass values via validation aliases; field-name kwargs are rejected by
    # pydantic-settings when the corresponding env vars are already set.
    cfg = OneDriveConnectorConfig(
        DSXCONNECTOR_ONEDRIVE_TENANT_ID=_env_alias("ONEDRIVE_TENANT_ID", "DSXCONNECTOR_ONEDRIVE_TENANT_ID"),
        DSXCONNECTOR_ONEDRIVE_CLIENT_ID=_env_alias("ONEDRIVE_CLIENT_ID", "DSXCONNECTOR_ONEDRIVE_CLIENT_ID"),
        DSXCONNECTOR_ONEDRIVE_CLIENT_SECRET=_env_alias("ONEDRIVE_CLIENT_SECRET", "DSXCONNECTOR_ONEDRIVE_CLIENT_SECRET"),
        DSXCONNECTOR_ONEDRIVE_USER_ID=_env_alias("ONEDRIVE_USER_ID", "DSXCONNECTOR_ONEDRIVE_USER_ID"),
        DSXCONNECTOR_ONEDRIVE_VERIFY_TLS=(_env("DSXCONNECTOR_ONEDRIVE_VERIFY_TLS") or "true").lower() in {"1", "true", "yes"},
        DSXCONNECTOR_ONEDRIVE_CA_BUNDLE=_env("DSXCONNECTOR_ONEDRIVE_CA_BUNDLE"),
    )

    client = OneDriveClient(cfg)

    if allow_create:
        test_folder = _env_alias("OD_TEST_FOLDER", "ONEDRIVE_TEST_FOLDER", "DSXCONNECTOR_ONEDRIVE_TEST_FOLDER") or "dsxconnect-integration-tests"
        test_name = f"it-{uuid.uuid4().hex[:8]}.txt"
        test_path = f"{test_folder}/{test_name}"
        content = b"hello from integration test\n"

        # Ensure folder exists (skip if permissions are insufficient)
        try:
            folder_item = await client.ensure_folder(test_folder)
            assert folder_item and folder_item.get("id")
        except Exception as e:
            if "403" in str(e):
                pytest.skip("Insufficient permissions to create test folder (403). Run in read-only mode or adjust app permissions.")
            raise

        # Upload file
        try:
            uploaded = await client.upload_file(test_path, content)
        except Exception as e:
            if "403" in str(e):
                pytest.skip("Insufficient permissions to upload test file (403). Run in read-only mode or adjust app permissions.")
            raise
        assert uploaded and uploaded.get("id") and uploaded.get("name") == test_name
        item_id = uploaded["id"]

        # Download and verify
        resp = await client.download_file(item_id)
        assert resp.status_code == 200
        assert resp.content == content

        # Cleanup: delete (best-effort)
        try:
            await client.delete_file(item_id)
        except Exception:
            pass
    else:
        # Read-only flow: prefer explicit test item, otherwise list a folder and download the first file
        item_id = _env_alias("OD_TEST_ITEM_ID", "ONEDRIVE_TEST_ITEM_ID", "DSXCONNECTOR_ONEDRIVE_TEST_ITEM_ID")
        item_path = _env_alias("OD_TEST_ITEM_PATH", "ONEDRIVE_TEST_ITEM_PATH", "DSXCONNECTOR_ONEDRIVE_TEST_ITEM_PATH")
        folder = _env_alias("OD_TEST_FOLDER", "ONEDRIVE_TEST_FOLDER", "DSXCONNECTOR_ONEDRIVE_TEST_FOLDER") or ""

        identifier = item_id or item_path
        if not identifier:
            # List a folder to find any file
            try:
                items = await client.list_files(folder)
            except Exception as e:
                pytest.skip(
                    f"Unable to list folder '{folder}': {e}. Provide OD_TEST_ITEM_PATH or OD_TEST_ITEM_ID, "
                    f"or adjust app permissions (Files.Read.All)."
                )
            file = next((it for it in items if not it.get("folder")), None)
            if not file:
                pytest.skip("No files found to download in the specified folder; provide OD_TEST_ITEM_ID or OD_TEST_ITEM_PATH.")
            if file.get("id"):
                identifier = file["id"]
            else:
                base = (folder or "").strip('/')
                name = file.get("name") or ""
                identifier = f"{base}/{name}" if base else name

        resp = await client.download_file(identifier)
        assert resp.status_code == 200
        # We cannot assume specific content; just assert non-empty
        assert resp.content is not None and len(resp.content) > 0

    # basic stdout capture to surface the warning in CI logs if ever enabled
    out = capsys.readouterr().out
    assert "[WARN] Running LIVE OneDrive integration test" in out
