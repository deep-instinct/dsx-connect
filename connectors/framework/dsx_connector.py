import asyncio
import importlib
import os
import sys
from pathlib import Path
import inspect
import contextvars
import uuid
from dataclasses import dataclass

from random import random
from typing import Any
from contextlib import asynccontextmanager
from fastapi.encoders import jsonable_encoder
from fastapi import FastAPI, APIRouter, Request, BackgroundTasks, Depends, HTTPException, Query
from typing import Callable, Awaitable, Optional

from starlette.responses import StreamingResponse, JSONResponse, Response

from connectors.framework.base_config import BaseConnectorConfig
from shared.models.connector_models import ObjectListingRequest
from shared.models.connector_models import AssetDiscoveryResponse, ObjectListingResponse, ScanRequestModel, ConnectorInstanceModel, ConnectorStatusEnum, \
    ItemActionEnum
from shared.routes import DSXConnectAPI, ConnectorAPI, service_url, API_PREFIX_V1, ConnectorPath, ScanPath, route_path, \
     format_route
from shared.models.status_responses import StatusResponse, StatusResponseEnum, ItemActionStatusResponse
from shared.auth.contracts import RequestAuthenticator
from shared.auth.config import build_request_authenticator
from shared.auth.dsx import DSXEnrollmentTokenProvider
from shared.auth.http import HeaderAuthenticator, authenticated_async_client
from shared.auth.secrets import SecretSource
from shared.dsx_logging import dsx_logging
from connectors.framework.connector_id import get_or_create_connector_uuid
import httpx
from shared.routes import ConnectorAPI
from connectors.framework.auth_hmac import (
    require_dsx_hmac,
    reload_settings as reload_connector_auth_settings,
    auth_enabled as connector_auth_enabled,
)
from connectors.framework.dsx_connect_sdk_loader import load_sdk
from pydantic import SecretStr

# Context variable to propagate a scan job id during full_scan
_SCAN_JOB_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar("scan_job_id", default=None)
_SCAN_ENQ_COUNTER: contextvars.ContextVar[int] = contextvars.ContextVar("scan_enq_counter", default=0)

# Legacy API key auth removed; HMAC verification now guards private routes when enabled.




# <end> API key config and validation

connector_api = None
NG_API_PREFIX_V1 = "api/v1"


@dataclass(frozen=True)
class ResolvedItemActionRequest:
    action: ItemActionEnum
    target: str | None = None
    filename: str | None = None
    tags: dict[str, str] | None = None
    preserve_relative_path: bool | None = None


def _sanitize_display_icon(raw: str | None) -> str | None:
    """Best-effort server-side validation for connector display_icon.

    - Limit length to 8KB
    - Allow only data URIs that begin with "data:image"
    - Allow raw <svg ...> markup but reject obvious dangerous patterns:
      script tags, event handlers, foreignObject, and http(s) external refs.
    Returns a safe string or None to drop.
    """
    if not raw:
        return None
    v = str(raw).strip()
    if not v:
        return None
    if len(v) > 8192:
        return None
    lower = v.lower()
    if lower.startswith("data:image"):
        return v
    if lower.startswith("<svg"):
        bad_tokens = (
            "<script", "onload=", "onerror=", "foreignobject", "<iframe",
            "xlink:href=\"http", "xlink:href='http", "href=\"http", "href='http",
            "url(http", "url(https"
        )
        if any(t in lower for t in bad_tokens):
            return None
        return v
    # Anything else is rejected
    return None


def _normalize_requested_item_action(value: str | None) -> str | None:
    if not value:
        return None
    normalized = str(value).strip().lower().replace("move_tag", "movetag")
    if normalized in {"nothing", "delete", "move", "tag", "movetag"}:
        return normalized
    return None


def _coerce_item_action_enum(value: str | None) -> ItemActionEnum | None:
    normalized = _normalize_requested_item_action(value)
    if normalized is None:
        return None
    if normalized == "movetag":
        return ItemActionEnum.MOVE_TAG
    return ItemActionEnum(normalized)


def _extract_requested_action_update(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    requested_action = payload.get("requested_action")
    if not isinstance(requested_action, dict):
        return None, None

    action = _normalize_requested_item_action(requested_action.get("type"))
    destination = requested_action.get("destination")
    move_metainfo: str | None = None
    if isinstance(destination, dict):
        raw = destination.get("path") or destination.get("prefix")
        if raw is not None:
            move_metainfo = str(raw).strip()
    elif isinstance(destination, str):
        move_metainfo = destination.strip()

    return action, move_metainfo


def resolve_item_action_request(
    scan_request: ScanRequestModel,
    *,
    default_action: ItemActionEnum,
    default_target: str | None = None,
    default_tags: dict[str, str] | None = None,
) -> ResolvedItemActionRequest:
    requested = getattr(scan_request, "requested_action", None)
    if requested is None or not requested.type:
        return ResolvedItemActionRequest(
            action=default_action,
            target=(str(default_target).strip() if default_target else None),
            filename=None,
            tags=dict(default_tags or {}),
            preserve_relative_path=None,
        )

    raw_type = str(requested.type).strip().lower().replace("move_tag", "movetag")
    try:
        action = ItemActionEnum.MOVE_TAG if raw_type == "movetag" else ItemActionEnum(raw_type)
    except Exception:
        return ResolvedItemActionRequest(
            action=default_action,
            target=(str(default_target).strip() if default_target else None),
            filename=None,
            tags=dict(default_tags or {}),
            preserve_relative_path=None,
        )

    destination = requested.destination or {}
    target = destination.get("path") or destination.get("prefix") or default_target
    filename = destination.get("filename")
    tags = {str(k): str(v) for k, v in (requested.tags or {}).items()}
    if action in (ItemActionEnum.TAG, ItemActionEnum.MOVE_TAG) and not tags:
        tags = dict(default_tags or {})

    details = requested.details or {}
    quarantine_target = details.get("quarantine_target") if isinstance(details, dict) else None
    preserve_relative_path = None
    if isinstance(quarantine_target, dict) and "preserve_relative_path" in quarantine_target:
        preserve_relative_path = bool(quarantine_target.get("preserve_relative_path"))

    return ResolvedItemActionRequest(
        action=action,
        target=(str(target).strip() if target else None),
        filename=(str(filename).strip() if filename else None),
        tags=tags,
        preserve_relative_path=preserve_relative_path,
    )


def apply_requested_action_config_update(
    payload: dict[str, Any],
    *,
    connector_config: Any,
    connector_running_model: Any | None = None,
) -> bool:
    changed = False
    requested_action_value, requested_move_metainfo = _extract_requested_action_update(payload)

    action_enum: ItemActionEnum | None = None
    if "item_action" in payload and isinstance(payload.get("item_action"), str):
        action_enum = _coerce_item_action_enum(payload.get("item_action"))
    elif requested_action_value:
        action_enum = _coerce_item_action_enum(requested_action_value)

    if action_enum is not None:
        try:
            setattr(connector_config, "item_action", action_enum)
            changed = True
        except Exception:
            pass
        if connector_running_model is not None:
            try:
                setattr(connector_running_model, "item_action", action_enum)
                changed = True
            except Exception:
                pass

    move_metainfo: str | None = None
    if "item_action_move_metainfo" in payload and isinstance(payload.get("item_action_move_metainfo"), str):
        move_metainfo = payload.get("item_action_move_metainfo", "").strip()
    elif requested_move_metainfo is not None:
        move_metainfo = requested_move_metainfo

    if move_metainfo is not None:
        try:
            setattr(connector_config, "item_action_move_metainfo", move_metainfo)
            changed = True
        except Exception:
            pass
        if connector_running_model is not None:
            try:
                setattr(connector_running_model, "item_action_move_metainfo", move_metainfo)
                changed = True
            except Exception:
                pass

    return changed


class DSXConnector:
    def __init__(self, connector_config: BaseConnectorConfig, *, control_plane_auth: RequestAuthenticator | None = None):
        self.connector_id = connector_config.name
        self.connector_config = connector_config

        self.register_with_core = bool(getattr(connector_config, "register_with_core", True))
        self.register_with_control_plane = bool(getattr(connector_config, "register_with_control_plane", False))
        self.connector_version = self._resolve_connector_version()

        # Ensure per-connector default data dir for UUID persistence in local/dev.
        # If DSXCONNECTOR_DATA_DIR is not set, derive it from the connector's config module path.
        try:
            if self.register_with_core and "DSXCONNECTOR_DATA_DIR" not in os.environ:
                mod_name = connector_config.__class__.__module__
                mod = sys.modules.get(mod_name)
                if mod and hasattr(mod, "__file__"):
                    cfg_path = Path(getattr(mod, "__file__")).resolve()
                    os.environ["DSXCONNECTOR_DATA_DIR"] = str(cfg_path.parent / "data")
        except Exception:
            pass

        uuid = self._resolve_legacy_connector_uuid()
        self.connector_instance_id = self._resolve_connector_instance_id(str(uuid))
        dsx_logging.debug(f"Logical connector {self.connector_id} using UUID: {uuid}")
        dsx_logging.debug(f"Connector runtime instance id: {self.connector_instance_id}")
        self.scan_request_count = 0
        # JWT enrollment + short-lived access token for dsx-connect auth
        self._enrollment_token: str | None = os.getenv("DSXCONNECT_ENROLLMENT_TOKEN") or None

        # Refresh connector auth settings now that .env has been loaded
        try:
            reload_connector_auth_settings()
        except Exception:
            pass

        if self._enrollment_token:
            try:
                hmac_mode = connector_auth_enabled()
            except Exception:
                hmac_mode = os.getenv("DSXCONNECTOR_AUTH__ENABLED", "").strip().lower() in ("1", "true", "yes")
            if hmac_mode:
                dsx_logging.info("Connector authentication: enrollment token provided; DSX-HMAC verification enabled.")
            else:
                dsx_logging.info("Connector authentication: enrollment token provided; DSX-HMAC verification disabled (DSXCONNECTOR_AUTH__ENABLED=false).")
        else:
            dsx_logging.debug("Connector authentication: no enrollment token detected (DSXCONNECT_ENROLLMENT_TOKEN unset).")

        # clean up URL if needed
        self.dsx_connect_url = str(connector_config.dsx_connect_url).rstrip('/')
        if not self.register_with_core:
            dsx_logging.info("Connector registration with 1g dsx-connect is disabled for this runtime.")
        self._ng_registered_integration_id = str(getattr(connector_config, "integration_id", "") or "").strip() or None
        if self.register_with_control_plane:
            dsx_logging.info("Connector registration with dsx-connect-v2 control plane is enabled.")

        self.connector_running_model = ConnectorInstanceModel(
            name=connector_config.name,
            display_name=(connector_config.display_name or None),
            display_icon=_sanitize_display_icon(getattr(connector_config, "display_icon", None) or None),
            uuid=uuid,
            # IMPORTANT: expose the connector under "<base>/<name>"
            url=f'{str(connector_config.connector_url).rstrip("/")}/{self.connector_id}',
            status=ConnectorStatusEnum.STARTING,
            item_action=connector_config.item_action,
            item_action_move_metainfo=connector_config.item_action_move_metainfo,
            asset=connector_config.asset,
            asset_display_name=getattr(connector_config, 'asset_display_name', None) or None,
            filter=connector_config.filter
        )

        self.startup_handler: Optional[Callable[[ConnectorInstanceModel], Awaitable[ConnectorInstanceModel]]] = None
        self.shutdown_handler: Optional[Callable[[], Awaitable[None]]] = None

        self.full_scan_handler: Optional[Callable[[ScanRequestModel], StatusResponse]] = None
        self.item_action_handler: Optional[Callable[[ScanRequestModel], ItemActionStatusResponse]] = None
        self.read_file_handler: Optional[Callable[[ScanRequestModel], StreamingResponse | StatusResponse]] = None
        self.webhook_handler: Optional[Callable[[ScanRequestModel], StatusResponse]] = None
        self.asset_discovery_handler: Optional[Callable[..., Awaitable[AssetDiscoveryResponse] | AssetDiscoveryResponse]] = None
        self.object_listing_handler: Optional[Callable[..., Awaitable[ObjectListingResponse] | ObjectListingResponse]] = None

        # Allow sync OR async repo check that returns bool
        self.repo_check_connection_handler: Optional[Callable[[], bool | Awaitable[bool]]] = None

        self.config_handler: Optional[Callable[[ConnectorInstanceModel], Awaitable[ConnectorInstanceModel]]] = None
        self.config_update_handler: Optional[Callable[[dict], Awaitable[Any]]] = None
        # Optional preview provider: returns up to N sample item identifiers
        self.preview_provider: Optional[Callable[[int], Awaitable[list[str]]]] = None
        # Optional estimate provider: returns {"count": int|None, "confidence": "exact"|"unknown"}
        self.estimate_provider: Optional[Callable[[], Awaitable[dict]]] = None
        self._reg_retry_task: asyncio.Task | None = None
        # --- heartbeat (refreshes presence/TTL via register endpoint) ---
        self._hb_task: asyncio.Task | None = None
        self.HEARTBEAT_INTERVAL_SECONDS: int = 60  # <= half of server TTL (120s) is safe

        # httpx verify option for outbound calls to dsx-connect
        if not connector_config.verify_tls:
            self._httpx_verify = False
        elif connector_config.ca_bundle:
            self._httpx_verify = connector_config.ca_bundle
        else:
            self._httpx_verify = True

        # Compose one outbound authentication instance per control-plane connection.
        self._owns_control_plane_auth = control_plane_auth is None
        self._control_plane_auth = control_plane_auth or (
            build_request_authenticator(connector_config.control_plane_auth, verify=self._httpx_verify)
            if connector_config.control_plane_auth else HeaderAuthenticator(
                "X-Enrollment-Token", SecretSource(lambda: self._enrollment_token), optional=True,
            )
        )

        self._legacy_token_provider = DSXEnrollmentTokenProvider(
            service_url(self.dsx_connect_url, API_PREFIX_V1, DSXConnectAPI.CONNECTORS_PREFIX, "token"),
            SecretSource(lambda: self._enrollment_token), verify=self._httpx_verify,
        )

        # Prefer dsx_connect_sdk root client domains for legacy core API calls.
        self._sdk = None
        try:
            sdk_client_cls, _core_error_cls = load_sdk()
            if sdk_client_cls:
                self._sdk = sdk_client_cls(
                    base_url=self.dsx_connect_url,
                    timeout=20.0,
                    verify=self._httpx_verify,
                    auth_header_builder=self._dsx_hmac_headers,
                )
        except Exception:
            self._sdk = None
    
        # Initialize FastAPI app (lifespan handles registration + shutdown)
        self._initialize_app()

    def _dsx_hmac_headers(self, method: str, url: str, body: bytes | None) -> dict[str, str] | None:
        """Build DSX-HMAC headers for outbound calls when runtime credentials exist."""
        try:
            from connectors.framework.auth_hmac import build_outbound_auth_header
            header = build_outbound_auth_header(method, url, body)
        except Exception:
            header = None
        if header:
            return {"Authorization": header}
        return None

    # --------- FastAPI lifespan: startup/shutdown ----------
    def _build_app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            # ============ startup ============
            if self.startup_handler:
                # let plugin customize model (but NOT set READY)
                self.connector_running_model = await self.startup_handler(self.connector_running_model)

            if not self._has_enabled_control_plane_registration():
                repo_ok = await self._safe_repo_check_ok()
                if repo_ok:
                    self.connector_running_model.status = ConnectorStatusEnum.READY
                    dsx_logging.info("Connector is READY (registration disabled, repo check OK).")
                else:
                    self.connector_running_model.status = ConnectorStatusEnum.STARTING
                    dsx_logging.info("Registration disabled and repo check not ready; connector remains STARTING.")
            else:
                # Try register once; if not READY, start background retry loop
                register_resp = await self.register_enabled_control_planes()
                if register_resp.status == StatusResponseEnum.SUCCESS:
                    # Check repo before READY
                    repo_ok = await self._safe_repo_check_ok()
                    if repo_ok:
                        self.connector_running_model.status = ConnectorStatusEnum.READY
                        dsx_logging.info("Connector is READY (registration + repo check OK).")
                        if self.register_with_control_plane:
                            await self.heartbeat_ng_control_plane()
                        # Ensure heartbeat loop is running to refresh presence TTL in dsx-connect
                        self._start_heartbeat()
                    else:
                        self.connector_running_model.status = ConnectorStatusEnum.STARTING
                        dsx_logging.info("Registration OK but repo check not ready; entering retry loop.")
                        self._start_retry_loop()
                else:
                    self.connector_running_model.status = ConnectorStatusEnum.STARTING
                    dsx_logging.warning(f"Connector registration failed: {register_resp.message}; entering retry loop.")
                    self._start_retry_loop()

            # Hand control to FastAPI server
            yield

            # ============ shutdown ============
            # stop loops if running
            await self._cancel_heartbeat()
            await self._cancel_retry_loop()

            if not self.register_with_core:
                dsx_logging.info("Skipping connector unregister because registration is disabled.")
            else:
                # unregister
                unregister_resp = await self.unregister_connector()
                if unregister_resp.status == StatusResponseEnum.SUCCESS:
                    dsx_logging.info(f"Unregistered connector OK: {unregister_resp.message}")
                else:
                    dsx_logging.warning(f"Connector unregistration failed: {unregister_resp.message}")

            # plugin shutdown
            try:
                if self.shutdown_handler:
                    await self.shutdown_handler()
            finally:
                await self._legacy_token_provider.close()
                if self._owns_control_plane_auth:
                    await self._control_plane_auth.close()

        docs_enabled = not connector_auth_enabled()
        return FastAPI(
            title=f"{self.connector_running_model.name} [dsx-connector]",
            description=f"API for dsx-connector: {self.connector_running_model.name} (UUID: {self.connector_running_model.uuid})",
            lifespan=lifespan,
            docs_url="/docs" if docs_enabled else None,
            redoc_url="/redoc" if docs_enabled else None,
            openapi_url="/openapi.json" if docs_enabled else None,
        )

        # Build router after app so we can re-use helper if needed

    def _initialize_app(self) -> None:
        """Create the FastAPI app and register routes (once per process)."""
        global connector_api
        connector_api = self._build_app()
        connector_api.include_router(DSXAConnectorRouter(self))

    # ----------------- decorator registrations -----------------

    def startup(self, func: Callable[[ConnectorInstanceModel], Awaitable[ConnectorInstanceModel]]):
        self.startup_handler = func
        return func

    def shutdown(self, func: Callable[[], Awaitable[None]]):
        self.shutdown_handler = func
        return func

    def full_scan(self, func: Callable[[ScanRequestModel], StatusResponse]):
        self.full_scan_handler = func
        return func

    def item_action(self, func: Callable[[ScanRequestModel], ItemActionStatusResponse]):
        self.item_action_handler = func
        return func

    def read_file(self, func: Callable[[ScanRequestModel], StreamingResponse | StatusResponse]):
        self.read_file_handler = func
        return func

    def repo_check(self, func: Callable[[], bool | Awaitable[bool]]):
        """Register a function to check repository connectivity (sync or async, must return bool)."""
        self.repo_check_connection_handler = func
        return func

    def webhook_event(self, func: Callable[[ScanRequestModel], StreamingResponse | StatusResponse]):
        self.webhook_handler = func
        return func

    def config(self, func: Callable[[ConnectorInstanceModel], Awaitable[ConnectorInstanceModel]]):
        self.config_handler = func
        return func

    def config_update(self, func: Callable[[dict], Awaitable[Any]]):
        self.config_update_handler = func
        return func

    def preview(self, func: Callable[[int], Awaitable[list[str]]]):
        """Register a function to return up to N preview items (strings)."""
        self.preview_provider = func
        return func

    def asset_discovery(self, func=None, *, path=None):
        """Register inventory and its connector-defined discovery matching path."""
        from functools import wraps
        from shared.discovery.filters import DiscoveryFilter, filter_assets

        def register(handler):
            @wraps(handler)
            async def filtered(*args, **kwargs):
                rules = DiscoveryFilter(self.connector_config.discovery_filter)
                if rules.rules and path is None:
                    return AssetDiscoveryResponse(asset_type="asset", status="unsupported", unsupported=True,
                                                  message="discovery_filter_mapping_not_supported")
                result = handler(*args, **kwargs)
                if inspect.isawaitable(result):
                    result = await result
                response = result if isinstance(result, AssetDiscoveryResponse) else AssetDiscoveryResponse.model_validate(result)
                return filter_assets(response, rules, path) if rules.rules else response
            self.asset_discovery_handler = filtered
            return filtered
        return register(func) if func is not None else register

    def object_listing(self, func: Callable[..., Awaitable[ObjectListingResponse] | ObjectListingResponse]):
        """Register a paged, non-mutating object listing provider for protected scopes."""
        self.object_listing_handler = func
        return func

    def estimate(self, func: Callable[[], Awaitable[dict]]):
        """Register a function to return an estimate dict {count, confidence}."""
        self.estimate_provider = func
        return func

    # ----------------- helpers -----------------

    def _has_enabled_control_plane_registration(self) -> bool:
        return self.register_with_core or self.register_with_control_plane

    def _resolve_legacy_connector_uuid(self) -> str:
        if self.register_with_core:
            return get_or_create_connector_uuid()
        return str(uuid.uuid4())

    def _resolve_connector_instance_id(self, fallback_uuid: str) -> str:
        explicit = str(getattr(self.connector_config, "instance_id", "") or "").strip()
        if explicit:
            return explicit
        for env_name in ("POD_UID", "HOSTNAME"):
            value = os.getenv(env_name, "").strip()
            if value:
                return f"{self.connector_id}:{value}"
        return fallback_uuid

    def _start_retry_loop(self):
        if self._reg_retry_task is None or self._reg_retry_task.done():
            self._reg_retry_task = asyncio.create_task(self._registration_retry_loop(), name="dsxconn-reg-retry")

    async def _cancel_retry_loop(self):
        task = self._reg_retry_task
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._reg_retry_task = None
        
    def _start_heartbeat(self) -> None:
        """Start a background task to refresh connector registration periodically."""
        if self._hb_task is None or self._hb_task.done():
            self._hb_task = asyncio.create_task(self._heartbeat_loop(), name="dsxconn-heartbeat")

    async def _cancel_heartbeat(self) -> None:
        task = self._hb_task
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._hb_task = None

    # ---- Auth helpers (dsx-connect API) ----
    def _apply_access_token(self, data: dict | None):
        try:
            self._legacy_token_provider.update(data)
        except Exception:
            pass

    def _auth_headers(self) -> dict:
        return HeaderAuthenticator(
            "Authorization", SecretSource(self._legacy_token_provider.peek), prefix="Bearer ", optional=True,
        ).headers_sync()

    async def _ensure_access_token(self):
        if not self._enrollment_token:
            return
        try:
            await self._legacy_token_provider.get_token()
        except Exception:
            pass

    async def _heartbeat_loop(self) -> None:
        """Periodically (re)register to refresh presence TTL in dsx-connect."""
        interval = max(5, int(getattr(self, "HEARTBEAT_INTERVAL_SECONDS", 60)))
        while True:
            try:
                await asyncio.sleep(interval)
                res = await self.register_enabled_control_planes(heartbeat=True)
                if res.status == StatusResponseEnum.SUCCESS:
                    # keep quiet in steady state to avoid log spam
                    continue
                # On failures, log at warning with concise message
                dsx_logging.warning(f"Heartbeat register failed: {getattr(res, 'message', 'unknown')}")
            except asyncio.CancelledError:
                break
            except Exception as e:
                # Non-fatal; try again next tick
                dsx_logging.debug(f"Heartbeat loop error: {e}", exc_info=True)

    async def _safe_repo_check_ok(self) -> bool:
        """
        Run repo check if provided; accept sync/async and multiple return shapes.

        Supported return types from connector @repo_check handler:
        - bool: True/False directly
        - StatusResponse: success => True, error => False
        - dict-like: interpreted if it contains a "status" field equal to "success"

        Defaults to True when no handler is registered.
        """
        if not self.repo_check_connection_handler:
            return True
        try:
            res = self.repo_check_connection_handler()
            if inspect.isawaitable(res):
                res = await res  # type: ignore[assignment]
            return self._repo_check_result_ok(res)
        except Exception as e:
            dsx_logging.warning(f"repo_check raised error: {e}")
            return False

    @staticmethod
    def _repo_check_result_ok(res: Any) -> bool:
        # Normalize common return types to a boolean.
        try:
            from shared.models.status_responses import StatusResponse, StatusResponseEnum  # local import
        except Exception:  # pragma: no cover - defensive
            StatusResponse = None  # type: ignore
            StatusResponseEnum = None  # type: ignore

        if isinstance(res, bool):
            return res

        if StatusResponse is not None and isinstance(res, StatusResponse):
            try:
                return res.status == StatusResponseEnum.SUCCESS  # type: ignore[union-attr]
            except Exception:
                return False

        if isinstance(res, dict):
            status = str(res.get("status", "")).lower()
            return status == "success"

        if isinstance(res, Response):
            if getattr(res, "status_code", 500) >= 400:
                return False
            body = getattr(res, "body", b"")
            if isinstance(body, (bytes, bytearray)) and body:
                try:
                    payload = jsonable_encoder(__import__("json").loads(body))
                except Exception:
                    return True
                if isinstance(payload, dict) and "status" in payload:
                    return str(payload.get("status", "")).lower() == "success"
            return True

        return bool(res)

    # ----------------- outward calls -----------------

    def _ng_platform(self) -> str:
        explicit = str(getattr(self.connector_config, "platform", "") or "").strip()
        if explicit:
            return explicit
        known = {
            "google-cloud-storage-connector": "gcs",
            "filesystem-connector": "filesystem",
            "aws-s3-connector": "s3",
            "azure-blob-storage-connector": "azure_blob_storage",
            "sharepoint-connector": "sharepoint",
            "onedrive-connector": "onedrive",
            "m365-mail-connector": "m365_mail",
            "salesforce-connector": "salesforce",
        }
        return known.get(self.connector_id, self.connector_id.removesuffix("-connector"))

    def _ng_platform_key(self) -> str:
        explicit = str(getattr(self.connector_config, "platform_key", "") or "").strip()
        if explicit:
            return explicit
        asset = str(getattr(self.connector_config, "asset", "") or "").strip()
        if asset:
            return asset
        return self.connector_id

    def _ng_capabilities(self) -> dict[str, Any]:
        capabilities: dict[str, Any] = {
            "discover": self.asset_discovery_handler is not None,
            "read": self.read_file_handler is not None,
            "remediate": self.item_action_handler is not None,
        }
        capabilities["enumerate"] = capabilities["discover"]
        capabilities["monitor"] = bool(getattr(self.connector_config, "monitor", False))
        capabilities["events"] = capabilities["monitor"]
        explicit = getattr(self.connector_config, "capabilities", {}) or {}
        if isinstance(explicit, dict):
            for key, value in explicit.items():
                capabilities[str(key)] = bool(value)
        capabilities["enumeration_filter"] = bool(self.object_listing_handler and "protection_policy" in inspect.signature(self.object_listing_handler).parameters)
        capabilities.setdefault("write", False)
        return capabilities

    def _ng_health(self) -> str:
        status_value = getattr(self.connector_running_model.status, "value", str(self.connector_running_model.status))
        if status_value == ConnectorStatusEnum.READY.value:
            return "healthy"
        if status_value == ConnectorStatusEnum.FAILED_INIT.value:
            return "unhealthy"
        return "degraded"

    def _resolve_connector_version(self) -> str | None:
        for env_name in ("DSXCONNECTOR_VERSION", "APP_VERSION"):
            value = os.getenv(env_name)
            if value:
                return value

        explicit = getattr(self.connector_config, "connector_version", None)
        if explicit:
            return str(explicit)

        config_module_name = self.connector_config.__class__.__module__
        package_name = config_module_name.rsplit(".", 1)[0] if "." in config_module_name else ""
        if not package_name:
            return None
        try:
            version_module = importlib.import_module(f"{package_name}.version")
        except Exception:
            return None
        version = getattr(version_module, "CONNECTOR_VERSION", None)
        return str(version) if version else None

    def version_payload(self) -> dict[str, Any]:
        return {
            "connector_name": self.connector_running_model.name,
            "connector_id": self.connector_id,
            "connector_instance_id": self.connector_instance_id,
            "version": self.connector_version,
        }

    def _control_plane_client(self, *, timeout):
        return authenticated_async_client(self._control_plane_auth, self.dsx_connect_url,
                                          verify=self._httpx_verify, timeout=timeout)

    async def enabled_monitor_scopes(self) -> list[dict]:
        """Read current protection configuration; never infer protection from IAM."""
        integration_id = self._ng_registered_integration_id
        if not integration_id:
            return []
        base = self.dsx_connect_url.rstrip("/") + "/api/v1/control-plane"
        async with self._control_plane_client(timeout=10) as client:
            integration = await client.get(base + "/integrations/" + integration_id)
            integration.raise_for_status()
            integration_config = integration.json()
            if not integration_config.get("enabled"):
                return []
            response = await client.get(base + "/scopes", params={"integration_id": integration_id})
            response.raise_for_status()
            from shared.protection.filters import resolve_selection_policy
            scopes = [scope for scope in response.json() if scope.get("integration_id") == integration_id
                      and scope.get("enabled") and scope.get("mode") == "monitor"]
            for scope in scopes:
                scope["protection_policy"] = resolve_selection_policy(
                    integration_config.get("config"), scope.get("post_scan_policy"))
            return scopes

    def _selection_labels(self):
        return {**(getattr(self.connector_config, "connector_labels", {}) or {}),
                "selection": {
                    "format": "rsync-filter-v3",
                    "protection_restriction": getattr(self.connector_config, "protection_restriction", ""),
                    "legacy_filter": getattr(self.connector_config, "filter", ""),
                    "legacy_root": getattr(self.connector_config, "asset", ""),
                }}

    def _ng_registration_payload(self) -> dict[str, Any]:
        integration_id = str(getattr(self.connector_config, "integration_id", "") or "").strip() or None
        payload: dict[str, Any] = {
            "connector_instance_id": self.connector_instance_id,
            "integration_id": integration_id,
            "platform": self._ng_platform(),
            "platform_key": self._ng_platform_key(),
            "display_name": self.connector_running_model.display_name or self.connector_running_model.name,
            "connector_name": self.connector_running_model.name,
            "connector_version": self.connector_version,
            "base_url": self.connector_running_model.url,
            "capabilities": self._ng_capabilities(),
            "health": self._ng_health(),
            "labels": self._selection_labels(),
            "lease_seconds": int(getattr(self.connector_config, "lease_seconds", 120) or 120),
        }
        return {key: value for key, value in payload.items() if value is not None}

    def _ng_heartbeat_payload(self) -> dict[str, Any]:
        return {
            "health": self._ng_health(),
            "connector_version": self.connector_version,
            "capabilities": self._ng_capabilities(),
            "labels": self._selection_labels(),
            "lease_seconds": int(getattr(self.connector_config, "lease_seconds", 120) or 120),
        }

    async def register_enabled_control_planes(self, *, heartbeat: bool = False) -> StatusResponse:
        if not self._has_enabled_control_plane_registration():
            return StatusResponse(
                status=StatusResponseEnum.SUCCESS,
                message="Registration disabled",
                description="No control-plane registration modes are enabled.",
            )

        failures: list[str] = []
        if self.register_with_core:
            one_g = await self.register_connector(self.connector_running_model)
            if one_g.status != StatusResponseEnum.SUCCESS:
                failures.append(f"1g: {one_g.message}")

        if self.register_with_control_plane:
            ng = await self.heartbeat_ng_control_plane() if heartbeat else await self.register_ng_control_plane()
            if ng.status != StatusResponseEnum.SUCCESS:
                failures.append(f"ng: {ng.message}")

        if failures:
            return StatusResponse(
                status=StatusResponseEnum.ERROR,
                message="Registration failed",
                description="; ".join(failures),
            )
        return StatusResponse(
            status=StatusResponseEnum.SUCCESS,
            message="Registered",
            description="Enabled control-plane registrations succeeded.",
        )

    async def register_ng_control_plane(self) -> StatusResponse:
        if not self.register_with_control_plane:
            return StatusResponse(
                status=StatusResponseEnum.SUCCESS,
                message="NG registration disabled",
                description="register_with_control_plane=false",
            )
        url = service_url(self.dsx_connect_url, NG_API_PREFIX_V1, "control-plane", "connectors", "register")
        try:
            async with self._control_plane_client(timeout=20.0) as client:
                resp = await client.post(url, json=self._ng_registration_payload())
                resp.raise_for_status()
                data = resp.json()
            if isinstance(data, dict) and data.get("integration_id"):
                self._ng_registered_integration_id = str(data["integration_id"])
            dsx_logging.info(
                "Registered connector with dsx-connect-v2 control plane: %s",
                data.get("connector_instance_id", self.connector_instance_id) if isinstance(data, dict) else self.connector_instance_id,
            )
            return StatusResponse(status=StatusResponseEnum.SUCCESS, message="Registered with dsx-connect-v2", description=url)
        except httpx.RequestError as e:
            dsx_logging.warning(f"v2 connector registration request error: {e}. Verify dsx-connect-v2 URL, scheme and port.")
            return StatusResponse(status=StatusResponseEnum.ERROR, message="NG registration failed", description=str(e))
        except httpx.HTTPStatusError as e:
            dsx_logging.error(f"v2 connector registration rejected: HTTP {e.response.status_code} {e.response.text}")
            return StatusResponse(status=StatusResponseEnum.ERROR, message="NG registration failed", description=e.response.text)
        except Exception as e:
            dsx_logging.error("Unexpected error during v2 connector registration", exc_info=True)
            return StatusResponse(status=StatusResponseEnum.ERROR, message="NG registration failed", description=str(e))

    async def heartbeat_ng_control_plane(self) -> StatusResponse:
        if not self.register_with_control_plane:
            return StatusResponse(
                status=StatusResponseEnum.SUCCESS,
                message="NG heartbeat disabled",
                description="register_with_control_plane=false",
            )
        instance_id = self.connector_instance_id
        url = service_url(
            self.dsx_connect_url,
            NG_API_PREFIX_V1,
            "control-plane",
            "connectors",
            instance_id,
            "heartbeat",
        )
        try:
            async with self._control_plane_client(timeout=10.0) as client:
                resp = await client.post(url, json=self._ng_heartbeat_payload())
                if resp.status_code == 404:
                    return await self.register_ng_control_plane()
                resp.raise_for_status()
            return StatusResponse(status=StatusResponseEnum.SUCCESS, message="Heartbeat sent to dsx-connect-v2", description=url)
        except httpx.RequestError as e:
            return StatusResponse(status=StatusResponseEnum.ERROR, message="NG heartbeat failed", description=str(e))
        except httpx.HTTPStatusError as e:
            return StatusResponse(status=StatusResponseEnum.ERROR, message="NG heartbeat failed", description=e.response.text)
        except Exception as e:
            dsx_logging.debug(f"NG heartbeat error: {e}", exc_info=True)
            return StatusResponse(status=StatusResponseEnum.ERROR, message="NG heartbeat failed", description=str(e))

    async def _is_job_paused_or_cancelled(self, job_id: str) -> bool:
        try:
            async with httpx.AsyncClient(verify=self._httpx_verify, timeout=5.0) as client:
                raw_url = service_url(
                    self.dsx_connect_url,
                    API_PREFIX_V1,
                    DSXConnectAPI.SCAN_PREFIX,
                    ScanPath.JOBS,
                    f"{job_id}",
                    "raw",
                )
                r = await client.get(raw_url)
                if r.status_code != 200:
                    return False
                data = r.json().get("data", {})
                return data.get("paused") == "1" or data.get("cancel") == "1"
        except Exception:
            return False

    def _prepare_scan_request_common(
        self,
        scan_request: ScanRequestModel,
        *,
        count_enqueued: bool = True,
    ) -> tuple[bool, StatusResponse | None]:
        if self.connector_running_model.status != ConnectorStatusEnum.READY:
            dsx_logging.warning(
                "Skipping scan request for %s because connector is not registered with dsx-connect (status=%s).",
                scan_request.location,
                self.connector_running_model.status.value,
            )
            return False, StatusResponse(
                status=StatusResponseEnum.ERROR,
                description="Connector not registered with dsx-connect",
                message="Scan request skipped because dsx-connect is unavailable.",
            )

        if self.connector_running_model.item_action_move_metainfo in scan_request.location:
            return False, StatusResponse(
                status=StatusResponseEnum.NOTHING,
                description="Quarantine path",
                message=f"Skip {scan_request.location}",
            )

        scan_request.connector = self.connector_running_model
        scan_request.connector_url = self.connector_running_model.url
        if not getattr(scan_request, "scan_job_id", None):
            job_ctx = _SCAN_JOB_ID.get()
            scan_request.scan_job_id = job_ctx or str(uuid.uuid4())
        try:
            if count_enqueued and _SCAN_JOB_ID.get() == scan_request.scan_job_id:
                c = _SCAN_ENQ_COUNTER.get()
                _SCAN_ENQ_COUNTER.set(c + 1)
        except Exception:
            pass
        return True, None

    async def _post_json_with_optional_hmac(self, url: str, payload: Any):
        # SDK path is preferred; this method remains as fallback helper for legacy call sites.
        if self._sdk is not None:
            try:
                if str(url).endswith('/request_batch'):
                    out = await self._sdk.scan.request_batch(payload)
                else:
                    out = await self._sdk.scan.request(payload)

                class _Resp:
                    status_code = 200
                    content = b'{}'

                    def __init__(self, data):
                        self._data = data

                    def raise_for_status(self):
                        return None

                    def json(self):
                        return self._data

                return _Resp(out)
            except Exception:
                # Fallback to legacy HTTPX path below.
                pass

        async with httpx.AsyncClient(verify=self._httpx_verify) as client:
            import json as _json
            try:
                content = _json.dumps(payload, separators=(",", ":")).encode()
                hdrs = self._dsx_hmac_headers("POST", url, content)
                return await client.post(url, content=content, headers=hdrs or None)
            except Exception:
                hdrs = self._dsx_hmac_headers("POST", url, b"")
                return await client.post(url, json=payload, headers=hdrs or None)

    async def get_core_scan_batch_capabilities(self) -> dict[str, Any]:
        defaults = {"enabled": False, "default_size": 10, "max_size": 100}
        try:
            now = asyncio.get_running_loop().time()
            cache = getattr(self, "_scan_batch_cap_cache", None)
            if cache and (now - cache.get("ts", 0.0)) < 30.0:
                return cache.get("data", defaults)
        except Exception:
            pass

        out = dict(defaults)
        try:
            if self._sdk is not None:
                data = await self._sdk.core.get_config()
            else:
                url = service_url(self.dsx_connect_url, API_PREFIX_V1, DSXConnectAPI.CONFIG)
                async with httpx.AsyncClient(verify=self._httpx_verify, timeout=5.0) as client:
                    resp = await client.get(url)
                data = resp.json() if resp.status_code == 200 else {}

            workers = (data or {}).get("workers") or {}
            out["enabled"] = bool(workers.get("scan_request_batch_enabled", False))
            out["default_size"] = max(1, int(workers.get("scan_request_batch_default_size", 10)))
            out["max_size"] = max(1, int(workers.get("scan_request_batch_max_size", 100)))
        except Exception:
            pass
        try:
            self._scan_batch_cap_cache = {
                "ts": asyncio.get_running_loop().time(),
                "data": out,
            }
        except Exception:
            pass
        return out

    async def scan_file_request(self, scan_request: ScanRequestModel) -> StatusResponse:
        ok, response = self._prepare_scan_request_common(scan_request)
        if not ok:
            return response or StatusResponse(status=StatusResponseEnum.ERROR, message="scan request skipped")

        # Respect job pause: best-effort pre-check against dsx-connect job state
        try:
            job_id = getattr(scan_request, "scan_job_id", None)
            if job_id and _SCAN_JOB_ID.get() == job_id and await self._is_job_paused_or_cancelled(job_id):
                dsx_logging.debug(f"Job {job_id} paused/cancelled; skipping enqueue for {scan_request.location}")
                return StatusResponse(
                    status=StatusResponseEnum.NOTHING,
                    message="Job paused",
                    description=f"scan_job_id={job_id}",
                )
        except Exception:
            # Non-fatal: continue enqueue if state check fails
            pass
        try:
            if self._should_enqueue_scans_with_ng():
                return await self._scan_file_request_ng(scan_request)

            payload = jsonable_encoder(scan_request, exclude={"scan_source"})
            if self._sdk is not None:
                body = await self._sdk.scan.request(payload)
            else:
                url = service_url(self.dsx_connect_url, API_PREFIX_V1, DSXConnectAPI.SCAN_PREFIX, ScanPath.REQUEST)
                resp = await self._post_json_with_optional_hmac(url, payload)
                resp.raise_for_status()
                body = resp.json()
            self.scan_request_count += 1
            return StatusResponse(**body)
        except Exception as e:
            status_code = getattr(e, "status_code", None)
            if status_code:
                dsx_logging.error("HTTP error during scan request", exc_info=True)
                return StatusResponse(
                    status=StatusResponseEnum.ERROR,
                    description="Failed to send scan request",
                    message=f"HTTP {status_code}: {getattr(e, 'payload', e)}",
                )
            if isinstance(e, httpx.ConnectError):
                dsx_logging.warning("dsx-connect unreachable during scan request: %s", e)
                return StatusResponse(
                    status=StatusResponseEnum.ERROR,
                    description="dsx-connect unreachable",
                    message="Failed to deliver scan request; dsx-connect not reachable.",
                )
            dsx_logging.error("Unexpected error during scan request", exc_info=True)
            return StatusResponse(status=StatusResponseEnum.ERROR, description="Unexpected error in scan request", message=str(e))

    async def scan_file_request_batch(self, scan_requests: list[ScanRequestModel], batch_size: int | None = None) -> StatusResponse:
        if not scan_requests:
            return StatusResponse(status=StatusResponseEnum.NOTHING, message="No scan requests", description="empty_batch")

        prepared: list[dict[str, Any]] = []
        prepared_requests: list[ScanRequestModel] = []
        skipped = 0
        for req in scan_requests:
            ok, _ = self._prepare_scan_request_common(req, count_enqueued=False)
            if not ok:
                skipped += 1
                continue
            prepared.append(jsonable_encoder(req, exclude={"scan_source"}))
            prepared_requests.append(req)

        if not prepared:
            return StatusResponse(
                status=StatusResponseEnum.NOTHING,
                message="No scan requests queued",
                description=f"all_skipped={skipped}",
            )

        try:
            job_id = getattr(scan_requests[0], "scan_job_id", None)
            if job_id and _SCAN_JOB_ID.get() == job_id and await self._is_job_paused_or_cancelled(job_id):
                return StatusResponse(
                    status=StatusResponseEnum.NOTHING,
                    message="Job paused",
                    description=f"scan_job_id={job_id}",
                )
        except Exception:
            pass

        payload: dict[str, Any] = {"requests": prepared}
        if isinstance(batch_size, int) and batch_size > 0:
            payload["batch_size"] = batch_size

        try:
            if self._should_enqueue_scans_with_ng():
                return await self._scan_file_request_batch_ng(prepared_requests)

            if self._sdk is not None:
                body = await self._sdk.scan.request_batch(payload)
            else:
                url = service_url(self.dsx_connect_url, API_PREFIX_V1, DSXConnectAPI.SCAN_PREFIX, "request_batch")
                resp = await self._post_json_with_optional_hmac(url, payload)
                resp.raise_for_status()
                body = resp.json() if resp.content else {}
            queued = int((body or {}).get("queued_items") or len(prepared))
            self.scan_request_count += queued
            try:
                if prepared:
                    job_id = getattr(scan_requests[0], "scan_job_id", None)
                    if job_id and _SCAN_JOB_ID.get() == job_id:
                        c = _SCAN_ENQ_COUNTER.get()
                        _SCAN_ENQ_COUNTER.set(c + queued)
            except Exception:
                pass
            return StatusResponse(
                status=StatusResponseEnum.SUCCESS,
                message=f"Batch scan queued ({queued} items)",
                description=f"batch_size={payload.get('batch_size', 'default')} skipped={skipped}",
            )
        except Exception as e:
            status_code = getattr(e, "status_code", None)
            if status_code:
                dsx_logging.error("HTTP error during batch scan request", exc_info=True)
                return StatusResponse(
                    status=StatusResponseEnum.ERROR,
                    description="Failed to send batch scan request",
                    message=f"HTTP {status_code}: {getattr(e, 'payload', e)}",
                )
            if isinstance(e, httpx.ConnectError):
                dsx_logging.warning("dsx-connect unreachable during batch scan request: %s", e)
                return StatusResponse(
                    status=StatusResponseEnum.ERROR,
                    description="dsx-connect unreachable",
                    message="Failed to deliver batch scan request; dsx-connect not reachable.",
                )
            dsx_logging.error("Unexpected error during batch scan request", exc_info=True)
            return StatusResponse(
                status=StatusResponseEnum.ERROR,
                description="Unexpected error in batch scan request",
                message=str(e),
            )

    def _should_enqueue_scans_with_ng(self) -> bool:
        return self.register_with_control_plane and not self.register_with_core

    def _ng_scan_batch_payload(self, scan_requests: list[ScanRequestModel]) -> dict[str, Any]:
        integration_id = self._ng_registered_integration_id
        if not integration_id:
            raise ValueError("dsx-connect-v2 integration_id is not available; connector must register before enqueueing scans")

        source = "connector"
        for scan_request in scan_requests:
            hinted_source = str(getattr(scan_request, "scan_source", "") or "").strip()
            if hinted_source:
                source = hinted_source
                break

        items: list[dict[str, Any]] = []
        for scan_request in scan_requests:
            encoded = jsonable_encoder(scan_request)
            object_identity = str(scan_request.metainfo or scan_request.location)
            item_payload: dict[str, Any] = {
                "readerStrategy": "proxy",
                "location": scan_request.location,
                "path": scan_request.location,
                "metainfo": scan_request.metainfo,
            }
            if scan_request.size_in_bytes is not None:
                item_payload["sizeInBytes"] = scan_request.size_in_bytes
            if scan_request.requested_action is not None:
                item_payload["requestedAction"] = encoded.get("requested_action")
            items.append({"object_identity": object_identity, "payload": item_payload})

        return {
            "job_type": "scan.batch",
            "integration_id": integration_id,
            "payload": {
                "source": source,
                "connectorInstanceId": self.connector_instance_id,
                "connectorName": self.connector_id,
                "repositoryAsset": self.connector_config.asset,
                "itemCount": len(items),
                "deferPublish": True,
            },
            "items": items,
        }

    async def _scan_file_request_ng(self, scan_request: ScanRequestModel) -> StatusResponse:
        payload = self._ng_scan_batch_payload([scan_request])
        url = service_url(self.dsx_connect_url, NG_API_PREFIX_V1, "execution", "jobs", "batch")
        async with self._control_plane_client(timeout=20.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json() if resp.content else {}
        self.scan_request_count += 1
        return StatusResponse(
            status=StatusResponseEnum.SUCCESS,
            message="Queued in dsx-connect-v2",
            description=str(body.get("job_id") or url),
        )

    async def _scan_file_request_batch_ng(self, scan_requests: list[ScanRequestModel]) -> StatusResponse:
        payload = self._ng_scan_batch_payload(scan_requests)
        url = service_url(self.dsx_connect_url, NG_API_PREFIX_V1, "execution", "jobs", "batch")
        async with self._control_plane_client(timeout=20.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json() if resp.content else {}
        self.scan_request_count += len(scan_requests)
        return StatusResponse(
            status=StatusResponseEnum.SUCCESS,
            message="Queued batch in dsx-connect-v2",
            description=str(body.get("job_id") or url),
        )

    async def get_status(self):
        dsxa_status = await self.test_dsx_connect()
        repo_ok = await self._safe_repo_check_ok()
        return {
            "connector_status": self.connector_running_model.status.value,
            "dsx-connect connectivity": "success" if dsxa_status else "failed",
            "repo connectivity": "success" if repo_ok else "failed",
            "scan_requests_since_active_count": self.scan_request_count,
        }

    async def register_connector(self, conn_model: ConnectorInstanceModel) -> StatusResponse:
        if not self.register_with_core:
            return StatusResponse(
                status=StatusResponseEnum.SUCCESS,
                message="Registration disabled",
                description="register_with_core=false",
            )
        try:
            payload = jsonable_encoder(conn_model)
            if self._sdk is not None:
                data = await self._sdk.connectors.register(
                    payload,
                    enrollment_token=self._enrollment_token,
                )
            else:
                async with httpx.AsyncClient(verify=self._httpx_verify) as client:
                    url = service_url(self.dsx_connect_url, API_PREFIX_V1, DSXConnectAPI.CONNECTORS_PREFIX, ConnectorPath.REGISTER_CONNECTORS)
                    headers = {"X-Enrollment-Token": self._enrollment_token} if self._enrollment_token else None
                    resp = await client.post(url, json=payload, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()

            self._apply_access_token(data if isinstance(data, dict) else None)
            try:
                if isinstance(data, dict):
                    kid = data.get("hmac_key_id")
                    sec = data.get("hmac_secret")
                    if kid and sec:
                        from connectors.framework.auth_hmac import set_runtime_hmac_credentials
                        set_runtime_hmac_credentials(kid, sec)
                        try:
                            setattr(self.connector_running_model, "hmac_key_id", kid)
                            setattr(self.connector_running_model, "hmac_secret", sec)
                        except Exception:
                            pass
            except Exception:
                pass
            return StatusResponse(**data)
        except Exception as e:
            status_code = getattr(e, "status_code", None)
            payload = getattr(e, "payload", None)
            if status_code == 401:
                msg = (
                    "Connector registration rejected (401 Unauthorized). "
                    "dsx-connect authentication is enabled; set DSXCONNECT_ENROLLMENT_TOKEN to the server's enrollment "
                    "token and restart this connector."
                )
                dsx_logging.error(msg)
            elif status_code:
                msg = f"HTTP {status_code} during connector registration: {payload if payload is not None else e}"
                dsx_logging.error(msg)
            elif isinstance(e, httpx.RequestError):
                hint = "Verify dsx-connect URL, scheme and port, and that the service is reachable."
                dsx_logging.warning(f"Connector registration request error: {e}. {hint}")
                msg = str(e)
            else:
                dsx_logging.error("Unexpected error during connector registration", exc_info=True)
                msg = str(e)
            return StatusResponse(status=StatusResponseEnum.ERROR, message="Registration failed", description=msg)

    async def _registration_retry_loop(self):
        """
        Retry registering with dsx-connect and verifying repo readiness until both are OK.
        Exponential backoff with jitter; keeps status at STARTING until success.
        """
        base_delay = 2.0
        max_delay = 60.0
        attempt = 0
        while True:
            attempt += 1
            try:
                reg = await self.register_enabled_control_planes()
                repo_ok = await self._safe_repo_check_ok()
                if reg.status == StatusResponseEnum.SUCCESS and repo_ok:
                    # ensure heartbeat is running if the first attempt failed earlier
                    self.connector_running_model.status = ConnectorStatusEnum.READY
                    if self.register_with_control_plane:
                        await self.heartbeat_ng_control_plane()
                    self._start_heartbeat()
                    dsx_logging.info(f"Connector READY after {attempt} attempt(s).")
                    return
                self.connector_running_model.status = ConnectorStatusEnum.STARTING
            except Exception as e:
                # register_connector already logs; keep loop robust
                dsx_logging.debug(f"Registration retry loop error: {e}")

            # Backoff with jitter
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            jitter = delay * 0.2 * (0.5 - random())
            sleep_for = max(1.0, delay + jitter)
            dsx_logging.info(f"Registration/repo retry in {sleep_for:.1f}s (attempt {attempt})")
            await asyncio.sleep(sleep_for)

    async def unregister_connector(self) -> StatusResponse:
        if not self.register_with_core:
            return StatusResponse(
                status=StatusResponseEnum.SUCCESS,
                message="Unregistration disabled",
                description="register_with_core=false",
            )
        uuid_str = str(self.connector_running_model.uuid)
        try:
            if self._sdk is not None:
                data = await self._sdk.connectors.unregister(uuid_str)
                # Unregister endpoint commonly returns 204 No Content.
                # Some SDK wrappers normalize that as {}, None, or {"raw": ""}.
                if not data or (isinstance(data, dict) and not data.get("status") and str(data.get("raw", "")).strip() == ""):
                    return StatusResponse(
                        status=StatusResponseEnum.SUCCESS,
                        message="Unregistered",
                        description=f"Removed {self.connector_running_model.url} : {self.connector_running_model.uuid}",
                    )
                return StatusResponse(**data)

            url = service_url(self.dsx_connect_url,
                              API_PREFIX_V1,
                              DSXConnectAPI.CONNECTORS_PREFIX,
                              format_route(ConnectorPath.UNREGISTER_CONNECTORS, connector_uuid=uuid_str))
            async with httpx.AsyncClient(verify=self._httpx_verify) as client:
                hdrs = self._dsx_hmac_headers("DELETE", url, None)
                resp = await client.delete(url, headers=hdrs or None)
            if resp.status_code == 204:
                return StatusResponse(status=StatusResponseEnum.SUCCESS, message="Unregistered",
                                      description=f"Removed {self.connector_running_model.url} : {self.connector_running_model.uuid}")
            resp.raise_for_status()
            payload = resp.json()
            if not payload or (isinstance(payload, dict) and not payload.get("status") and str(payload.get("raw", "")).strip() == ""):
                return StatusResponse(
                    status=StatusResponseEnum.SUCCESS,
                    message="Unregistered",
                    description=f"Removed {self.connector_running_model.url} : {self.connector_running_model.uuid}",
                )
            return StatusResponse(**payload)
        except Exception as e:
            status_code = getattr(e, "status_code", None)
            if status_code:
                msg = f"HTTP {status_code} during connector unregistration"
                dsx_logging.error(msg)
            elif isinstance(e, httpx.RequestError):
                hint = "Likely unreachable or timed out. Verify DSXCONNECTOR_DSX_CONNECT_URL, scheme/port, DNS, and service availability."
                dsx_logging.error(f"Unregister connector failed: {e}. {hint}")
                msg = str(e)
            else:
                dsx_logging.error(f"Unregister connector failed: {e}")
                msg = str(e)
            return StatusResponse(status=StatusResponseEnum.ERROR, message="Unregistration failed", description=msg)

    async def test_dsx_connect(self) -> Optional[dict]:
        try:
            if self._sdk is not None:
                return await self._sdk.core.connection_test()
            async with httpx.AsyncClient(verify=self._httpx_verify) as client:
                url = service_url(self.dsx_connect_url, API_PREFIX_V1, DSXConnectAPI.CONNECTION_TEST)
                # no HMAC needed; public health
                resp = await client.get(url)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            dsx_logging.warning(f"dsx-connect test failed: {e}")
            return None

class DSXAConnectorRouter(APIRouter):
    def __init__(self, connector: DSXConnector):
        super().__init__(prefix=f"/{connector.connector_running_model.name}")
        self._connector = connector

        self.get("/", description="Connector status and availability")(self.home)
        self.get(route_path(ConnectorAPI.VERSION.value),
                 description="Connector version")(self.version)
        self.get(route_path(ConnectorAPI.HEALTHZ.value))(self.healthz)
        self.get(route_path(ConnectorAPI.READYZ.value))(self.readyz)

        self.put(route_path(ConnectorAPI.ITEM_ACTION.value),
                 description="Perform an action on an item",
                 response_model=ItemActionStatusResponse,
                 dependencies=[Depends(require_dsx_hmac)],
                 )(self.put_item_action)

        self.post(route_path(ConnectorAPI.FULL_SCAN.value),
                  description="Initiate a full scan",
                  response_model=StatusResponse,
                  dependencies=[Depends(require_dsx_hmac)],
                  )(self.post_full_scan)

        self.post(route_path(ConnectorAPI.READ_FILE.value),
                  description="Request a file from the connector",
                  response_model=None,
                  responses={
                      200: {"content": {"application/octet-stream": {}}},
                      404: {"content": {"application/json": {}}},
                      501: {"content": {"application/json": {}}},
                  },
                  dependencies=[Depends(require_dsx_hmac)],
                  )(self.post_read_file)

        self.get(route_path(ConnectorAPI.REPO_CHECK.value),
                 description="Check repository connectivity",
                 dependencies=[Depends(require_dsx_hmac)],
                 )(self.get_repo_check)

        self.get(route_path(ConnectorAPI.ASSETS.value),
                 description="Discover visible platform assets",
                 response_model=AssetDiscoveryResponse,
                 dependencies=[Depends(require_dsx_hmac)],
                 )(self.get_assets)

        self.get(route_path(ConnectorAPI.OBJECTS.value),
                 description="List repository objects within a protected scope",
                 response_model=ObjectListingResponse,
                 dependencies=[Depends(require_dsx_hmac)],
                 )(self.get_objects)

        self.post(route_path(ConnectorAPI.OBJECTS.value) + "/query",
                  response_model=ObjectListingResponse,
                  dependencies=[Depends(require_dsx_hmac)],
                  )(self.query_objects)

        # Optional estimation endpoint: returns count preflight if supported by connector.
        self.get(route_path(ConnectorAPI.ESTIMATE.value),
                 description="Estimate item count (exact or unknown)",
                 dependencies=[Depends(require_dsx_hmac)],
                 )(self.get_estimate)

        self.post(route_path(ConnectorAPI.WEBHOOK_EVENT.value),
                 description="Handle inbound webhook")(self.post_handle_webhook_event)

        self.get(route_path(ConnectorAPI.CONFIG.value),
                 description="Connector configuration",
                 dependencies=[Depends(require_dsx_hmac)],
                 )(self.get_config)
        self.put(route_path(ConnectorAPI.CONFIG.value),
                 description="Update connector configuration",
                 dependencies=[Depends(require_dsx_hmac)],
                 )(self.put_config)
        # Register FastAPI events
        # self.on_event("startup")(self.on_startup_event)
        # self.on_event("shutdown")(self.on_shutdown_event)

    async def home(self):
        return await self._connector.get_status()

    async def version(self):
        return JSONResponse(self._connector.version_payload(), status_code=200)

    async def healthz(self):
        return JSONResponse({"ok": True}, status_code=200)

    async def readyz(self):
        model = self._connector.connector_running_model
        is_ready = (model.status == ConnectorStatusEnum.READY)
        # Optionally redact fields that are noisy/sensitive on a public probe
        payload = jsonable_encoder(model.model_dump(
            # exclude={"asset", "filter"}  # uncomment if you don't want to expose these
        ))
        return JSONResponse(
            payload,
            status_code=200 if is_ready else 503,
        )

    async def put_item_action(self, scan_request_info: ScanRequestModel) -> ItemActionStatusResponse:
        if self._connector.item_action_handler:
            return await self._connector.item_action_handler(scan_request_info)
        return ItemActionStatusResponse(status=StatusResponseEnum.ERROR,
                                        item_action=ItemActionEnum.NOT_IMPLEMENTED,
                                        message="No handler registered for quarantine_action",
                                        description="Add a decorator (ex: @connector.item_action) to handle item_action requests")

    async def _run_full_scan(
        self,
        limit: int | None,
        job_id: str,
        batch: bool = False,
        batch_size: int | None = None,
    ):
        """Run connector full_scan handler within a scan-job context."""
        token = _SCAN_JOB_ID.set(job_id)
        ctoken = _SCAN_ENQ_COUNTER.set(0)
        try:
            handler = self._connector.full_scan_handler
            if not handler:
                return
            # Pass only supported parameters to preserve backwards compatibility.
            try:
                params = inspect.signature(handler).parameters
                kwargs: dict[str, Any] = {}
                if "limit" in params:
                    kwargs["limit"] = limit
                if "batch" in params:
                    kwargs["batch"] = batch
                if "batch_size" in params:
                    kwargs["batch_size"] = batch_size
                await handler(**kwargs)  # type: ignore[misc]
            except ValueError:
                # Fallback: call without inspection
                await handler()  # type: ignore[misc]
        except Exception as e:
            dsx_logging.error(f"full_scan background task error: {e}", exc_info=True)
        finally:
            try:
                _SCAN_JOB_ID.reset(token)
            except Exception:
                pass
            # Best-effort: report enqueue_done with enqueued_total to dsx-connect
            try:
                enq_total = int(_SCAN_ENQ_COUNTER.get())
            except Exception:
                enq_total = -1
            try:
                payload: dict[str, Any] = {}
                if enq_total >= 0:
                    payload = {"enqueued_total": enq_total}

                if self._connector._sdk is not None:
                    await self._connector._sdk.scan.enqueue_done(job_id, payload)
                    dsx_logging.info(f"enqueue_done posted job={job_id} enqueued_total={enq_total} status=200")
                else:
                    async with httpx.AsyncClient(verify=self._connector._httpx_verify) as client:
                        url = service_url(self._connector.dsx_connect_url, API_PREFIX_V1,
                                          DSXConnectAPI.SCAN_PREFIX, ScanPath.JOBS, job_id, 'enqueue_done')
                        try:
                            import json as _json
                            content = _json.dumps(payload, separators=(",", ":")).encode() if payload else None
                        except Exception:
                            content = None
                        hdrs = self._connector._dsx_hmac_headers("POST", url, content)
                        resp = await client.post(url, json=payload, headers=hdrs or None)
                        dsx_logging.info(f"enqueue_done posted job={job_id} enqueued_total={enq_total} status={resp.status_code}")
            except Exception:
                pass
            try:
                _SCAN_ENQ_COUNTER.reset(ctoken)
            except Exception:
                pass

    async def post_full_scan(
        self,
        request: Request,
        background_tasks: BackgroundTasks,
        limit: int | None = Query(
            default=None,
            ge=1,
            description="Maximum number of items to enqueue in this run. Leave null to process all discovered items.",
        ),
        batch: bool = Query(default=False, description="Request batched enqueue mode when supported by connector/core."),
        batch_size: int | None = Query(default=None, ge=1, description="Requested batch size; clamped by core max."),
        job_id: str | None = Query(default=None, description="Optional existing job ID; if omitted, connector generates one."),
    ) -> StatusResponse:

        if self._connector.full_scan_handler:
            # Allow caller to provide job_id, else generate a new one
            job_id = job_id or str(uuid.uuid4())
            # Schedule within the running event loop to avoid threadpool/no-loop issues
            asyncio.create_task(self._run_full_scan(limit, job_id, batch=batch, batch_size=batch_size))
            return StatusResponse(
                status=StatusResponseEnum.SUCCESS,
                message="Full scan initiated",
                description=(
                    "The scan is running in the background. "
                    f"job_id={job_id}{f' limit={limit}' if limit else ''}"
                    f"{f' batch={batch}' if batch else ''}"
                    f"{f' batch_size={batch_size}' if batch_size else ''}"
                )
            )
        return StatusResponse(status=StatusResponseEnum.ERROR,
                              message="No handler registered for full_scan",
                              description="Add a decorator (ex: @connector.full_scan) to handle full scan requests")



    async def post_read_file(self, scan_request_info: ScanRequestModel) -> Response:
        dsx_logging.debug(f"Receive read_file request for {scan_request_info}")

        if self._connector.read_file_handler:
            res = await self._connector.read_file_handler(scan_request_info)

            # If downstream gave us a Response (e.g., StreamingResponse), pass it through
            if isinstance(res, Response):
                return res

            # If downstream returned a Pydantic model or dict, JSON-encode it
            try:
                # StatusResponse is a Pydantic model; model_dump() in Pydantic v2
                payload = res.model_dump()  # type: ignore[attr-defined]
            except Exception:
                payload = jsonable_encoder(res)

            return JSONResponse(content=payload)

        # No handler registered: return JSON error
        return JSONResponse(
            content=StatusResponse(
                status=StatusResponseEnum.ERROR,
                message="No event handler registered for read_file",
                description="Add a decorator (e.g., @connector.read_file) to handle read_file requests",
            ).model_dump(),
            status_code=501,
        )

    async def get_repo_check(self, request: Request) -> StatusResponse:
        # Optional preview query (?preview=N) for a non-destructive sample listing
        try:
            limit_q = request.query_params.get("preview")
            preview_limit = max(0, int(limit_q)) if limit_q is not None else 0
        except Exception:
            preview_limit = 0

        # Base connectivity result
        dsx_logging.debug(f"repo_check called (preview={preview_limit})")
        if self._connector.repo_check_connection_handler:
            res = self._connector.repo_check_connection_handler()
            if inspect.isawaitable(res):
                res = await res  # type: ignore
            if isinstance(res, StatusResponse):
                status = res
            elif isinstance(res, Response):
                body = getattr(res, "body", b"")
                payload = None
                if isinstance(body, (bytes, bytearray)) and body:
                    try:
                        payload = __import__("json").loads(body)
                    except Exception:
                        payload = None
                if isinstance(payload, dict) and "status" in payload:
                    status = StatusResponse(**payload)
                else:
                    ok = self._connector._repo_check_result_ok(res)
                    status = StatusResponse(
                        status=StatusResponseEnum.SUCCESS if ok else StatusResponseEnum.ERROR,
                        message="Repository connectivity success" if ok else "Repository connectivity failed"
                    )
            else:
                ok = self._connector._repo_check_result_ok(res)
                status = StatusResponse(
                    status=StatusResponseEnum.SUCCESS if ok else StatusResponseEnum.ERROR,
                    message="Repository connectivity success" if ok else "Repository connectivity failed"
                )
        else:
            status = StatusResponse(status=StatusResponseEnum.ERROR,
                                    message="No event handler registered for repo_check",
                                    description="Add a decorator (ex: @connector.repo_check) to handle repo check requests")

        # Attach preview (no scanning side-effects)
        provider = self._connector.preview_provider
        if preview_limit and provider is not None:
            try:
                items = await provider(preview_limit)
                status.preview = items[:preview_limit]
                status.description = (status.description + ' | ' if status.description else '') + f"preview={len(status.preview)}"
            except Exception as e:
                dsx_logging.warning(f"preview provider failed: {e}")
        return status

    async def get_assets(
        self,
        asset_type: str = Query(default="asset", alias="type"),
        source: str = Query(default="configured_asset"),
        limit: int = Query(default=100, ge=1, le=1000),
        cursor: str | None = Query(default=None),
        asset_filter_mode: str | None = Query(default=None),
        asset_filter_value: str | None = Query(default=None),
    ) -> AssetDiscoveryResponse:
        dsx_logging.debug(f"asset_discovery called (type={asset_type}, source={source}, limit={limit})")
        if self._connector.asset_discovery_handler is None:
            return AssetDiscoveryResponse(
                asset_type=asset_type,
                source=source,
                status="unsupported",
                assets=[],
                unsupported=True,
                message="asset_discovery_not_supported",
            )
        handler = self._connector.asset_discovery_handler
        parameters = inspect.signature(handler).parameters
        kwargs = {}
        if "asset_filter_mode" in parameters:
            kwargs["asset_filter_mode"] = asset_filter_mode
        if "asset_filter_value" in parameters:
            kwargs["asset_filter_value"] = asset_filter_value
        if "source" in parameters:
            res = handler(asset_type, source, limit, cursor, **kwargs)
        else:
            res = handler(asset_type, limit, cursor, **kwargs)
        if inspect.isawaitable(res):
            res = await res  # type: ignore[assignment]
        if isinstance(res, AssetDiscoveryResponse):
            return res
        return AssetDiscoveryResponse.model_validate(res)

    async def query_objects(self, request: ObjectListingRequest) -> ObjectListingResponse:
        handler = self._connector.object_listing_handler
        if handler is None or "protection_policy" not in inspect.signature(handler).parameters:
            raise HTTPException(status_code=409, detail="enumeration_filter_not_supported")
        from shared.protection.filters import ProtectionFilter
        try:
            ProtectionFilter(request.protection_policy)
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(status_code=422, detail="invalid_protection_filter") from exc
        result = handler(request.scope, request.limit, request.cursor,
                         protection_policy=request.protection_policy)
        if inspect.isawaitable(result):
            result = await result
        return ObjectListingResponse.model_validate(result)

    async def get_objects(
        self,
        scope: str = Query(default=""),
        limit: int = Query(default=1000, ge=1, le=5000),
        cursor: str | None = Query(default=None),
    ) -> ObjectListingResponse:
        dsx_logging.debug(f"object_listing called (scope={scope}, limit={limit})")
        if self._connector.object_listing_handler is None:
            return ObjectListingResponse(
                scope=scope,
                status="unsupported",
                objects=[],
                unsupported=True,
                message="object_listing_not_supported",
            )
        handler = self._connector.object_listing_handler
        parameters = inspect.signature(handler).parameters
        if "cursor" in parameters:
            res = handler(scope, limit, cursor)
        else:
            res = handler(scope, limit)
        if inspect.isawaitable(res):
            res = await res  # type: ignore[assignment]
        if isinstance(res, ObjectListingResponse):
            return res
        return ObjectListingResponse.model_validate(res)

    async def get_estimate(self, request: Request) -> dict:
        """
        Default count estimate: unknown. Connectors can override by providing a provider
        on the connector instance (estimate_provider) that returns
        {"count": int | None, "confidence": "exact" | "unknown"}.
        """
        try:
            provider = getattr(self._connector, "estimate_provider", None)
            if provider is not None:
                out = await provider()
                if isinstance(out, dict) and "confidence" in out and "count" in out:
                    return out
        except Exception:
            pass
        return {"count": None, "confidence": "unknown"}

    async def post_handle_webhook_event(self, request: Request):
        if self._connector.webhook_handler:
            # Handle Graph-like validation handshake (validationToken query parameter)
            validation_token = request.query_params.get("validationToken")
            if validation_token:
                # Microsoft Graph requires the raw token echoed as the response body with 200 OK
                dsx_logging.debug("Validation token received; echoing for webhook handshake.")
                return Response(content=str(validation_token), media_type="text/plain", status_code=200)
            # Parse the JSON payload from the request body
            event = await request.json()
            dsx_logging.info(f"Received webhook for artifact path: {event}")
            return await self._connector.webhook_handler(event)
        # dpx_logging.info(f"Received webhook for file: {event.name} at {event.repo_key}/{event.path}")
        # Trigger a scan or other processing as required
        # await connector.scan_file_request(ScanEventQueueModel(location=event.path, metainfo=event.name))
        return StatusResponse(status=StatusResponseEnum.ERROR,
                              message="No handler registered for webhook_event",
                              description="Add a decorator (ex: @connector.webhook_event) to handle webhook events")

    async def get_config(self):
        if self._connector.config_handler:
            return await self._connector.config_handler(self._connector.connector_running_model)

        # Generic fallback: expose running model + common config fields when available.
        try:
            out = self._connector.connector_running_model.model_dump()
        except Exception:
            out = {}

        cfg = getattr(self._connector, "connector_config", None)
        if cfg is not None:
            for k in (
                "asset",
                "asset_display_name",
                "filter",
                "item_action",
                "item_action_move_metainfo",
                "sp_tenant_id",
                "sp_client_id",
                "sp_client_secret",
                "sp_webhook_enabled",
                "webhook_base_url",
            ):
                try:
                    v = getattr(cfg, k, None)
                    if v is not None:
                        if isinstance(v, SecretStr):
                            v = "**********" if v.get_secret_value() else ""
                        out[k] = v
                except Exception:
                    pass
            try:
                if out.get("asset") is not None and out.get("resolved_asset_base") is None:
                    out["resolved_asset_base"] = out.get("asset")
            except Exception:
                pass

        return out if out else self._connector.connector_running_model

    async def put_config(self, request: Request):
        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="invalid_json")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="invalid_payload")

        if self._connector.config_update_handler:
            return await self._connector.config_update_handler(payload)

        def _parse_bool(value):
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                txt = value.strip().lower()
                if txt in ("1", "true", "yes", "y", "on"):
                    return True
                if txt in ("0", "false", "no", "n", "off"):
                    return False
            raise ValueError("invalid_bool")

        def _set_if_hasattr(target, key, value):
            if target is None or not hasattr(target, key):
                return False
            try:
                cur = getattr(target, key)
                if isinstance(cur, bool):
                    setattr(target, key, _parse_bool(value))
                elif isinstance(cur, SecretStr):
                    if isinstance(value, str):
                        setattr(target, key, SecretStr(value))
                    else:
                        setattr(target, key, SecretStr(str(value)))
                else:
                    setattr(target, key, value)
                return True
            except Exception:
                return False

        changed = False
        if "asset" in payload and isinstance(payload.get("asset"), str):
            val = payload.get("asset", "").strip()
            if val:
                try:
                    setattr(self._connector.connector_running_model, "asset", val)
                    try:
                        setattr(self._connector.connector_running_model, "asset_display_name", val)
                    except Exception:
                        pass
                    if getattr(self._connector, "connector_config", None) is not None:
                        setattr(self._connector.connector_config, "asset", val)
                        try:
                            if hasattr(self._connector.connector_config, "asset_display_name"):
                                setattr(self._connector.connector_config, "asset_display_name", val)
                        except Exception:
                            pass
                    changed = True
                except Exception:
                    pass
        if "filter" in payload and isinstance(payload.get("filter"), str):
            val = payload.get("filter", "")
            try:
                setattr(self._connector.connector_running_model, "filter", val)
                if getattr(self._connector, "connector_config", None) is not None:
                    setattr(self._connector.connector_config, "filter", val)
                changed = True
            except Exception:
                pass
        changed = (
            apply_requested_action_config_update(
                payload,
                connector_config=getattr(self._connector, "connector_config", None),
                connector_running_model=self._connector.connector_running_model,
            )
            or changed
        )

        # Connector-specific/common extra fields supported by the generic fallback path.
        cfg = getattr(self._connector, "connector_config", None)
        for key in (
            "sp_tenant_id", "sp_client_id", "sp_client_secret", "sp_webhook_enabled", "webhook_base_url",
            "google_application_credentials", "pubsub_project_id", "pubsub_subscription", "pubsub_endpoint",
        ):
            if key not in payload:
                continue
            val = payload.get(key)
            # Do not overwrite existing secret with masked value.
            if key == "sp_client_secret" and isinstance(val, str) and (not val.strip() or val.strip("*") == ""):
                continue
            if key == "google_application_credentials":
                val = str(val or "").strip()
                if val:
                    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = val
                else:
                    os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
            set_any = False
            if _set_if_hasattr(cfg, key, val):
                set_any = True
            if _set_if_hasattr(self._connector.connector_running_model, key, val):
                set_any = True
            changed = changed or set_any

        if not changed:
            raise HTTPException(status_code=400, detail="no_supported_fields")

        # Return normalized config payload so UI can refresh without connector-specific handlers.
        return await self.get_config()
