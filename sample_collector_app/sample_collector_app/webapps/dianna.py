"""
DIANNA (Deep Instinct's AI file analysis) through the Deep Instinct management server REST API:

  POST /dianna/analyzeFile                 chunked base64 upload; 206 per chunk (upload_id), 200 when done (analysisId)
  GET  /dianna/analysisResult/{id}         status, isFileMalicious, threatTypes, diannaAnalysisResult (written analysis)
  GET  /dianna/config                      quota, max file size, supported file types

All endpoints need an API connector with the DIANNA_USER permission; the token goes in the Authorization header as is.
Analyses run asynchronously on the server: upload returns an analysis ID, and results are polled until terminal.
"""
import base64

import httpx

from sample_collector_app.models.config import ConfigDIANNA
from sample_collector_app.models.file_info import FileInfoModel

CHUNK_SIZE = 4 * 1024 * 1024  # API maximum; multi-chunk uploads need chunks that are multiples of 256 KiB
MAX_FILE_BYTES = 100 * 1024 * 1024  # API maximum total_bytes
IN_PROGRESS_STATUSES = {'CREATED', 'RESTARTED', 'IN_PROGRESS'}
RESTARTABLE_STATUSES = {'FAILED', 'TIMEOUT', 'TOO_MANY_REQUESTS'}


class DiannaError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def dianna_api_url(base_url: str) -> str:
    url = (base_url or '').strip().rstrip('/')
    return url if url.endswith('/api/v1') else f'{url}/api/v1'


class DiannaClient:
    def __init__(self, config: ConfigDIANNA, timeout: float = 120.0):
        if not config.base_url or not config.api_token:
            raise DiannaError('DIANNA is not configured: set the server URL and API token in Settings.')
        self._msp_id = config.msp_id
        self._client = httpx.AsyncClient(base_url=dianna_api_url(config.base_url),
                                         headers={'Authorization': config.api_token.strip()},
                                         verify=bool(config.verify_tls), timeout=timeout)

    async def __aenter__(self) -> 'DiannaClient':
        return self

    async def __aexit__(self, *exc):
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as ex:
            raise DiannaError(f'No connection to DIANNA at {self._client.base_url}: {ex}') from ex
        if response.status_code < 400:
            return response
        messages = {
            401: 'DIANNA rejected the API token.',
            403: 'The API connector does not have the DIANNA_USER permission (or the analysis belongs to another MSP).',
            404: 'Not found on the DIANNA server (check the URL or MSP ID).',
            413: 'File too large for DIANNA.',
            422: 'DIANNA license quota exceeded.',
        }
        detail = messages.get(response.status_code) or f'HTTP {response.status_code}: {response.text[:300]}'
        raise DiannaError(detail, response.status_code)

    async def get_config(self) -> dict:
        params = {'msp_id': self._msp_id} if self._msp_id else None
        return (await self._request('GET', '/dianna/config', params=params)).json()

    async def analyze(self, file_name: str, content: bytes, archive_password: str | None = None) -> dict:
        """Uploads `content` in chunks and returns the upload-done response ({analysisId, status})."""
        total = len(content)
        if total == 0:
            raise DiannaError('Empty file.')
        if total > MAX_FILE_BYTES:
            raise DiannaError(f'File is {total / 1048576:.0f} MB; DIANNA accepts up to {MAX_FILE_BYTES // 1048576} MB.')
        upload_id = None
        for start in range(0, total, CHUNK_SIZE):
            chunk = content[start:start + CHUNK_SIZE]
            body = {
                'start_byte': start,
                'end_byte': start + len(chunk) - 1,
                'total_bytes': total,
                'upload_id': upload_id,
                'file_name': file_name,
                'file_chunk': base64.b64encode(chunk).decode('ascii'),
            }
            if archive_password:
                body['archive_password'] = archive_password
            if self._msp_id:
                body['msp_id'] = self._msp_id
            response = await self._request('POST', '/dianna/analyzeFile', json=body)
            payload = response.json()
            if response.status_code == 206:
                upload_id = payload.get('upload_id') or upload_id
                continue
            return payload
        raise DiannaError('Upload finished without an analysis ID.')

    async def get_result(self, analysis_id: int) -> dict:
        return (await self._request('GET', f'/dianna/analysisResult/{int(analysis_id)}')).json()

    async def restart(self, analysis_id: int) -> None:
        """Re-runs a FAILED/TIMEOUT/TOO_MANY_REQUESTS analysis on the already uploaded file (no re-upload)."""
        await self._request('POST', f'/dianna/restartFailedAnalysis/{int(analysis_id)}')


def summarize(analysis: dict) -> dict:
    """The per-row DIANNA state stored in sample sets (snake_case, with a display category)."""
    status = analysis.get('status')
    malicious = bool(analysis.get('isFileMalicious'))
    # DIANNA can report SUCCESS a moment before it fills in the verdict, threat types and write-up; reading that
    # as "benign" would be wrong, so treat an empty SUCCESS as still in progress and keep polling
    incomplete = (status == 'SUCCESS' and not malicious and not analysis.get('threatTypes')
                  and not analysis.get('diannaAnalysisResult'))
    if status in IN_PROGRESS_STATUSES or incomplete:
        category = 'pending'
    elif status == 'BENIGN_FILE' or (status == 'SUCCESS' and not malicious):
        category = 'benign'
    elif status == 'SUCCESS':
        category = 'malicious'
    elif status == 'UNSUPPORTED_FILE_TYPE':
        category = 'unsupported'
    else:  # FAILED, TIMEOUT, TOO_MANY_REQUESTS
        category = 'error'
    threats = sorted(analysis.get('threatTypes') or [], key=lambda t: t.get('probability', 0), reverse=True)
    return {
        'analysis_id': analysis.get('analysisId'),
        'status': status,
        'category': category,
        'is_malicious': malicious,
        'threat_types': [{'threat_type': t.get('threatType'), 'probability': t.get('probability')} for t in threats],
        'analysis': analysis.get('diannaAnalysisResult'),
        'file_type': analysis.get('fileType'),
        'updated_at': analysis.get('updatedAt'),
    }


def error_summary(description: str, category: str = 'error', analysis_id: int | None = None) -> dict:
    return {'analysis_id': analysis_id, 'status': None, 'category': category, 'description': description}


def upload_file_name(file_info: FileInfoModel) -> str:
    """A readable name for DIANNA's report: original name + extension when known, else the hash."""
    name = file_info.file_name if file_info.file_name and not file_info.file_name.startswith('(') else file_info.sha256_hash
    ext = file_info.file_ext
    return f'{name}.{ext}' if ext and not name.lower().endswith(f'.{ext.lower()}') else name
