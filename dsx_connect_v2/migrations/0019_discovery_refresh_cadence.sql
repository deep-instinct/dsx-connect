-- Discovery failures use the configured refresh cadence, not a separate retry policy.
-- Preserve operator values and the old policy in audit history; do not rewrite migration 0017.
DO $$
DECLARE previous JSONB; previous_revision BIGINT; simplified JSONB;
BEGIN
    SELECT settings,revision INTO previous,previous_revision FROM cp_discovery_settings WHERE singleton FOR UPDATE;
    IF previous ? 'retry_initial_seconds' OR previous ? 'retry_max_seconds' THEN
        simplified := previous - 'retry_initial_seconds' - 'retry_max_seconds';
        INSERT INTO cp_discovery_settings_audit(revision,previous_settings,settings)
            VALUES(previous_revision+1,previous,simplified);
        UPDATE cp_discovery_settings SET settings=simplified,revision=revision+1,updated_at=clock_timestamp() WHERE singleton;
    END IF;
END;
$$;

-- An old failed request is finished; a newer request queued during that failure remains pending.
WITH finished AS (
    UPDATE cp_discovery_refresh_queue q SET completed_at=clock_timestamp(),outcome='error'
    FROM cp_asset_inventory_status s
    WHERE q.integration_id=s.integration_id AND s.state='error'
      AND q.request_id=s.active_request_id AND q.completed_at IS NULL
    RETURNING q.request_id,q.completed_at
)
UPDATE cp_discovery_refresh_audit a SET completed_at=f.completed_at,outcome='error'
FROM finished f WHERE a.request_id=f.request_id AND a.completed_at IS NULL;

UPDATE cp_asset_inventory_status
SET detail='Discovery failed; retaining the last known inventory. Waiting for the next periodic or explicit refresh.'
WHERE state='error' AND detail IS DISTINCT FROM
    'Discovery failed; retaining the last known inventory. Waiting for the next periodic or explicit refresh.';
