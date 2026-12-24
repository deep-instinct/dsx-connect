import errno
import asyncio
import json
import os
import pathlib
import shutil
import time

import uvicorn

from starlette.responses import StreamingResponse

from shared.file_ops import get_filepaths_async
from connectors.framework.dsx_connector import DSXConnector, apply_requested_action_config_update, resolve_item_action_request
from shared.models.connector_models import AssetDiscoveryItem, AssetDiscoveryResponse, ScanRequestModel, ItemActionEnum, \
    ConnectorInstanceModel, ConnectorStatusEnum
from shared.dsx_logging import dsx_logging
from shared.models.status_responses import StatusResponse, StatusResponseEnum, ItemActionStatusResponse
# Optional dependency: filesystem monitor (dev/local convenience). Fallback to no-op stubs if unavailable.
try:
    from filesystem_monitor import FilesystemMonitor, FilesystemMonitorCallback
except Exception:
    class FilesystemMonitorCallback:  # type: ignore
        def __init__(self):
            pass
        def file_modified_callback(self, file_path: pathlib.Path):
            pass

    class FilesystemMonitor:  # type: ignore
        def __init__(self, folder: pathlib.Path, filter: str, callback: FilesystemMonitorCallback,
                     force_polling: bool = False, poll_interval_ms: int = 1000):
            self.folder = folder
            self.filter = filter
            self.callback = callback
            self.force_polling = force_polling
            self.poll_interval_ms = poll_interval_ms
        def start(self):
            dsx_logging.info("FilesystemMonitor not installed; monitor disabled.")
from shared.async_ops import run_async
from connectors.filesystem.config import ConfigManager
from connectors.filesystem.version import CONNECTOR_VERSION
from shared.log_sanitizer import config_for_log

# Reload config to pick up environment variables
config = ConfigManager.reload_config()
connector = DSXConnector(config)


def _normalize_path(p: str | pathlib.Path) -> pathlib.Path:
    if isinstance(p, pathlib.Path):
        path = p
    else:
        path = pathlib.Path(os.path.expandvars(p))
    path = path.expanduser()
    try:
        return path.resolve()
    except Exception:
        return path


def _is_under(path: pathlib.Path, parent: pathlib.Path) -> bool:
    """
    True if 'path' is the same as or a descendant of 'parent'.
    Works on older Python without Path.is_relative_to.
    """
    try:
        return path == parent or path.is_relative_to(parent)  # type: ignore[attr-defined]
    except Exception:
        try:
            path.relative_to(parent)
            return True
        except Exception:
            return False


def _quarantine_paths() -> list[pathlib.Path]:
    paths: list[pathlib.Path] = []
    for raw in [config.item_action_move_metainfo, getattr(config, "quarantine_host", None)]:
        if raw:
            paths.append(_normalize_path(raw))
    # de-dup
    uniq: list[pathlib.Path] = []
    seen = set()
    for p in paths:
        key = p.as_posix()
        if key not in seen:
            uniq.append(p)
            seen.add(key)
    return uniq


def _resolve_requested_item_action(scan_request: ScanRequestModel) -> tuple[ItemActionEnum, str | None, dict[str, str]]:
    resolved = resolve_item_action_request(
        scan_request,
        default_action=config.item_action,
        default_target=(config.item_action_move_metainfo or "").strip() or None,
        default_tags={"Verdict": "Malicious"} if config.item_action in (ItemActionEnum.TAG, ItemActionEnum.MOVE_TAG) else {},
    )
    return resolved.action, resolved.target, dict(resolved.tags or {})


def _tag_sidecar_path(path: pathlib.Path) -> pathlib.Path:
    return path.parent / f"{path.name}.dsx.tags.json"


def _write_tag_sidecar(path: pathlib.Path, tags: dict[str, str]) -> pathlib.Path:
    sidecar = _tag_sidecar_path(path)
    sidecar.write_text(json.dumps(tags, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return sidecar


def _quarantine_target_config(scan_request: ScanRequestModel) -> tuple[bool, str]:
    requested = scan_request.requested_action
    details = requested.details if requested and requested.details else {}
    quarantine_target = details.get("quarantine_target") or {}
    preserve_relative = bool(quarantine_target.get("preserve_relative_path", True))
    resolved_filename = (
        ((requested.destination or {}).get("filename")) if requested and requested.destination else None
    ) or details.get("resolved_filename") or pathlib.Path(scan_request.location).name
    return preserve_relative, str(resolved_filename)


def _quarantine_destination_path(
    destination_root: pathlib.Path,
    source_path: pathlib.Path,
    *,
    preserve_relative_path: bool,
    resolved_filename: str,
) -> pathlib.Path:
    dest_dir = destination_root
    if preserve_relative_path:
        try:
            source_root = _normalize_path(config.asset)
            relative_parent = source_path.relative_to(source_root).parent
            dest_dir = destination_root / relative_parent
        except Exception:
            dest_dir = destination_root
    dest_dir.mkdir(parents=True, exist_ok=True)
    return dest_dir / resolved_filename


def _asset_display_name(path: pathlib.Path) -> str:
    name = path.name
    return name or str(path)


def _asset_metadata(path: pathlib.Path, *, root: pathlib.Path) -> dict[str, str | bool]:
    metadata: dict[str, str | bool] = {"kind": "directory"}
    try:
        metadata["relative_path"] = "." if path == root else path.relative_to(root).as_posix()
    except Exception:
        metadata["relative_path"] = path.as_posix()
    if path == root:
        metadata["configured_root"] = True
    return metadata


def _asset_matches(path: pathlib.Path, *, mode: str | None, value: str | None) -> bool:
    if not mode or not value:
        return True
    needle = value.strip().lower()
    if not needle:
        return True
    haystacks = [path.name, path.as_posix()]
    for candidate in haystacks:
        normalized = candidate.lower()
        if mode == "begins_with" and normalized.startswith(needle):
            return True
        if mode == "ends_with" and normalized.endswith(needle):
            return True
        if mode == "contains" and needle in normalized:
            return True
    return False


def _asset_discovery_item(path: pathlib.Path, *, root: pathlib.Path) -> AssetDiscoveryItem:
    selector = path.as_posix()
    return AssetDiscoveryItem(
        id=selector,
        display_name=_asset_display_name(path),
        selector=selector,
        metadata=_asset_metadata(path, root=root),
    )


# given that this could potentially be a lengthy file iteration, make the iteration asynchronous...
# TODO possibly should allow startup of FAstAPI to complete, and schedule full scans in the background
async def start_monitor():
    """
    Create a filesystem monitor and capture the file information to send to the webhook/event.
    """
    if config.monitor:
        class MonitorCallback(FilesystemMonitorCallback):
            def __init__(self):
                super().__init__()

            def file_modified_callback(self, file_path: pathlib.Path):
                dsx_logging.debug(f'Sending scan request for {file_path}')
                size_hint = None
                try:
                    size_hint = file_path.stat().st_size
                except Exception:
                    pass
                run_async(
                    connector.webhook_handler(
                        ScanRequestModel(location=str(file_path), metainfo=file_path.name, size_in_bytes=size_hint)
                    )
                )

        # Determine quarantine path relative to asset if a relative path is supplied
        raw_quarantine = config.item_action_move_metainfo or ""
        quarantine_path = pathlib.Path(os.path.expandvars(raw_quarantine)).expanduser()
        if not quarantine_path.is_absolute():
            base_asset = _normalize_path(config.asset)
            quarantine_path = (base_asset / quarantine_path).resolve()

        monitor_callback = MonitorCallback()

        # Expand '~' and env vars, resolve to absolute path, and validate directory exists before starting watch
        watch_path = pathlib.Path(os.path.expandvars(config.asset)).expanduser()
        try:
            # resolve to absolute path (directory is expected to exist)
            watch_path = watch_path.resolve()
        except Exception:
            # if resolve fails, continue with expanded path and rely on exists()/is_dir()
            pass
        if not watch_path.exists() or not watch_path.is_dir():
            dsx_logging.error(
                f"Filesystem monitor path does not exist or is not a directory: {watch_path}. "
                f"Update DSXCONNECTOR_ASSET or create the folder."
            )
            return

        ignore_paths: list[pathlib.Path] = [quarantine_path]

        connector.filesystem_monitor = FilesystemMonitor(
            folder=watch_path,
            filter=config.filter,
            callback=monitor_callback,
            force_polling=bool(getattr(config, 'monitor_force_polling', False)),
            poll_interval_ms=int(getattr(config, 'monitor_poll_interval_ms', 1000)),
            ignore_paths=ignore_paths,
        )
        connector.filesystem_monitor.start()
        dsx_logging.info(f"Monitor set on {watch_path} for new or modified files with filter: {config.filter}")
    else:
        dsx_logging.info(f"Monitor set to false, {config.asset} will not be monitored for new or modified files")


@connector.startup
async def startup_event(base: ConnectorInstanceModel) -> ConnectorInstanceModel:
    """
    Startup handler for the DSX Connector.

    This function is invoked by dsx-connector during the startup phase of the connector.
    It should be used to initialize any required resources, such as setting up connections,
    starting background tasks, or performing initial configuration checks.

    Returns:
        ConnectorInstanceModel: the base dsx-connector will have populated this model, modify as needed and return
    """

    dsx_logging.info(f"{base.name} version: {CONNECTOR_VERSION}.")
    dsx_logging.info(f"{base.name} configuration: {config_for_log(config)}.")
    dsx_logging.info(f"{base.name} startup completed.")

    if not config.monitor:
        dsx_logging.info(f"Monitor set to false, {config.asset} will not be monitored for new or modified files")
    else:
        await start_monitor()

    base.status = ConnectorStatusEnum.READY
    base.meta_info = f"Filesystem location: {config.asset}"
    return base


@connector.shutdown
async def shutdown_event():
    dsx_logging.info(f"{config.name} shutdown completed.")


@connector.full_scan
async def full_scan_handler(
    limit: int | None = None,
    batch: bool = False,
    batch_size: int | None = None,
) -> StatusResponse:
    started_at = time.perf_counter()
    dsx_logging.debug(
        f"Scanning files at: {config.asset}, filter='{config.filter}', batch={batch}, batch_size={batch_size})"
    )
    dsx_logging.info(
        f"filesystem.full_scan.start asset={config.asset} filter='{config.filter or ''}' "
        f"limit={limit} batch={batch} batch_size={batch_size} connector_url={config.connector_url}"
    )
    quarantine_paths = _quarantine_paths()
    count = 0
    seen = 0
    batch_errors = 0
    batch_items: list[ScanRequestModel] = []
    progress_log_every = 10
    effective_batch_size = 1
    enqueue_concurrency = max(1, int(getattr(config, "full_scan_enqueue_concurrency", 1) or 1))
    use_batch = bool(batch)
    if use_batch:
        caps = await connector.get_core_scan_batch_capabilities()
        if not bool(caps.get("enabled", False)):
            dsx_logging.info("Batch full scan requested but core batch mode is disabled; falling back to single-item enqueue.")
            use_batch = False
        else:
            default_size = max(1, int(caps.get("default_size", 10)))
            max_size = max(1, int(caps.get("max_size", 100)))
            requested = batch_size if isinstance(batch_size, int) and batch_size > 0 else default_size
            effective_batch_size = min(max(1, int(requested)), max_size)
            dsx_logging.info(
                f"Using full-scan batch mode: effective_batch_size={effective_batch_size} "
                f"(requested={batch_size}, default={default_size}, max={max_size})"
            )
    elif enqueue_concurrency > 1:
        dsx_logging.info(
            f"Using concurrent full-scan enqueue: enqueue_concurrency={enqueue_concurrency}"
        )

    async def _flush_batch() -> None:
        nonlocal count, batch_errors, batch_items
        if not batch_items:
            return
        batch_started_at = time.perf_counter()
        resp = await connector.scan_file_request_batch(batch_items, batch_size=effective_batch_size)
        batch_elapsed_ms = (time.perf_counter() - batch_started_at) * 1000.0
        if resp.status == StatusResponseEnum.SUCCESS:
            count += len(batch_items)
            dsx_logging.info(
                f"filesystem.full_scan.batch_enqueued size={len(batch_items)} count={count} "
                f"seen={seen} elapsed_ms={batch_elapsed_ms:.1f}"
            )
        else:
            batch_errors += 1
            dsx_logging.warning(
                f"Batch enqueue failed for {len(batch_items)} item(s): "
                f"{resp.message} ({resp.description}) elapsed_ms={batch_elapsed_ms:.1f}"
            )
        batch_items = []

    async def _enqueue_single(req: ScanRequestModel, file_path: pathlib.Path) -> bool:
        request_started_at = time.perf_counter()
        status_response = await connector.scan_file_request(req)
        request_elapsed_ms = (time.perf_counter() - request_started_at) * 1000.0
        dsx_logging.debug(
            f"Sent scan request for {file_path}, result: {status_response}, elapsed_ms={request_elapsed_ms:.1f}"
        )
        return status_response.status == StatusResponseEnum.SUCCESS

    async def _drain_pending(pending: set[asyncio.Task[bool]], *, wait_for_all: bool = False) -> set[asyncio.Task[bool]]:
        nonlocal count
        if not pending:
            return pending
        done, still_pending = await asyncio.wait(
            pending,
            return_when=asyncio.ALL_COMPLETED if wait_for_all else asyncio.FIRST_COMPLETED,
        )
        for task in done:
            if task.result():
                count += 1
        return still_pending

    pending_single: set[asyncio.Task[bool]] = set()

    async for file_path in get_filepaths_async(
            pathlib.Path(config.asset),
            config.filter):
        p = _normalize_path(file_path)
        if any(_is_under(p, qp) for qp in quarantine_paths):
            dsx_logging.debug(f"Skipping {p} (quarantine path)")
            continue
        size_hint = None
        try:
            size_hint = p.stat().st_size
        except Exception:
            pass
        req = ScanRequestModel(location=str(file_path), metainfo=file_path.name, size_in_bytes=size_hint)
        seen += 1
        if use_batch:
            batch_items.append(req)
            if len(batch_items) >= effective_batch_size:
                await _flush_batch()
        else:
            if enqueue_concurrency <= 1:
                if await _enqueue_single(req, file_path):
                    count += 1
            else:
                pending_single.add(asyncio.create_task(_enqueue_single(req, file_path)))
                if len(pending_single) >= enqueue_concurrency:
                    pending_single = await _drain_pending(pending_single)
        if seen % progress_log_every == 0:
            elapsed = max(0.001, time.perf_counter() - started_at)
            dsx_logging.info(
                f"filesystem.full_scan.progress seen={seen} enqueued={count} batch_errors={batch_errors} "
                f"elapsed_s={elapsed:.2f} enqueue_rate={count / elapsed:.2f}/s"
            )
        if limit and seen >= limit:
            break
    if use_batch and batch_items:
        await _flush_batch()
    if pending_single:
        pending_single = await _drain_pending(pending_single, wait_for_all=True)
    elapsed = max(0.001, time.perf_counter() - started_at)
    dsx_logging.info(
        f"Full scan enqueued {count} item(s) "
        f"(asset={config.asset}, filter='{config.filter or ''}', batch={use_batch}, batch_errors={batch_errors}, "
        f"seen={seen}, elapsed_s={elapsed:.2f}, enqueue_rate={count / elapsed:.2f}/s)"
    )
    return StatusResponse(
        status=StatusResponseEnum.SUCCESS,
        message='Full scan invoked and scan requests sent.',
        description=f"enqueued={count} batch={use_batch} batch_errors={batch_errors}",
    )


@connector.preview
async def preview_provider(limit: int) -> list[str]:
    items: list[str] = []
    quarantine_paths = _quarantine_paths()
    try:
        base = pathlib.Path(config.asset)
        i = 0
        async for file_path in get_filepaths_async(base, config.filter):
            p = _normalize_path(file_path)
            if any(_is_under(p, qp) for qp in quarantine_paths):
                continue
            items.append(str(file_path))
            i += 1
            if i >= max(1, limit):
                break
    except Exception:
        pass
    return items


@connector.object_listing
async def object_listing_handler(scope: str = "", limit: int = 1000, cursor: str | None = None,
                                 *, protection_policy: dict | None = None):
    from shared.models.connector_models import ObjectListingItem, ObjectListingResponse
    from shared.protection.filters import EffectiveSelection
    configured = _normalize_path(config.asset)
    root = _normalize_path(scope or config.asset)
    try:
        root.relative_to(configured)
        if not root.is_dir():
            raise ValueError("not a directory")
        offset = int(cursor or "0")
        if offset < 0:
            raise ValueError("invalid cursor")
    except (ValueError, OSError):
        return ObjectListingResponse(scope=scope, status="unsupported_scope", unsupported=True,
                                     message="scope_outside_configured_root_or_invalid_cursor")
    selection = EffectiveSelection(protection_policy, restriction=config.filter)
    def page():
        objects = []
        examined = 0
        for directory, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not pathlib.Path(directory, d).is_symlink())
            for name in sorted(files):
                path = pathlib.Path(directory, name)
                if path.is_symlink() or not path.is_file():
                    continue
                examined += 1
                if examined <= offset:
                    continue
                if any(_is_under(path, qp) for qp in _quarantine_paths()):
                    continue
                relative = path.relative_to(root).as_posix()
                repository = path.relative_to(configured).as_posix()
                if not selection.allows(relative, repository_path=repository):
                    continue
                objects.append(ObjectListingItem(identity=str(path), location=str(path),
                    display_name=relative, size_in_bytes=path.stat().st_size))
                if len(objects) >= max(1, min(limit, 5000)):
                    return objects, str(examined)
        return objects, None
    try:
        objects, next_cursor = await asyncio.to_thread(page)
        return ObjectListingResponse(scope=str(root), objects=objects, next_cursor=next_cursor,
                                     selection_applied=protection_policy is not None)
    except OSError:
        return ObjectListingResponse(scope=str(root), status="error", message="filesystem_listing_failed")


@connector.asset_discovery(path=lambda asset: "" if asset.metadata.get("relative_path") == "." else asset.metadata["relative_path"])
async def asset_discovery_handler(
    asset_type: str = "folder",
    source: str = "configured_asset",
    limit: int = 100,
    cursor: str | None = None,
    asset_filter_mode: str | None = None,
    asset_filter_value: str | None = None,
) -> AssetDiscoveryResponse:
    requested_type = str(asset_type or "folder").strip().lower()
    if requested_type not in {"folder", "path", "directory", "asset"}:
        return AssetDiscoveryResponse(
            asset_type=requested_type or "folder",
            source=source,
            status="unsupported",
            assets=[],
            unsupported=True,
            message="filesystem_asset_type_unsupported",
        )

    response_type = "folder" if requested_type in {"directory", "asset"} else requested_type
    normalized_source = str(source or "configured_asset").strip().lower()
    root = _normalize_path(config.asset)
    if not root.exists() or not root.is_dir():
        return AssetDiscoveryResponse(
            asset_type=response_type,
            source=normalized_source,
            status="error",
            assets=[],
            message=f"filesystem_asset_root_unavailable:{root}",
        )

    max_items = max(1, int(limit or 100))
    include_root = normalized_source in {"configured_asset", "all", "root_and_inventory"}
    include_children = normalized_source in {"inventory_enumeration", "all", "root_and_inventory"}
    if not include_root and not include_children:
        return AssetDiscoveryResponse(
            asset_type=response_type,
            source=normalized_source,
            status="unsupported",
            assets=[],
            unsupported=True,
            message="filesystem_asset_source_unsupported",
        )

    try:
        offset = max(0, int(cursor or 0))
    except Exception:
        offset = 0
    quarantine_paths = _quarantine_paths()
    discovered: list[pathlib.Path] = []
    if include_root and _asset_matches(root, mode=asset_filter_mode, value=asset_filter_value):
        discovered.append(root)
    if include_children:
        children: list[pathlib.Path] = []
        for child in root.iterdir():
            try:
                path = _normalize_path(child)
                if not path.is_dir():
                    continue
                if any(_is_under(path, qp) for qp in quarantine_paths):
                    continue
                if not _asset_matches(path, mode=asset_filter_mode, value=asset_filter_value):
                    continue
                children.append(path)
            except Exception as exc:
                dsx_logging.debug(f"Skipping filesystem asset candidate {child}: {exc}")
        children.sort(key=lambda item: item.as_posix())
        discovered.extend(children)
    page = discovered[offset:offset + max_items]
    next_cursor = str(offset + max_items) if offset + max_items < len(discovered) else None
    return AssetDiscoveryResponse(
        asset_type=response_type,
        source=normalized_source,
        status="success",
        assets=[_asset_discovery_item(path, root=root) for path in page],
        next_cursor=next_cursor,
    )


@connector.webhook_event
async def webhook_handler(event: dict | ScanRequestModel) -> StatusResponse:
    """
    Handle inbound webhook-style events for the filesystem connector.

    Accepts either a dict payload with at least a 'location' field, or a
    ScanRequestModel (used internally by the monitor callback).
    """
    try:
        if isinstance(event, ScanRequestModel):
            req = event
        else:
            location = event.get("location") or event.get("path") or event.get("file_path")
            if not location:
                return StatusResponse(
                    status=StatusResponseEnum.ERROR,
                    message="Invalid filesystem event format",
                    description="Missing 'location' (or 'path'/'file_path') in event payload",
                )
            metainfo = event.get("metainfo") or pathlib.Path(str(location)).name
            size_hint = None
            try:
                size_hint = pathlib.Path(str(location)).stat().st_size
            except Exception:
                pass
            req = ScanRequestModel(location=str(location), metainfo=str(metainfo), size_in_bytes=size_hint)

        dsx_logging.info(f"Received filesystem event for {req.location}")
        response = await connector.scan_file_request(req)
        return StatusResponse(
            status=response.status,
            message="Filesystem webhook processed",
            description=f"Scan request sent for {req.location}",
        )
    except Exception as e:
        dsx_logging.error(f"Unexpected error in webhook handler: {e}", exc_info=True)
        return StatusResponse(
            status=StatusResponseEnum.ERROR,
            message="Internal error during webhook handling",
            description=str(e),
        )


@connector.item_action
async def item_action_handler(scan_event_queue_info: ScanRequestModel) -> StatusResponse:
    file_path = scan_event_queue_info.location
    path_obj = _normalize_path(file_path)
    requested_action, target_path, requested_tags = _resolve_requested_item_action(scan_event_queue_info)
    preserve_relative_path, resolved_filename = _quarantine_target_config(scan_event_queue_info)

    if not path_obj.is_file():
        return ItemActionStatusResponse(status=StatusResponseEnum.ERROR, item_action=requested_action,
                                        message="Item action failed.",
                                        description=f"File does not exist at {file_path}")

    if requested_action == ItemActionEnum.DELETE:
        dsx_logging.debug(f'Item action {ItemActionEnum.DELETE} on {file_path} invoked.')
        path_obj.unlink()
        return ItemActionStatusResponse(status=StatusResponseEnum.SUCCESS,
                                        item_action=requested_action,
                                        message='File deleted.',
                                        description=f"File deleted from {file_path}")
    elif requested_action in (ItemActionEnum.MOVE, ItemActionEnum.MOVE_TAG):
        dsx_logging.debug(f'Item action {requested_action} on {file_path} invoked.')

        raw_target = target_path or ""
        details = (scan_event_queue_info.requested_action.details
                   if scan_event_queue_info.requested_action else {}) or {}
        resolved_root = details.get("protected_asset_root") if details.get("destination_resolved") else None
        dest_root = pathlib.Path(raw_target) if resolved_root else pathlib.Path(os.path.expandvars(raw_target)).expanduser()
        if not dest_root.is_absolute():
            dest_root = (_normalize_path(config.asset) / dest_root).resolve()
        else:
            dest_root = dest_root.resolve()
        if resolved_root:
            try:
                dest_root.relative_to(pathlib.Path(resolved_root).resolve())
            except ValueError:
                return ItemActionStatusResponse(status=StatusResponseEnum.ERROR,
                    message="Quarantine destination is outside the protected asset root.", item_action=requested_action)
        dest_root.mkdir(parents=True, exist_ok=True)

        try:
            destination = _quarantine_destination_path(
                dest_root,
                path_obj,
                preserve_relative_path=preserve_relative_path,
                resolved_filename=resolved_filename,
            )
        except Exception as exc:
            return ItemActionStatusResponse(
                status=StatusResponseEnum.ERROR,
                message=str(exc),
                item_action=requested_action,
            )

        try:
            path_obj.rename(destination)
        except OSError as exc:
            if exc.errno in {errno.EXDEV, errno.EACCES, errno.EPERM, errno.EEXIST}:
                try:
                    shutil.move(str(path_obj), str(destination))
                except Exception as inner_exc:
                    error_msg = f'Failed to move file {file_path} into {destination}: {inner_exc}'
                    dsx_logging.error(error_msg)
                    return ItemActionStatusResponse(
                        status=StatusResponseEnum.ERROR,
                        message=error_msg,
                        item_action=requested_action,
                    )
            else:
                error_msg = f'Failed to move file {file_path}: {exc}'
                dsx_logging.error(error_msg)
                return ItemActionStatusResponse(
                    status=StatusResponseEnum.ERROR,
                    message=error_msg,
                    item_action=requested_action,
                )

        if requested_action == ItemActionEnum.MOVE_TAG:
            sidecar = _write_tag_sidecar(destination, requested_tags)
            return ItemActionStatusResponse(
                status=StatusResponseEnum.SUCCESS,
                item_action=requested_action,
                message="File moved and tagged",
                description=f"File moved to {destination} and tag sidecar written to {sidecar}",
            )

        return ItemActionStatusResponse(
            status=StatusResponseEnum.SUCCESS,
            item_action=requested_action,
            message="File moved",
            description=f'Item action {requested_action} was invoked. File {file_path} successfully moved to {destination}.'
        )
    elif requested_action == ItemActionEnum.TAG:
        sidecar = _write_tag_sidecar(path_obj, requested_tags)
        return ItemActionStatusResponse(
            status=StatusResponseEnum.SUCCESS,
            item_action=requested_action,
            message="File tagged",
            description=f"Tag sidecar written to {sidecar}",
        )

    return ItemActionStatusResponse(status=StatusResponseEnum.NOTHING, item_action=requested_action,
                                    message="Item action did nothing or not implemented")


def stream_file(file_like, chunk_size: int = 1024 * 1024):
    while True:
        chunk = file_like.read(chunk_size)
        if not chunk:
            break
        yield chunk


@connector.read_file
async def read_file_handler(scan_request_info: ScanRequestModel) -> StreamingResponse | StatusResponse:
    file_path = _normalize_path(scan_request_info.location)

    # Check if the file exists
    if not file_path.is_file():
        return StatusResponse(status=StatusResponseEnum.ERROR,
                              message=f"File {file_path} not found")

    # Provide file size hint to downstream (if not already set)
    try:
        if not getattr(scan_request_info, "size_in_bytes", None):
            size = file_path.stat().st_size
            scan_request_info.size_in_bytes = size
    except Exception:
        pass

    # Read the file content
    try:
        file_like = file_path.open("rb")  # Open file in binary mode
        return StreamingResponse(stream_file(file_like), media_type="application/octet-stream")  # Stream file
    except Exception as e:
        return StatusResponse(status=StatusResponseEnum.ERROR,
                              message=f"Failed to read file: {str(e)}")


@connector.repo_check
async def repo_check_handler() -> StatusResponse:
    """
    Repository connectivity check handler.

    This handler verifies that the configured repository location exists and this DSX Connector can connect to it.

    Returns:
        bool: True if the repository connectivity OK, False otherwise.
    """
    # Expand '~' and env vars and resolve the path for a reliable existence check
    try:
        test_path = pathlib.Path(os.path.expandvars(config.asset)).expanduser()
        try:
            test_path = test_path.resolve()
        except Exception:
            pass
    except Exception:
        test_path = pathlib.Path(str(config.asset))

    if test_path.exists():
        return StatusResponse(
            status=StatusResponseEnum.SUCCESS,
            message=f"{test_path} connectivity success.")
    else:
        return StatusResponse(
            status=StatusResponseEnum.ERROR,
            message=f"Repo check failed for {test_path}",
            description="")


@connector.config_update
async def config_update_handler(payload: dict):
    """Update runtime-editable connector config fields and persist for local runs when enabled."""
    changed = False

    if isinstance(payload.get("asset"), str):
        asset_raw = payload.get("asset", "").strip()
        if asset_raw:
            asset_path = _normalize_path(asset_raw)
            config.asset = str(asset_path)
            config.asset_display_name = str(asset_path)
            try:
                connector.connector_running_model.asset = str(asset_path)
                connector.connector_running_model.asset_display_name = str(asset_path)
            except Exception:
                pass
            changed = True

    if isinstance(payload.get("filter"), str):
        config.filter = payload.get("filter", "")
        try:
            connector.connector_running_model.filter = config.filter
        except Exception:
            pass
        changed = True

    action_changed = apply_requested_action_config_update(
        payload,
        connector_config=config,
        connector_running_model=connector.connector_running_model,
    )
    if action_changed:
        config.quarantine_host = (config.item_action_move_metainfo or "").strip() or None
        changed = True

    if "monitor" in payload:
        config.monitor = bool(payload.get("monitor"))
        try:
            connector.connector_running_model.monitor = config.monitor
        except Exception:
            pass
        changed = True

    if "monitor_force_polling" in payload:
        config.monitor_force_polling = bool(payload.get("monitor_force_polling"))
        try:
            connector.connector_running_model.monitor_force_polling = config.monitor_force_polling
        except Exception:
            pass
        changed = True

    if "monitor_poll_interval_ms" in payload:
        poll_raw = str(payload.get("monitor_poll_interval_ms", "")).strip()
        try:
            poll_interval_ms = int(poll_raw)
            if poll_interval_ms < 1:
                raise ValueError
            config.monitor_poll_interval_ms = poll_interval_ms
            try:
                connector.connector_running_model.monitor_poll_interval_ms = poll_interval_ms
            except Exception:
                pass
            changed = True
        except Exception:
            return {
                "error": "invalid_monitor_poll_interval_ms",
                "supported": [
                    "asset",
                    "filter",
                    "item_action",
                    "item_action_move_metainfo",
                    "monitor",
                    "monitor_force_polling",
                    "monitor_poll_interval_ms",
                ],
            }

    if not changed:
        return {
            "error": "no_supported_fields",
            "supported": [
                "asset",
                "filter",
                "item_action",
                "item_action_move_metainfo",
                "monitor",
                "monitor_force_polling",
                "monitor_poll_interval_ms",
            ],
        }

    # Keep singleton in sync for components that call ConfigManager.get_config()
    try:
        ConfigManager._config = config
    except Exception:
        pass

    # Persist only for local runtime envs (e.g., ~/.dsx-connect-local/*/.env.local)
    persisted = False
    persist_detail = "skipped"
    try:
        action_val = config.item_action.value if isinstance(config.item_action, ItemActionEnum) else str(config.item_action)
        persisted, persist_detail = ConfigManager.persist_runtime_overrides({
            "DSXCONNECTOR_ASSET": str(config.asset_display_name or config.asset),
            "DSXCONNECTOR_ASSET_DISPLAY_NAME": str(config.asset_display_name or config.asset),
            "DSXCONNECTOR_FILTER": str(config.filter or ""),
            "DSXCONNECTOR_ITEM_ACTION": str(action_val or "nothing"),
            "DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO": str(config.item_action_move_metainfo or ""),
            "DSXCONNECTOR_MONITOR": "true" if bool(getattr(config, "monitor", False)) else "false",
            "DSXCONNECTOR_MONITOR_FORCE_POLLING": "true" if bool(getattr(config, "monitor_force_polling", False)) else "false",
            "DSXCONNECTOR_MONITOR_POLL_INTERVAL_MS": str(int(getattr(config, "monitor_poll_interval_ms", 1000) or 1000)),
        })
    except Exception as e:
        persisted = False
        persist_detail = f"persist_error:{type(e).__name__}"

    persistence_message = (
        f"persisted to {persist_detail}" if persisted else f"runtime-only ({persist_detail})"
    )

    return {
        **connector.connector_running_model.model_dump(),
        "resolved_asset_base": str(config.asset),
        "asset_display_name": config.asset_display_name or str(config.asset),
        "filter": config.filter,
        "monitor": bool(getattr(config, "monitor", False)),
        "monitor_force_polling": bool(getattr(config, "monitor_force_polling", False)),
        "monitor_poll_interval_ms": int(getattr(config, "monitor_poll_interval_ms", 1000)),
        "persistence": {
            "applied": persisted,
            "detail": persist_detail,
        },
        "note": f"monitor may need restart if asset path changed; {persistence_message}",
    }

@connector.config
async def config_handler(connector_running_config: ConnectorInstanceModel):
    try:
        payload = connector_running_config.model_dump()
    except Exception:
        from fastapi.encoders import jsonable_encoder
        payload = jsonable_encoder(connector_running_config)

    payload.update({
        "asset": config.asset_display_name or str(config.asset),
        "resolved_asset_base": str(config.asset),
        "asset_display_name": config.asset_display_name or str(config.asset),
        "filter": str(config.filter or ""),
        "monitor": bool(getattr(config, "monitor", False)),
        "monitor_force_polling": bool(getattr(config, "monitor_force_polling", False)),
        "monitor_poll_interval_ms": int(getattr(config, "monitor_poll_interval_ms", 1000)),
    })
    return payload


# Main entry point to start the FastAPI app
if __name__ == "__main__":
    # Uvicorn will serve the FastAPI app and keep it running
    uvicorn.run("connectors.framework.dsx_connector:connector_api", host="0.0.0.0", port=8590, reload=False, workers=1)
