# OneDrive Connector — Docker Compose

Use `connectors/onedrive/deploy/docker/docker-compose-onedrive-connector.yaml` as the base manifest. Provide the OneDrive app credentials and target folder (`SP_*` equivalents become `ONEDRIVE_*`). The connector mirrors the SharePoint workflow: it registers with dsx-connect, handles full scans, and — when monitoring is enabled — polls the Microsoft Graph drive delta feed for changes. For `ONEDRIVE_ASSET`, browse to the folder in OneDrive, note its path (e.g., `/Documents/dsx-connect`), and supply that drive-relative string.

## Monitoring

Set `DSXCONNECTOR_MONITOR=true` (and optionally `DSXCONNECTOR_MONITOR_INTERVAL_SECONDS`, default `30`, range `5`–`3600`) to enable delta-poll monitoring — the supported change-detection path. No public webhook URL or Graph subscription is required; the delta cursor is persisted under `DSXCONNECTOR_DATA_DIR`. Run a single connector replica when monitoring is enabled (the cursor is shared state). The `ONEDRIVE_WEBHOOK_*` / `DSXCONNECTOR_ONEDRIVE_WEBHOOK_*` Graph subscription settings are legacy (they require a public HTTPS `notificationUrl` plus renewal) and intended for serious-dev/advanced use only.

{% include-markdown "shared/_common_connector.md" %}

{% include-markdown "shared/_common_connector_docker_tls.md" %}
