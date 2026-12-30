from __future__ import annotations

import asyncio
import contextlib
from typing import Any, Optional, Set

import httpx
from pydantic import SecretStr
from starlette.responses import StreamingResponse

from connectors.framework.dsx_connector import DSXConnector, _SCAN_ENQ_COUNTER, apply_requested_action_config_update, resolve_item_action_request
from connectors.framework.auth_hmac import build_outbound_auth_header
from shared.routes import service_url, API_PREFIX_V1, DSXConnectAPI
from shared.dsx_logging import dsx_logging
from shared.file_ops import relpath_matches_filter
from shared.graph.subscriptions import GraphDriveSubscriptionManager
from shared.graph.drive import build_drive_item_path, process_drive_delta_items
from shared.models.connector_models import ConnectorInstanceModel, ItemActionEnum, ScanRequestModel
from shared.models.status_responses import ItemActionStatusResponse, StatusResponse, StatusResponseEnum
from shared.log_sanitizer import config_for_log, maybe_mask_identifier
from connectors.onedrive.config import config, ConfigManager
from connectors.onedrive.onedrive_client import OneDriveClient
from connectors.onedrive.version import CONNECTOR_VERSION

from urllib.parse import quote

connector = DSXConnector(config)
client = OneDriveClient(config)
_subs_mgr: Optional[GraphDriveSubscriptionManager] = None
_subs_task: Optional[asyncio.Task] = None
_monitor_task: Optional[asyncio.Task] = None
_delta_lock: Optional[asyncio.Lock] = None
_delta_cursor_cache: Optional[str] = None

_STATE_NS = "od"
_DELTA_STATE_KEY = "delta:root"

# Graph error codes that indicate the stored delta cursor is no longer valid
# and the feed must be re-baselined from scratch.
_DELTA_EXPIRED_CODES = {"resyncRequired", "syncStateNotFound", "itemNotFound", "activityLimitReached"}


def _asset_scope() -> tuple[str, str]:
    base = (config.resolved_asset_base or (config.asset or "")).strip("/")
    eff_filter = (config.filter or "").strip()
    return base, eff_filter


def _path_in_scope(path: Optional[str]) -> tuple[bool, str]:
    normalized = (path or "").strip("/")
    norm_segments = [seg for seg in normalized.split("/") if seg]
    base_path, eff_filter = _asset_scope()
    base_segments = [seg for seg in base_path.split("/") if seg]
    rel_segments = norm_segments
    if base_segments:
        if not norm_segments or len(norm_segments) < len(base_segments):
            return False, normalized
        match_idx = None
        for i in range(0, len(norm_segments) - len(base_segments) + 1):
            if norm_segments[i:i + len(base_segments)] == base_segments:
                match_idx = i
                break
        if match_idx is None:
            return False, normalized
        rel_segments = norm_segments[match_idx + len(base_segments):]
    rel = "/".join(rel_segments)
    if eff_filter and not relpath_matches_filter(rel, eff_filter):
        return False, normalized
    return True, "/".join(norm_segments)


def _normalize_drive_path(path: str) -> str:
    """
    Normalize a user-supplied OneDrive path (absolute/drive uri/relative) to a drive-relative path.
    """
    raw = (path or "").strip()
    base = config.resolved_asset_base or (config.asset or "")

    if not raw:
        return base.strip("/")

    lowered = raw.lower()
    if lowered.startswith("drives/"):
        idx = lowered.find("root:/")
        if idx != -1:
            raw = raw[idx + len("root:/"):].strip("/")
        else:
            parts = raw.split(":/", 1)
            raw = parts[1].strip("/") if len(parts) == 2 else raw
    else:
        raw = raw.strip("/")

    if not raw:
        return base.strip("/")

    base_clean = (base or "").strip("/")
    if not base_clean:
        return raw
    if raw.lower().startswith(base_clean.lower()):
        return raw
    return f"{base_clean}/{raw}".strip("/")


def _resolve_requested_item_action(scan_request: ScanRequestModel) -> tuple[ItemActionEnum, str | None, str | None]:
    resolved = resolve_item_action_request(
        scan_request,
        default_action=config.item_action,
        default_target=(config.item_action_move_metainfo or "").strip() or None,
    )
    return resolved.action, resolved.target, resolved.filename


async def _kv_get(key: str) -> Optional[str]:
    global _delta_cursor_cache
    url = _state_url(key)
    if not url:
        return None
    headers = _signed_headers("GET", url)
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=config.verify_tls) as session:
            resp = await session.get(url, headers=headers or None)
        resp.raise_for_status()
        data = resp.json()
        value = data.get("value")
        if value:
            _delta_cursor_cache = value
        return value or _delta_cursor_cache
    except Exception as exc:
        dsx_logging.debug(f"state_get_failed key={key}: {exc}")
        return _delta_cursor_cache


async def _kv_put(key: str, value: str) -> None:
    global _delta_cursor_cache
    url = _state_url(key)
    if not url:
        return
    body = value.encode()
    headers = {"Content-Type": "text/plain"}
    headers.update(_signed_headers("PUT", url, body))
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=config.verify_tls) as session:
            resp = await session.put(url, content=body, headers=headers)
        resp.raise_for_status()
        _delta_cursor_cache = value
    except Exception as exc:
        dsx_logging.debug(f"state_put_failed key={key}: {exc}")
        _delta_cursor_cache = value


def _state_url(key: str) -> Optional[str]:
    try:
        uuid_str = str(connector.connector_running_model.uuid)
    except Exception:
        return None
    encoded_key = quote(key, safe="")
    base = str(config.dsx_connect_url)
    return service_url(base, API_PREFIX_V1, DSXConnectAPI.CONNECTORS_PREFIX, "state", uuid_str, _STATE_NS, encoded_key)


def _signed_headers(method: str, url: str, body: bytes | None = None) -> dict[str, str]:
    header = build_outbound_auth_header(method, url, body)
    return {"Authorization": header} if header else {}


def _ensure_delta_lock() -> asyncio.Lock:
    global _delta_lock
    if _delta_lock is None:
        _delta_lock = asyncio.Lock()
    return _delta_lock


def _is_delta_token_expired(exc: Exception) -> bool:
    """Return True when Graph reports the stored delta cursor is no longer valid."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response is None:
        return False
    status = exc.response.status_code
    if status == 410:
        return True
    if status not in (400, 404):
        return False
    try:
        payload = exc.response.json()
        code = str(((payload.get("error") or {}).get("code") or "")).strip()
    except Exception:
        code = ""
    return code in _DELTA_EXPIRED_CODES


async def _reset_delta_cursor_baseline() -> Optional[str]:
    """(Re)establish a delta checkpoint from scratch WITHOUT enqueueing items.

    Used for first-run baselining and delta-token expiry resyncs. Historical
    items returned by the initial delta enumeration are discarded; only the
    resulting deltaLink is persisted. Callers must hold _delta_lock.
    """
    try:
        _, cursor = await client.delta_changes(None)
    except Exception as exc:
        dsx_logging.warning(f"OneDrive delta baseline refresh failed: {exc}")
        return None
    if cursor:
        await _kv_put(_DELTA_STATE_KEY, cursor)
        dsx_logging.info("OneDrive delta cursor baseline established (historical items not enqueued).")
    return cursor


async def _initialize_delta_cursor() -> None:
    lock = _ensure_delta_lock()
    async with lock:
        if await _kv_get(_DELTA_STATE_KEY):
            return
        await _reset_delta_cursor_baseline()


async def _run_delta_sync(reason: str = "monitor", exclude_ids: Optional[Set[str]] = None) -> int:
    lock = _ensure_delta_lock()
    async with lock:
        cursor = await _kv_get(_DELTA_STATE_KEY)
        if not cursor:
            # No checkpoint yet: establish a baseline without enqueueing history.
            await _reset_delta_cursor_baseline()
            return 0
        try:
            items, new_cursor = await client.delta_changes(cursor)
        except Exception as exc:
            if _is_delta_token_expired(exc):
                dsx_logging.warning(
                    f"OneDrive delta cursor expired ({reason}); re-baselining from scratch."
                )
                await _reset_delta_cursor_baseline()
            else:
                dsx_logging.warning(f"OneDrive delta sync failed ({reason}): {exc}")
            return 0
        base_path, eff_filter = _asset_scope()

        async def _enqueue(item_id: str, metainfo: str, item: dict[str, Any]) -> None:
            await connector.scan_file_request(ScanRequestModel(location=item_id, metainfo=str(metainfo)))

        enqueued, _ = await process_drive_delta_items(
            items,
            exclude_ids=set(exclude_ids or ()),
            path_in_scope=_path_in_scope,
            enqueue_file=_enqueue,
            log_prefix="OneDrive",
            base_path=base_path,
            filter_text=eff_filter,
        )
        # Persist the cursor only after changed items are processed so a
        # crash/restart re-delivers them (at-least-once) instead of skipping.
        if new_cursor:
            await _kv_put(_DELTA_STATE_KEY, new_cursor)
        if items:
            dsx_logging.info(f"OneDrive delta sync ({reason}) items={len(items)} enqueued={enqueued}")
        return enqueued


async def _delta_monitor_loop() -> None:
    """Poll the drive delta feed on an interval and enqueue scans for changes.

    NOTE: single-replica assumption. The delta checkpoint lives in connector
    state shared by all replicas, so multiple replicas would race on the same
    cursor. Deploy with replicaCount=1 (or leader election) when monitor=true.
    """
    interval = max(5, int(getattr(config, "monitor_interval_seconds", 30) or 30))
    while True:
        try:
            await _run_delta_sync(reason="monitor")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            dsx_logging.warning(f"OneDrive delta monitor iteration failed: {exc}")
        await asyncio.sleep(interval)


@connector.startup
async def startup_event(base: ConnectorInstanceModel) -> ConnectorInstanceModel:
    dsx_logging.info(f"Starting up connector {base.name}")
    dsx_logging.info(f"{connector.connector_id} version: {CONNECTOR_VERSION}.")
    dsx_logging.info(f"{base.name} configuration: {config_for_log(config)}.")

    resolved_base = (config.asset or "").strip()
    config.resolved_asset_base = resolved_base.strip("/") or None
    if config.resolved_asset_base:
        dsx_logging.info(f"Resolved OneDrive asset base: '{config.resolved_asset_base}'")
    else:
        dsx_logging.info("Resolved OneDrive asset base: entire drive")

    try:
        await client._ensure_drive()
        base.meta_info = f"OneDrive user={maybe_mask_identifier(config.user_id)}"
    except Exception as exc:
        dsx_logging.warning(f"OneDrive discovery failed on startup: {exc}")
        base.meta_info = "OneDrive discovery pending"

    if getattr(config, "webhook_enabled", False):
        try:
            global _subs_mgr, _subs_task
            await _initialize_delta_cursor()
            resource = f"/users/{config.user_id}/drive/root"
            _subs_mgr = GraphDriveSubscriptionManager(client.graph_token, resource)
            connector_base = (config.webhook_base_url or str(config.connector_url)).rstrip("/")
            route_base = config.name.strip('/') if config.name else "onedrive-connector"
            webhook_url = f"{connector_base}/{route_base}/webhook/event"
            change_types = (getattr(config, "webhook_change_types", "updated") or "updated")
            client_state_secret = getattr(config, "webhook_client_state", None)
            client_state = client_state_secret.get_secret_value() if client_state_secret else None
            expire_minutes = max(15, int(getattr(config, "webhook_expire_minutes", 60) or 60))
            refresh_seconds = max(300, int(getattr(config, "webhook_refresh_seconds", 900) or 900))

            async def _subscription_loop():
                while True:
                    try:
                        summary = await _subs_mgr.reconcile(
                            notification_url=webhook_url,
                            change_types=change_types,
                            client_state=client_state,
                            expiry_minutes=expire_minutes,
                        )
                        dsx_logging.info(f"OneDrive subscription reconcile summary: {summary}")
                    except asyncio.CancelledError:
                        break
                    except httpx.HTTPStatusError as err:
                        status = err.response.status_code if err.response is not None else "unknown"
                        detail = ""
                        try:
                            payload = err.response.json()
                            detail = payload.get("error", {}).get("message") or ""
                        except Exception:
                            try:
                                detail = err.response.text[:256]
                            except Exception:
                                detail = ""
                        hint = ""
                        if status == 400 and webhook_url.startswith("http://"):
                            hint = " (Graph requires a publicly reachable HTTPS webhook URL)"
                        dsx_logging.warning(
                            f"OneDrive subscription reconcile failed (HTTP {status}): {detail or err}. webhook_url={webhook_url}{hint}"
                        )
                    except Exception as exc:
                        dsx_logging.warning(f"OneDrive subscription reconcile failed: {exc}")
                    await asyncio.sleep(refresh_seconds)

            _subs_task = asyncio.create_task(_subscription_loop())
        except Exception as exc:
            dsx_logging.warning(f"Failed to initialize OneDrive webhook subscriptions: {exc}")

    # Delta-poll monitoring is the supported change-detection path: it needs no
    # public notificationUrl and no subscription renewal. The first delta call
    # establishes a baseline checkpoint without enqueueing historical items;
    # later polls enqueue scans only for in-scope changed items.
    if getattr(config, "monitor", False):
        try:
            global _monitor_task
            await _initialize_delta_cursor()
            _monitor_task = asyncio.create_task(_delta_monitor_loop())
            dsx_logging.info(
                f"OneDrive delta monitor started (interval={config.monitor_interval_seconds}s, "
                "single-replica assumption)."
            )
        except Exception as exc:
            dsx_logging.warning(f"Failed to start OneDrive delta monitor: {exc}")

    return base


@connector.shutdown
async def shutdown_event():
    dsx_logging.info(f"Shutting down connector {connector.connector_id}")
    global _subs_task, _monitor_task
    if _monitor_task is not None:
        _monitor_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _monitor_task
        _monitor_task = None
    if _subs_task is not None:
        _subs_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _subs_task
        _subs_task = None
    try:
        await client.close()
    except Exception:
        pass


@connector.config
async def config_handler(base: ConnectorInstanceModel):
    try:
        payload = base.model_dump()
    except Exception:
        from fastapi.encoders import jsonable_encoder

        payload = jsonable_encoder(base)
    extra = {
        "asset": config.asset,
        "filter": config.filter,
        "resolved_asset_base": config.resolved_asset_base,
        "tenant_id": config.tenant_id,
        "client_id": config.client_id,
        "client_secret": "**********" if config.client_secret.get_secret_value() else "",
        "user_id": config.user_id,
        "webhook_enabled": bool(config.webhook_enabled),
        "webhook_base_url": str(config.webhook_base_url or ""),
        "webhook_client_state": "**********" if (config.webhook_client_state and config.webhook_client_state.get_secret_value()) else "",
        "monitor": bool(config.monitor),
        "monitor_interval_seconds": int(getattr(config, "monitor_interval_seconds", 30) or 30),
    }
    payload.update({k: v for k, v in extra.items() if v is not None})
    return payload


@connector.config_update
async def config_update_handler(payload: dict):
    global client
    changed = False
    creds_changed = False

    if isinstance(payload.get("asset"), str):
        asset_raw = payload.get("asset", "").strip()
        if asset_raw:
            config.asset = asset_raw
            changed = True

    if isinstance(payload.get("filter"), str):
        config.filter = payload.get("filter", "")
        changed = True

    changed = (
        apply_requested_action_config_update(
            payload,
            connector_config=config,
            connector_running_model=connector.connector_running_model,
        )
        or changed
    )

    if isinstance(payload.get("tenant_id"), str):
        config.tenant_id = payload.get("tenant_id", "").strip()
        changed = True
        creds_changed = True

    if isinstance(payload.get("client_id"), str):
        config.client_id = payload.get("client_id", "").strip()
        changed = True
        creds_changed = True

    if isinstance(payload.get("client_secret"), str):
        secret = payload.get("client_secret", "")
        if secret:
            config.client_secret = SecretStr(secret)
            changed = True
            creds_changed = True

    if isinstance(payload.get("user_id"), str):
        config.user_id = payload.get("user_id", "").strip()
        changed = True
        creds_changed = True

    if "webhook_enabled" in payload:
        raw = payload.get("webhook_enabled")
        if isinstance(raw, bool):
            config.webhook_enabled = raw
            changed = True
        elif isinstance(raw, str):
            v = raw.strip().lower()
            if v in ("true", "1", "yes", "on"):
                config.webhook_enabled = True
                changed = True
            elif v in ("false", "0", "no", "off"):
                config.webhook_enabled = False
                changed = True

    if isinstance(payload.get("webhook_base_url"), str):
        config.webhook_base_url = payload.get("webhook_base_url", "").strip() or None
        changed = True

    if isinstance(payload.get("webhook_client_state"), str):
        secret = payload.get("webhook_client_state", "")
        if secret:
            config.webhook_client_state = SecretStr(secret)
            changed = True

    if "monitor" in payload:
        raw = payload.get("monitor")
        if isinstance(raw, bool):
            config.monitor = raw
            changed = True
        elif isinstance(raw, str):
            v = raw.strip().lower()
            if v in ("true", "1", "yes", "on"):
                config.monitor = True
                changed = True
            elif v in ("false", "0", "no", "off"):
                config.monitor = False
                changed = True

    if isinstance(payload.get("monitor_interval_seconds"), (int, str)):
        try:
            interval = int(payload.get("monitor_interval_seconds"))
            if 5 <= interval <= 3600:
                config.monitor_interval_seconds = interval
                changed = True
        except (TypeError, ValueError):
            pass

    if not changed:
        return {
            "error": "no_supported_fields",
            "supported": [
                "asset",
                "filter",
                "item_action",
                "item_action_move_metainfo",
                "tenant_id",
                "client_id",
                "client_secret",
                "user_id",
                "webhook_enabled",
                "webhook_base_url",
                "webhook_client_state",
                "monitor",
                "monitor_interval_seconds",
            ],
        }

    try:
        ConfigManager._config = config
    except Exception:
        pass

    if creds_changed:
        try:
            await client.close()
        except Exception:
            pass
        client = OneDriveClient(config)

    persisted = False
    persist_detail = "skipped"
    try:
        action_val = config.item_action.value if isinstance(config.item_action, ItemActionEnum) else str(config.item_action)
        persist_updates = {
            "DSXCONNECTOR_ASSET": str(config.asset or ""),
            "DSXCONNECTOR_FILTER": str(config.filter or ""),
            "DSXCONNECTOR_ITEM_ACTION": str(action_val or "nothing"),
            "DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO": str(config.item_action_move_metainfo or ""),
            "DSXCONNECTOR_ONEDRIVE_TENANT_ID": str(config.tenant_id or ""),
            "DSXCONNECTOR_ONEDRIVE_CLIENT_ID": str(config.client_id or ""),
            "DSXCONNECTOR_ONEDRIVE_USER_ID": str(config.user_id or ""),
            "DSXCONNECTOR_ONEDRIVE_WEBHOOK_ENABLED": "true" if bool(config.webhook_enabled) else "false",
            "DSXCONNECTOR_ONEDRIVE_WEBHOOK_URL": str(config.webhook_base_url or ""),
            "DSXCONNECTOR_MONITOR": "true" if bool(config.monitor) else "false",
            "DSXCONNECTOR_MONITOR_INTERVAL_SECONDS": str(int(getattr(config, "monitor_interval_seconds", 30) or 30)),
        }
        if isinstance(payload.get("client_secret"), str) and payload.get("client_secret"):
            persist_updates["DSXCONNECTOR_ONEDRIVE_CLIENT_SECRET"] = payload.get("client_secret")
        if isinstance(payload.get("webhook_client_state"), str) and payload.get("webhook_client_state"):
            persist_updates["DSXCONNECTOR_ONEDRIVE_WEBHOOK_CLIENT_STATE"] = payload.get("webhook_client_state")
        persisted, persist_detail = ConfigManager.persist_runtime_overrides(persist_updates)
    except Exception as e:
        persisted = False
        persist_detail = f"persist_error:{type(e).__name__}"

    cfg = await config_handler(connector.connector_running_model)
    cfg["persistence"] = {
        "applied": persisted,
        "detail": persist_detail,
    }
    return cfg


@connector.full_scan
async def full_scan_handler(
    limit: int | None = None,
    batch: bool = False,
    batch_size: int | None = None,
) -> StatusResponse:
    try:
        concurrency = max(1, int(getattr(config, "scan_concurrency", 10) or 10))
        base_path = config.resolved_asset_base or ""
        eff_filter = (config.filter or "").strip()
        requests: list[ScanRequestModel] = []
        enqueued_count = 0

        async for item in client.iter_files_recursive(base_path):
            if item.get("folder"):
                continue
            path = (item.get("path") or item.get("name") or "").strip('/')
            in_scope, normalized = _path_in_scope(path)
            if not in_scope:
                continue
            identifier = item.get("id") or item.get("path")
            if not identifier:
                continue
            requests.append(ScanRequestModel(location=str(identifier), metainfo=normalized or path))
            if limit and len(requests) >= limit:
                break

        if batch:
            effective_batch_size = max(1, int(batch_size or 100))
            dsx_logging.info(
                f"Using OneDrive full-scan batch mode: effective_batch_size={effective_batch_size}"
            )
            for idx in range(0, len(requests), effective_batch_size):
                chunk = requests[idx:idx + effective_batch_size]
                if not chunk:
                    continue
                result = await connector.scan_file_request_batch(chunk)
                if result.status == StatusResponseEnum.SUCCESS:
                    enqueued_count += len(chunk)
                else:
                    dsx_logging.warning(
                        f"OneDrive batch enqueue failed for {len(chunk)} item(s): {result}"
                    )
        else:
            sem = asyncio.Semaphore(concurrency)

            async def enqueue(request: ScanRequestModel) -> int:
                async with sem:
                    result = await connector.scan_file_request(request)
                if result.status == StatusResponseEnum.SUCCESS:
                    return 1
                dsx_logging.warning(f"OneDrive enqueue failed for {request.metainfo}: {result}")
                return 0

            if requests:
                results = await asyncio.gather(*(enqueue(request) for request in requests))
                enqueued_count = sum(results)

        _SCAN_ENQ_COUNTER.set(enqueued_count)
        dsx_logging.info(f"Full scan enqueued {enqueued_count} item(s) (base='{base_path}', filter='{eff_filter}')")
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="Full scan invoked", description=f"enqueued={enqueued_count}")
    except Exception as exc:
        return StatusResponse(status=StatusResponseEnum.ERROR, message=str(exc))


@connector.preview
async def preview_provider(limit: int) -> list[str]:
    items: list[str] = []
    try:
        base_path = config.resolved_asset_base or ""
        eff_filter = (config.filter or "").strip()
        async for item in client.iter_files_recursive(base_path):
            if item.get("folder"):
                continue
            path = (item.get("path") or item.get("name") or "").strip('/')
            in_scope, normalized = _path_in_scope(path)
            if not in_scope:
                continue
            items.append(normalized or path)
            if len(items) >= max(1, limit):
                break
    except Exception:
        pass
    return items


@connector.item_action
async def item_action_handler(scan_info: ScanRequestModel) -> ItemActionStatusResponse:
    requested_action, target_path, target_filename = _resolve_requested_item_action(scan_info)
    dsx_logging.debug(f"OneDrive item_action_handler action={requested_action} target={scan_info.location}")
    if requested_action == ItemActionEnum.DELETE:
        try:
            target_id = await client.resolve_item_id(scan_info.location)
            await client.delete_file(target_id)
            return ItemActionStatusResponse(
                status=StatusResponseEnum.SUCCESS,
                item_action=requested_action,
                message="File deleted",
                description=f"Deleted item {scan_info.location}"
            )
        except Exception as exc:
            return ItemActionStatusResponse(status=StatusResponseEnum.ERROR, item_action=requested_action, message=str(exc))
    if requested_action in (ItemActionEnum.MOVE, ItemActionEnum.MOVE_TAG):
        try:
            dest_raw = target_path or ""
            dest_folder = _normalize_drive_path(dest_raw)
            await client.move_file(scan_info.location, dest_folder, new_name=target_filename)
            extra = ""
            if requested_action == ItemActionEnum.MOVE_TAG:
                extra = " Tagging skipped (not supported for OneDrive)."
            return ItemActionStatusResponse(
                status=StatusResponseEnum.SUCCESS,
                item_action=requested_action,
                message=f"File moved.{extra}",
                description=(
                    f"Moved item {scan_info.location} to "
                    f"{(dest_folder + '/' + target_filename) if target_filename and dest_folder else (target_filename or dest_folder or 'drive root')}"
                )
            )
        except Exception as exc:
            return ItemActionStatusResponse(status=StatusResponseEnum.ERROR, item_action=requested_action, message=str(exc))
    if requested_action == ItemActionEnum.TAG:
        return ItemActionStatusResponse(
            status=StatusResponseEnum.NOTHING,
            item_action=requested_action,
            message="Item action tag not supported for OneDrive",
        )
    return ItemActionStatusResponse(
        status=StatusResponseEnum.NOTHING,
        item_action=requested_action,
        message=f"Item action {requested_action.value} not implemented",
    )


@connector.read_file
async def read_file_handler(scan_info: ScanRequestModel):
    try:
        resp = await client.download_file(scan_info.location)

        async def agen():
            async for chunk in resp.aiter_bytes():
                yield chunk

        return StreamingResponse(agen(), media_type="application/octet-stream")
    except Exception as exc:
        return StatusResponse(status=StatusResponseEnum.ERROR, message=str(exc))


@connector.repo_check
async def repo_check_handler() -> StatusResponse:
    ok = await client.test_connection()
    if ok:
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="OneDrive connectivity success")
    return StatusResponse(status=StatusResponseEnum.ERROR, message="OneDrive connectivity failed")


@connector.webhook_event
async def webhook_handler(event: dict):
    dsx_logging.info("Processing OneDrive webhook event")
    payload = event if isinstance(event, dict) else {}
    notifications = payload.get("value") if isinstance(payload, dict) else None
    if isinstance(notifications, list) and notifications:
        expected_state_secret = getattr(config, "webhook_client_state", None)
        expected_state = expected_state_secret.get_secret_value() if expected_state_secret else None
        if expected_state:
            notifications = [n for n in notifications if n.get("clientState") == expected_state]
        seen_ids: Set[str] = set()
        enqueued = 0
        for note in notifications:
            data = note.get("resourceData") if isinstance(note, dict) else None
            if not isinstance(data, dict):
                continue
            item_id = str(data.get("id") or "").strip()
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            path = data.get("name")
            if path and data.get("parentReference"):
                path = build_drive_item_path(data.get("parentReference"), path)
            in_scope, normalized = _path_in_scope(path)
            if not in_scope:
                continue
            metainfo = normalized or path or item_id
            try:
                await connector.scan_file_request(ScanRequestModel(location=item_id, metainfo=str(metainfo)))
                enqueued += 1
            except Exception as exc:
                dsx_logging.warning(f"Failed to enqueue OneDrive item {item_id}: {exc}")
        try:
            delta_added = await _run_delta_sync(reason="webhook", exclude_ids=seen_ids)
            enqueued += delta_added
        except Exception as exc:
            dsx_logging.warning(f"Delta sync after webhook failed: {exc}")
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="Webhook processed", description=f"enqueued={enqueued}")

    ident = payload.get("id") or payload.get("item_id") or payload.get("path")
    if not ident:
        return StatusResponse(status=StatusResponseEnum.ERROR, message="Missing item identifier in webhook event")
    try:
        if isinstance(ident, str) and ("/" in ident or ":" in ident):
            location_id = await client.resolve_item_id(ident)
            metainfo = ident
        else:
            location_id = str(ident)
            path = await client.get_item_path(location_id)
            metainfo = path or location_id
        await connector.scan_file_request(ScanRequestModel(location=location_id, metainfo=metainfo))
        return StatusResponse(status=StatusResponseEnum.SUCCESS, message="Webhook processed")
    except Exception as exc:
        return StatusResponse(status=StatusResponseEnum.ERROR, message=f"Webhook error: {exc}")


@connector.asset_discovery(path=lambda asset: asset.metadata["discovery_path"])
async def asset_discovery_handler(
    asset_type: str = "folder", source: str = "configured_asset",
    limit: int = 100, cursor: str | None = None,
    asset_filter_mode: str | None = None, asset_filter_value: str | None = None,
):
    from shared.graph.drive_inventory import discover_drive_assets

    return await discover_drive_assets(client, asset_type, source, limit, cursor,
                                       asset_filter_mode, asset_filter_value)


@connector.object_listing
async def object_listing_handler(scope: str = "", limit: int = 1000, cursor: str | None = None):
    from shared.graph.drive_inventory import list_drive_objects

    return await list_drive_objects(client, scope, limit, cursor)
