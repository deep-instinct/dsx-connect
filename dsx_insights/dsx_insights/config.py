from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class InsightsSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DSX_INSIGHTS__",
        extra="ignore",
    )

    # Read-only Postgres DSN for the dedicated dsx_insights_ro role.
    postgres_url: str = Field(
        default="postgresql://dsx_insights_ro:dsx_insights_ro@127.0.0.1:5432/dsx_connect_2"
    )
    # RabbitMQ management API base URL (e.g. http://dsx-connect-rabbitmq:15672).
    rabbitmq_mgmt_url: str = ""
    rabbitmq_mgmt_user: str = ""
    rabbitmq_mgmt_password: str = ""
    # Bearer token required on all endpoints when set.
    auth_token: str = ""
    # Kubernetes namespace for helm-secret/config history (auto-detected in-cluster when empty).
    namespace: str = ""
    # Max rows returned by detail endpoints.
    max_window_days: int = Field(default=90, ge=1)
    default_window_days: int = Field(default=7, ge=1)


settings = InsightsSettings()
