from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from dsx_connect_v2.readers.contracts import ReaderStrategy
from dsx_connect_v2.recovery import RecoveryMode


class FeatureFlags(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_FEATURES__",
        extra="ignore",
    )

    enable_control_plane: bool = True
    enable_scope_engine: bool = False
    enable_job_orchestration: bool = False
    enable_worker_readers: bool = False


class PostgresSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_POSTGRES__",
        extra="ignore",
    )

    url: str = Field(default="postgresql://dsx:dsx@127.0.0.1:5432/dsx_connect_v2")
    auto_apply_schema: bool = False


ControlPlaneBackend = Literal["auto", "memory", "postgres"]
JobBusBackend = Literal["auto", "memory", "rabbitmq"]
ScannerMode = Literal["stub", "dsxa", "auto"]
ScannerTransport = Literal["binary_stream", "by_path"]
ResultSinkBackend = Literal["stdout", "json_lines"]


class RabbitMQSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_RABBITMQ__",
        extra="ignore",
    )

    url: str = Field(default="amqp://guest:guest@127.0.0.1:5672/")
    job_exchange: str = "dsx.ng.jobs"
    retry_exchange: str = "dsx.ng.jobs.retry"
    dead_letter_exchange: str = "dsx.ng.jobs.dlx"
    retry_max_attempts: int = 5
    retry_delay_ms: int = 5000
    publisher_confirms: bool = True


class RelaySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_RELAY__",
        extra="ignore",
    )

    batch_size: int = 100
    poll_interval_seconds: float = 5.0
    max_active_scan_items: int | None = None


class ScannerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_SCANNER__",
        extra="ignore",
    )

    mode: ScannerMode = "stub"
    base_url: str = ""
    dsxa_auth_token: str | None = None
    protected_entity: int | None = None
    max_file_size_bytes: int = 2 * 1024 * 1024 * 1024
    verify_tls: bool = True
    timeout_seconds: float = 30.0
    transport: ScannerTransport = "binary_stream"
    by_path_poll_interval_seconds: float = 0.05
    by_path_poll_timeout_seconds: float = 900.0
    http_max_connections: int = Field(default=100, ge=1)
    http_max_keepalive_connections: int = Field(default=20, ge=0)


class ReaderSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_READERS__",
        extra="ignore",
    )

    default_strategy: ReaderStrategy = "proxy"
    chunk_size_bytes: int = Field(default=1024 * 1024, ge=1)


class ResultSinkSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_RESULT_SINK__",
        extra="ignore",
    )

    backend: ResultSinkBackend = "stdout"
    path: str = "/tmp/dsx-connect-v2-results.jsonl"


class RecoverySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_RECOVERY__",
        extra="ignore",
    )

    mode: RecoveryMode = "batch"
    batch_size: int = 100
    checkpoint_every_items: int | None = None
    checkpoint_every_seconds: int | None = None
    large_object_threshold_bytes: int | None = None
    prefer_item_mode_for_archives: bool = True


class RuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_RUNTIME__",
        extra="ignore",
    )

    scan_worker_replicas: int | None = Field(default=None, ge=0)


class GatewaySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2_GATEWAY__",
        extra="ignore",
    )

    upload_cache_dir: str = "/tmp/dsx-connect-v2-gateway/uploads"
    max_upload_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=1)
    auth_enabled: bool = False
    allow_anonymous: bool = True
    static_clients_json: str = Field(
        default="",
        description="JSON object or array of static gateway clients for demo/dev token auth.",
    )
    anonymous_principal_json: str = Field(
        default="",
        description="Optional JSON object overriding the default anonymous gateway principal.",
    )


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_CONNECT_V2__",
        extra="ignore",
    )

    service_name: str = "dsx-connect-v2"
    environment: str = "dev"
    api_prefix: str = "/api/v1"
    control_plane_backend: ControlPlaneBackend = "auto"
    job_bus_backend: JobBusBackend = "memory"
    scan_scheduler_enabled: bool = False
    connector_registration_auth_enabled: bool = False
    connector_enrollment_tokens: str = Field(
        default="",
        description="Comma-separated enrollment tokens accepted for connector registration and heartbeat.",
    )
    features: FeatureFlags = Field(default_factory=FeatureFlags)
    postgres: PostgresSettings = Field(default_factory=PostgresSettings)
    rabbitmq: RabbitMQSettings = Field(default_factory=RabbitMQSettings)
    relay: RelaySettings = Field(default_factory=RelaySettings)
    scanner: ScannerSettings = Field(default_factory=ScannerSettings)
    readers: ReaderSettings = Field(default_factory=ReaderSettings)
    result_sink: ResultSinkSettings = Field(default_factory=ResultSinkSettings)
    recovery: RecoverySettings = Field(default_factory=RecoverySettings)
    runtime: RuntimeSettings = Field(default_factory=RuntimeSettings)
    gateway: GatewaySettings = Field(default_factory=GatewaySettings)


settings = AppSettings()
