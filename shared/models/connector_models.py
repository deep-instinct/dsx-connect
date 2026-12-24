from enum import Enum
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, HttpUrl, Field


class ItemActionEnum(str, Enum):
    NOT_IMPLEMENTED = 'not implemented'
    NOTHING = 'nothing'
    DELETE = 'delete'
    MOVE = 'move'
    TAG = 'tag'
    MOVE_TAG = 'movetag'


class ItemActionModel(BaseModel):
    action_type: ItemActionEnum = ItemActionEnum.NOTHING
    action_meta: str = None


class RequestedActionModel(BaseModel):
    type: str | None = None
    destination: dict[str, Any] | None = None
    tags: dict[str, str] | None = None
    details: dict[str, Any] | None = None


class ConnectorStatusEnum(str, Enum):
    READY: str = 'ready'
    STARTING: str = 'starting'
    STOPPED: str = 'stopped'
    FAILED_INIT: str = 'failed'


class ConnectorInstanceModel(BaseModel):
    name: str = 'connector'
    display_name: str | None = None
    display_icon: str | None = None
    uuid: UUID | None = None
    meta_info: str | None = None
    url: str = ''
    status: ConnectorStatusEnum = ConnectorStatusEnum.STARTING
    item_action: ItemActionEnum = ItemActionEnum.NOTHING
    item_action_move_metainfo: str = ''
    asset: str = ''
    # Optional human-friendly label for asset path
    asset_display_name: str | None = None
    filter: str = ''
    last_repo_check_ts: Optional[float] = None
    last_repo_check_reason: Optional[str] = None   # e.g., "auth_failure", "bucket_not_found"
    last_repo_check_message: Optional[str] = None  # human-readable


class AssetDiscoveryItem(BaseModel):
    id: str
    display_name: str | None = None
    selector: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class AssetDiscoveryResponse(BaseModel):
    asset_type: str
    source: str = "configured_asset"
    status: str = "success"
    assets: list[AssetDiscoveryItem] = Field(default_factory=list)
    next_cursor: str | None = None
    unsupported: bool = False
    message: str | None = None
    required_permission: str | None = None


class ObjectListingItem(BaseModel):
    identity: str
    location: str | None = None
    display_name: str | None = None
    size_in_bytes: int | None = Field(default=None, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ObjectListingRequest(BaseModel):
    scope: str = ""
    limit: int = Field(default=1000, ge=1, le=5000)
    cursor: str | None = None
    protection_policy: dict[str, Any] = Field(default_factory=dict)


class ObjectListingResponse(BaseModel):
    selection_applied: bool = False
    scope: str
    status: str = "success"
    objects: list[ObjectListingItem] = Field(default_factory=list)
    next_cursor: str | None = None
    unsupported: bool = False
    message: str | None = None


class ScanRequestModel(BaseModel):
    connector: ConnectorInstanceModel = None
    location: str
    metainfo: str
    connector_url: str = None
    requested_action: RequestedActionModel | None = None
    # Optional known file size in bytes (provided by connectors to enable preflight checks)
    size_in_bytes: int | None = Field(default=None, ge=0)
    # Logical job identifier to associate related scan requests.
    # For connector full scans, all enqueued items share a job id.
    # For single events (e.g., webhook), a unique job id represents a job of one.
    scan_job_id: str | None = None
    # Logical per-item identifier used by the core workflow.
    # When present, connectors can use this to create stable quarantine object names.
    job_item_id: str | None = None
    # Optional origin hint for control-plane jobs created through connector-side enqueueing.
    scan_source: str | None = None
