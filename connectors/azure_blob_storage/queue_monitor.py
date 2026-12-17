"""Event Grid -> private Storage Queue -> protected-scope scans.

Delivery is at least once. A durable event ledger suppresses retries after enqueue;
a crash between enqueue and ledger commit can still deliver a duplicate scan.
"""
import base64
import json
from pathlib import Path
import sqlite3
import time
from urllib.parse import quote, unquote, urlsplit

from shared.models.connector_models import ScanRequestModel
from shared.protection.filters import EffectiveSelection
from shared.connector_filters import ConnectorFilter


class InvalidEvent(ValueError):
    pass


def decode_events(content):
    try:
        try:
            value = json.loads(content)
        except (ValueError, TypeError):
            value = json.loads(base64.b64decode(content, validate=True))
        events = value if isinstance(value, list) else [value]
        if not events or len(events) > 32 or not all(isinstance(e, dict) for e in events):
            raise ValueError()
        return events
    except (ValueError, TypeError, UnicodeError) as exc:
        raise InvalidEvent('invalid_event_grid_message') from exc


def blob_event(event, account, resource_id):
    if event.get('eventType') != 'Microsoft.Storage.BlobCreated':
        return None
    if str(event.get('topic', '')).lower() != resource_id.lower():
        raise InvalidEvent('unexpected_event_source')
    event_id = event.get('id')
    data = event.get('data') or {}
    url = urlsplit(str(data.get('url') or ''))
    if (not event_id or url.scheme != 'https' or url.netloc not in
            {account + '.blob.core.windows.net', account + '.dfs.core.windows.net'}
            or url.query or url.fragment or url.username):
        raise InvalidEvent('invalid_blob_event_url')
    container, separator, key = url.path.lstrip('/').partition('/')
    if not container or not separator or not key:
        raise InvalidEvent('invalid_blob_event_path')
    size = data.get('contentLength')
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        size = None
    return str(event_id), unquote(container), unquote(key), size


class AzureQueueMonitor:
    def __init__(self, queue, poison_queue, scopes_getter, enqueue, state_directory,
                 *, account, resource_id, configured_root='', restriction='', legacy_filter=''):
        self.queue, self.poison_queue = queue, poison_queue
        self.scopes_getter, self.enqueue = scopes_getter, enqueue
        self.account, self.resource_id = account, resource_id
        self.configured_root, self.restriction = configured_root.strip('/'), restriction
        self.legacy = ConnectorFilter(legacy_filter)
        root = Path(state_directory)
        root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / 'azure-event-ledger.sqlite3')
        self.db.execute('CREATE TABLE IF NOT EXISTS processed (id TEXT PRIMARY KEY, completed REAL NOT NULL)')
        self.db.commit()

    def matching_scope(self, scopes, container, key):
        identity = container + '/' + key
        if self.configured_root and not (identity == self.configured_root or identity.startswith(self.configured_root + '/')):
            return None
        legacy_path = identity[len(self.configured_root):].lstrip('/') if self.configured_root else key
        if not self.legacy.allows(legacy_path, is_dir=False):
            return None
        matches = []
        for scope in scopes:
            if not scope.get('enabled') or scope.get('mode') != 'monitor':
                continue
            root = scope.get('resource_selector', '').strip('/')
            if not root or not identity.startswith(root + '/'):
                continue
            relative = identity[len(root)+1:]
            policy = scope.get('protection_policy') or scope.get('post_scan_policy') or {}
            if EffectiveSelection(policy, self.restriction).allows(relative, repository_path=identity):
                matches.append((len(root), scope))
        return max(matches, key=lambda pair: pair[0])[1] if matches else None

    async def poll_once(self):
        scopes = await self.scopes_getter()  # Failure here leaves queue messages untouched.
        queued = 0
        async for message in self.queue.receive_messages(messages_per_page=8, max_messages=8, visibility_timeout=300):
            try:
                events = decode_events(message.content)
                # Validate the complete envelope before enqueueing any part of it.
                parsed = [blob_event(e, self.account, self.resource_id) for e in events]
                for value in parsed:
                    if value is None:
                        continue
                    event_id, container, key, size = value
                    if self.db.execute('SELECT 1 FROM processed WHERE id=?', (event_id,)).fetchone():
                        continue
                    scope = self.matching_scope(scopes, container, key)
                    if scope is not None:
                        result = await self.enqueue([ScanRequestModel(
                            location=f"azblob://{container}/{quote(key, safe='/')}",
                            metainfo=container + '/' + key, size_in_bytes=size,
                            scan_source='connector_monitor')])
                        status = getattr(result.status, 'value', result.status)
                        if status != 'success':
                            raise RuntimeError('monitor_scan_not_accepted')
                        queued += 1
                    self.db.execute('INSERT OR IGNORE INTO processed VALUES (?,?)', (event_id, time.time()))
                    self.db.commit()
                await self.queue.delete_message(message)
            except InvalidEvent:
                # Preserve the original envelope in a separate queue for inspection.
                await self.poison_queue.send_message(message.content, time_to_live=604800)
                await self.queue.delete_message(message)
            # Transient failures propagate; the message becomes visible again.
        self.db.execute('DELETE FROM processed WHERE completed < ?', (time.time() - 8 * 86400,))
        self.db.commit()
        return queued

    def close(self):
        self.db.close()
