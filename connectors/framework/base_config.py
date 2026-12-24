from typing import Optional
from pydantic import HttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings
from shared.models.connector_models import ItemActionEnum
from shared.auth.config import HttpAuthSettings


class BaseConnectorConfig(BaseSettings):
    """
    Configuration for connector.  Note that configuration is a pydantic base setting class, so we get the benefits of
    type checking, as well as code completion in an IDE.  pydantic settings also allows for overriding these default
    settings via environment variables or a .env file.

    If you wish to add a prefix to the environment variable overrides, change the value of env_prefix below.

    Example:
        env_prefix = "DSXCONNECTOR_"
        ...
        export DSXCONNECTOR_LOCATION = 'some path'

    You can also read in an optional .env file, which will be ignored if not available
    """
    control_plane_auth: HttpAuthSettings | None = Field(
        default=None, description="Optional outbound DSX authentication; defaults to legacy enrollment token.",
    )
    protection_restriction: str = Field(default="", description="Additional rsync-style protection restriction, relative to each protected scope; advertised to core.")

    @field_validator("protection_restriction")
    @classmethod
    def validate_protection_restriction(cls, value):
        from shared.connector_filters import ConnectorFilter
        ConnectorFilter(value)
        return value

    discovery_filter: str = Field(default="", description="Ordered rsync-style deployment discovery rules, one +/- rule per line.")

    @field_validator("discovery_filter")
    @classmethod
    def validate_discovery_filter(cls, value):
        from shared.discovery.filters import DiscoveryFilter
        DiscoveryFilter(value)
        return value

    inventory_cursor_secret: SecretStr | None = Field(default=None, repr=False)
    name: str = 'dsx-connector'
    connector_url: HttpUrl = Field(
        default="http://0.0.0.0:8588",
        description="Base URL (http(s)://ip.add.ddr.ess|URL:port) of this connector entry point"
    )
    dsx_connect_url: HttpUrl = Field(
        default="http://0.0.0.0:8586",
        description="Complete URL (http(s)://ip.add.ddr.ess|URL:port) of the dsx-connect entry point"
    )
    register_with_core: bool = Field(
        default=True,
        description="Whether this connector should self-register with a 1g dsx-connect core.",
    )
    register_with_control_plane: bool = Field(
        default=False,
        description="Whether this connector should self-register with the DSX-Connect 2 control plane.",
    )
    integration_id: str = Field(
        default="",
        description="Optional existing DSX-Connect 2 integration_id to link during connector registration.",
    )
    instance_id: str = Field(
        default="",
        description="Optional runtime instance identifier for dsx-connect-v2 registration.",
    )
    platform: str = Field(
        default="",
        description="Optional DSX-Connect 2 platform identifier override.",
    )
    platform_key: str = Field(
        default="",
        description="Optional DSX-Connect 2 stable platform key override.",
    )
    connector_labels: dict = Field(
        default_factory=dict,
        description="Optional labels included with DSX-Connect 2 connector instance registration.",
    )
    capabilities: dict = Field(
        default_factory=dict,
        description="Optional DSX-Connect 2 connector capabilities override, for example write=true.",
    )
    lease_seconds: int = Field(
        default=120,
        description="Connector instance lease duration advertised to DSX-Connect 2.",
    )
    item_action: ItemActionEnum = ItemActionEnum.NOTHING
    item_action_move_metainfo: str = "dsxconnect-quarantine"
    asset: str = ""
    filter: str = ""
    # Optional, human-friendly name shown in UI cards
    display_name: str = ""
    # Optional, custom icon to show in UI; accepts data URI, raw SVG, or short emoji
    display_icon: str = ""

    # TLS/SSL settings (server + outbound)
    use_tls: bool = Field(default=False, description="Serve connector over HTTPS using provided cert/key")
    tls_certfile: Optional[str] = Field(default=None, description="Path to TLS certificate file")
    tls_keyfile: Optional[str] = Field(default=None, description="Path to TLS private key file")
    verify_tls: bool = Field(default=True, description="Verify TLS when making outbound HTTP calls")
    ca_bundle: Optional[str] = Field(default=None, description="Optional CA bundle path for outbound verification")

    class Config:
        env_prefix = "DSXCONNECTOR_"
        env_file = ".env"
        env_file_encoding = "utf-8"
        env_nested_delimiter = "__"
        extra = "forbid"
