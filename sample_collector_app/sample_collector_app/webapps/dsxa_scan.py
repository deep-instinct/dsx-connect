"""
Scan samples with DSX/A through the DSXA Python SDK (dsxa_sdk_py.AsyncDSXAClient), yielding one result per sample as
soon as its verdict arrives, so the UI can fill in verdicts while the rest are still in flight.

Samples are fetched and fanned out to `concurrency` scanner workers by sample_collector_app.webapps.sample_pipeline.
"""
import asyncio
import datetime
import logging
from enum import Enum
from typing import AsyncIterator

from dsxa_sdk_py import AsyncDSXAClient, AuthenticationError, DSXAError
from pydantic import ValidationError

from sample_collector_app.models.config import ConfigDPAScanWorker, ConfigRepositoryEnum, ConfigRepositoryService
from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.webapps.sample_pipeline import process_samples

SCAN_BINARY_PATHS = ('/scan/binary/v2', '/scan/binary')


class VerdictCategoryEnum(str, Enum):
    MALICIOUS = 'malicious'
    BENIGN = 'benign'
    ENCRYPTED = 'encrypted'
    UNSUPPORTED = 'unsupported'
    NOT_SCANNED = 'not_scanned'
    NON_COMPLIANT = 'non_compliant'
    UNKNOWN = 'unknown'
    NOT_FOUND = 'not_found'  # could not be downloaded from the repository
    ERROR = 'error'          # download/scan request failed


def classify_verdict(verdict: str | None, reason: str | None = None, description: str | None = None) -> VerdictCategoryEnum:
    """Maps a DSX/A verdict (plus its reason/description text) to a display category."""
    verdict_text = (verdict or '').strip().lower()
    detail_text = f'{reason or ""} {description or ""}'.lower()

    if verdict_text == 'malicious':
        return VerdictCategoryEnum.MALICIOUS
    if verdict_text == 'benign':
        return VerdictCategoryEnum.BENIGN
    # encrypted files come back as e.g. Not Scanned with an encryption reason, so check details before the verdict
    if 'encrypt' in detail_text or 'password' in detail_text or 'encrypt' in verdict_text:
        return VerdictCategoryEnum.ENCRYPTED
    if 'unsupported' in verdict_text or 'unsupported' in detail_text:
        return VerdictCategoryEnum.UNSUPPORTED
    if 'compliant' in verdict_text:
        return VerdictCategoryEnum.NON_COMPLIANT
    if verdict_text == 'not scanned':
        return VerdictCategoryEnum.NOT_SCANNED
    return VerdictCategoryEnum.UNKNOWN


def dsxa_base_url(scan_binary_url: str) -> str:
    """SE Tools stores the full scan/binary/v2 URL; the SDK wants the scanner's base URL (scheme://host:port)."""
    url = scan_binary_url.strip().rstrip('/')
    for path in SCAN_BINARY_PATHS:
        if url.endswith(path):
            return url[:-len(path)]
    return url


def make_dsxa_client(config: ConfigDPAScanWorker, timeout: float = 600.0) -> AsyncDSXAClient:
    return AsyncDSXAClient(base_url=dsxa_base_url(config.scan_binary_url),
                           auth_token=config.scan_auth_token or None,
                           default_protected_entity=config.protected_entity,
                           verify_tls=bool(config.verify_tls),
                           timeout=timeout)


def _result(sha256_hash: str, category: VerdictCategoryEnum, verdict: str | None = None,
            description: str | None = None, reason: str | None = None, file_type: str | None = None,
            scan_duration_ms: float | None = None, threat_type: str | None = None, **details) -> dict:
    """details: optional extra scan facts (scan_guid, file_size_in_bytes, container_files_scanned, scanned_at)."""
    return {
        'sha256_hash': sha256_hash,
        'category': category.value,
        'verdict': verdict,
        'description': description,
        'reason': reason,
        'file_type': file_type,
        'scan_duration_ms': scan_duration_ms,
        'threat_type': threat_type,
        **{k: v for k, v in details.items() if v is not None},
    }


async def _scan_one(client: AsyncDSXAClient, sha256_hash: str, content: bytes) -> dict:
    try:
        response = await client.scan_binary(content)
    except AuthenticationError as ex:
        return _result(sha256_hash, VerdictCategoryEnum.ERROR, description=f'Scanner rejected the auth token: {ex}')
    except DSXAError as ex:
        logging.warning(f'DSX/A scan failed for {sha256_hash}: {ex}')
        return _result(sha256_hash, VerdictCategoryEnum.ERROR, description=f'Scan request failed: {ex}')
    except ValidationError as ex:
        return _result(sha256_hash, VerdictCategoryEnum.ERROR,
                       description=f'Unrecognized scanner response: {ex.errors()[0].get("msg", ex)}')

    verdict = response.verdict.value
    details = response.verdict_details
    duration_us = response.scan_duration_in_microseconds
    return _result(sha256_hash,
                   classify_verdict(verdict, details.reason, details.event_description),
                   verdict=verdict,
                   description=details.event_description,
                   reason=details.reason,
                   file_type=response.file_info.file_type if response.file_info else None,
                   scan_duration_ms=round(duration_us / 1000, 1) if duration_us is not None and duration_us >= 0 else None,
                   threat_type=details.threat_type.value if details.threat_type else None,
                   scan_guid=response.scan_guid,
                   file_size_in_bytes=response.file_info.file_size_in_bytes if response.file_info else None,
                   container_files_scanned=response.container_files_scanned,
                   scanned_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'))


async def download_and_scan(file_infos: list[FileInfoModel],
                            repository_id: ConfigRepositoryEnum,
                            repository_config: ConfigRepositoryService,
                            client: AsyncDSXAClient,
                            concurrency: int = 10) -> AsyncIterator[dict]:
    """Yields exactly one DSX/A result dict per file info, in completion order (see sample_collector_app.webapps.sample_pipeline)."""
    async def scan(file_info: FileInfoModel, content: bytes) -> dict:
        return await _scan_one(client, file_info.sha256_hash, content)

    def unavailable(file_info: FileInfoModel, category: str, description: str) -> dict:
        return _result(file_info.sha256_hash, VerdictCategoryEnum(category), description=description)

    async for result in process_samples(file_infos, repository_id, repository_config, scan, unavailable, concurrency):
        yield result
