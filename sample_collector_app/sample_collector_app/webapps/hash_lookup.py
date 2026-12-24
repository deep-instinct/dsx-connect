"""Bounded VirusTotal hash lookups with an outcome for every requested SHA256."""
import asyncio
from datetime import datetime, timezone
from pathlib import PureWindowsPath

import httpx

from sample_collector_app.models.file_info import FileInfoModel

VT_FILES_URL = 'https://www.virustotal.com/api/v3/files'


def metadata_row(sha256: str, payload: dict) -> dict:
    attrs = payload['data']['attributes']
    if not isinstance(attrs, dict):
        raise ValueError('Invalid VT attributes')
    name = attrs.get('meaningful_name') or next(iter(attrs.get('names') or []), None)
    name = PureWindowsPath(name).stem if name else None
    stats = attrs.get('last_analysis_stats') or {}
    positives = stats.get('malicious')
    epoch = attrs.get('first_submission_date')
    row = FileInfoModel(
        sha256_hash=sha256, file_name=name, file_ext=attrs.get('type_extension'),
        file_type=attrs.get('type_tag'), file_size=attrs.get('size', -1),
        first_seen=datetime.fromtimestamp(epoch, timezone.utc) if epoch is not None else None,
        md5_hash=attrs.get('md5'),
        popular_threat_classification=(attrs.get('popular_threat_classification') or {}).get('suggested_threat_label'),
        last_analysis_stats=f'{positives} of {sum(stats.values())}' if positives is not None else None,
    )
    return row.model_dump(mode='json')


async def lookup_hashes(hashes: list[str], api_key: str, *, concurrency=4, transport=None):
    """Stream results without downloading files. Stop new requests on auth/quota errors."""
    pending = asyncio.Queue()
    results = asyncio.Queue()
    for sha in hashes:
        pending.put_nowait(sha)
    stop_reason = None
    async with httpx.AsyncClient(headers={'x-apikey': api_key}, timeout=30, transport=transport) as client:
        async def worker():
            nonlocal stop_reason
            while not pending.empty():
                sha = pending.get_nowait()
                result = {'sha256_hash': sha, 'status': 'not_checked', 'message': stop_reason}
                if not stop_reason:
                    try:
                        response = await client.get(f'{VT_FILES_URL}/{sha}')
                        if response.status_code == 404:
                            result.update(status='not_found', message='Not found on VirusTotal')
                        elif response.status_code in (401, 403, 429):
                            stop_reason = {401: 'VirusTotal rejected the API key',
                                           403: 'VirusTotal denied access; check API permissions',
                                           429: 'VirusTotal rate limit or quota reached; retry later'}[response.status_code]
                            result.update(status='error', message=stop_reason)
                        else:
                            response.raise_for_status()
                            result.update(status='found', row=metadata_row(sha, response.json()), message='Found on VirusTotal')
                    except httpx.HTTPStatusError as exc:
                        result.update(status='error', message=f'VirusTotal returned HTTP {exc.response.status_code}')
                    except httpx.RequestError:
                        result.update(status='error', message='Could not reach VirusTotal; retry this hash')
                    except (ValueError, KeyError, TypeError, OverflowError, AttributeError, OSError):
                        result.update(status='error', message='VirusTotal returned invalid file metadata')
                await results.put(result)

        tasks = [asyncio.create_task(worker()) for _ in range(min(concurrency, len(hashes)))]
        try:
            for _ in hashes:
                yield await results.get()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
