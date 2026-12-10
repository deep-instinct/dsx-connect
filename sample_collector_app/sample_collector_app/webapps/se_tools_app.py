import asyncio
from typing import Annotated
import os
import pathlib
import json
import tempfile
import zipfile
import shutil

from fastapi import Request, FastAPI, HTTPException
from contextlib import asynccontextmanager
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from sample_collector_app.webapps.version import SE_TOOLS_VERSION

import logging

from starlette.background import BackgroundTask
from starlette.responses import HTMLResponse, FileResponse, StreamingResponse

from sample_collector_app.models.config import Config
from sample_collector_app.models.config import ConfigRepositoryEnum
from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.models.file_info import FileNameFormatEnum
from sample_collector_app.database.search_results_tinydb import SearchResultsTinyDB
from sample_collector_app.repository.models.search import SearchModel, FileTypeEnum
from sample_collector_app.repository.workers.repository_download_worker import RepositoryDownloadWorker
from sample_collector_app.repository.workers.repository_search_worker import RepositorySearchWorker
from sample_collector_app.workers.config_worker import FileConfigWorker
from sample_collector_app.webapps.dependencies import tags_metadata, static_path, conf_path
from sample_collector_app.webapps.dsxa_scan import download_and_scan, make_dsxa_client
from sample_collector_app.webapps.dianna import DiannaClient, DiannaError, summarize as dianna_summary, error_summary as dianna_error, \
    upload_file_name as dianna_upload_name
from sample_collector_app.webapps.sample_pipeline import process_samples
from sample_collector_app.models.config import ConfigDIANNA
from dsxa_sdk_py import AuthenticationError, DSXAError, NotFoundError, BadRequestError, ServerError
from sample_collector_app.webapps.sample_sets import router as sample_sets_router, SampleModel
from sample_collector_app.webapps.hash_lookup import lookup_hashes
from sample_collector_app.webapps.local_samples import require_local_client, is_local, import_files, copy_local
# from sample_collector_app.repository.workers.services import DCloudFileReputationService
# from archive.services import ScanResultsService
# from archive.services import ServiceManager, ManagedServicesEnum


class SelectedActionModel(BaseModel):
    # file_infos carries the search metadata (file_name, file_type, ...) needed by filename_format;
    # hashes is still accepted for API callers that only have hashes
    # SampleModel adds local_path for samples imported from local files
    file_infos: list[SampleModel] = []
    hashes: list[str] = []
    repository: ConfigRepositoryEnum = ConfigRepositoryEnum.VIRUS_TOTAL3
    download_folder: str = 'SC_DOWNLOADS'
    filename_format: str = FileNameFormatEnum.file_hash.value

    def selected_file_infos(self) -> list[FileInfoModel]:
        known = {fi.sha256_hash for fi in self.file_infos}
        return self.file_infos + [FileInfoModel(sha256_hash=h) for h in self.hashes if h not in known]

    def split_local(self, request: Request) -> tuple[list[FileInfoModel], list[FileInfoModel]]:
        """(remote, local) file infos; local files may only be used by a client on this machine."""
        file_infos = self.selected_file_infos()
        local = [fi for fi in file_infos if is_local(fi)]
        if local:
            require_local_client(request)
        return [fi for fi in file_infos if not is_local(fi)], local


class ScannerTestRequest(BaseModel):
    # Fields included in the request replace the saved settings, even when null/empty (an empty token means "send no
    # token"), so the current Settings form can be tested before saving. Omitted fields use the saved values.
    scan_binary_url: str | None = None
    scan_auth_token: str | None = None
    protected_entity: int | None = None


class DiannaTestRequest(BaseModel):
    # same semantics as ScannerTestRequest: included fields (even empty) replace the saved DIANNA settings
    base_url: str | None = None
    api_token: str | None = None
    msp_id: int | None = None


class DiannaSubmitRequest(SelectedActionModel):
    archive_password: str | None = None  # for password-protected archives


class DiannaResultsRequest(BaseModel):
    analysis_ids: list[int]


class ImportRequest(BaseModel):
    paths: list[str]
    recursive: bool = True


class SEToolsApp(FastAPI):
    def __init__(self, *args, lifespan, **kwargs):
        super().__init__(*args, lifespan=lifespan, **kwargs)
        self.config_worker = None
        self.repository_search_worker = None

    async def startup(self, conf_filepath: pathlib.Path):
        conf_file_path = os.getenv("SE_TOOLS_CONFIG", f'{conf_filepath}/se_tools_config.json')
        conf_path = pathlib.Path(conf_file_path)
        self.config_worker = FileConfigWorker(source=conf_path)
        logging.debug(f'Successfully loaded configuration: {self.config_worker.config}')
        await self.initialize_services()

    @property
    def repository_config(self):
        return self.config_worker.config.repositories

    async def shutdown(self):
        pass

    def update(self):
        pass

    async def initialize_services(self):
        # if not self._dpa_client:
        #     raise TypeError('Please initialize initialize_dpa_client before initializing services')
        # config_service = self._service_manager.get_service(ManagedServices.CONFIG_SERVICE)
        self.repository_search_worker = RepositorySearchWorker(self.config_worker.config.repositories)

        # this may seem a little silly to be able to turn on and off routers, since the config file
        # is reconfigurable via the conf file and the API, however, when we want to "build" a dpa-proxy
        # with limited features, we could set configuration to only allow certain routers, and compile
        # the dpa-proxy into a set configuration container image

        # app.include_router(DPAResultsRouter(), prefix='/dpa-proxy', tags=['results'])

        # if config_service.config.dpa_proxy.config == ConfigEnabledEnum.ENABLED:
        #     self.include_router(ConfigRouter(), prefix='/dpa-proxy', tags=['config'])
        #
        # if config_service.config.dpa_proxy.scan == ConfigEnabledEnum.ENABLED:
        #     self._service_manager.register(ManagedServicesEnum.DPA_SCAN_SERVICE, DPAScanService(), ConfigDPAScanService)
        #     self.include_router(DPAScanRouter(), prefix='/dpa-proxy', tags=['scan'])
        #
        # if config_service.config.dpa_proxy.monitor == ConfigEnabledEnum.ENABLED:
        #     self._service_manager.register(ManagedServicesEnum.DPA_MONITOR_SERVICE, DPAMonitorService())
        #     self.include_router(DPAMonitorRouter(), prefix='/dpa-proxy', tags=['monitor'])

        # if config_service.config.dpa_proxy.quarantine == ConfigEnabledEnum.ENABLED:
        #     self._dpa_quarantine_service = QuarantineService(dpa_results_service=self._dpa_results_service,
        #                                                      dpa_scan_service=self._dpa_scan_service)
        #     dpa_quarantine_router = DPAQuarantineRouter(dpa_results_service=self._dpa_results_service,
        #                                                 quarantine_service=self._dpa_quarantine_service)
        #     self.include_router(dpa_quarantine_router, prefix='/dpa-proxy', tags=['quarantine'])
        #

        # if config_service.config.dpa_proxy.aws == ConfigEnabledEnum.ENABLED:
        #     self._service_manager.register(ManagedServicesEnum.AWS_BUCKET_SERVICE, AWSBucketScanService())
        #     dpa_aws_router = AWSBucketScanRouter()
        #     self.include_router(dpa_aws_router, prefix='/dpa-proxy', tags=['aws'])

        # if config_service.config.dpa_proxy.onedrive == ConfigEnabledEnum.ENABLED:
        #     self._onedrive_scan_service = OneDriveScanService(dpa_scan_service=self._dpa_scan_service)
        #     self._file_rep_service = FileReputationService()
        #     dpa_onedrive_router = OneDriveScanRouter(onedrive_scan_service=self._onedrive_scan_service,
        #                                                      file_rep_service=self._file_rep_service)
        #     self.include_router(dpa_onedrive_router, prefix='/dpa-proxy', tags=['onedrive'])


    # async def update_services(self, config: ConfigDPAProxy):
    #     self._dpa_client = DPAClient(config)
    #     self._dpa_scan_service.update_service(self._dpa_client)


@asynccontextmanager
async def lifespan(se_tools_app: SEToolsApp):
    await se_tools_app.startup(conf_filepath=conf_path)
    logging.debug("Application startup completed.")
    try:
        yield
    finally:
        # await app.shutdown()
        logging.debug("Application shutdown completed.")

app = SEToolsApp(title='SE Tools API',
                 description='SE Tools App and API',
                 version=SE_TOOLS_VERSION,
                 openapi_tags=tags_metadata,
                 docs_url='/res',
                 lifespan=lifespan)

app.mount("/static", StaticFiles(directory=static_path, html=True), name='static')
app.include_router(sample_sets_router)


@app.middleware('http')
async def revalidate_ui_files(request: Request, call_next):
    """The page and its static files must be re-checked on every load (served locally, so cheap): the desktop app keeps a
    persistent webview cache, and without this it can keep showing an old page after the app is updated."""
    response = await call_next(request)
    if request.url.path == '/' or request.url.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'no-cache'
    return response

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    home_path = pathlib.Path(static_path / 'html/se_tools_app.html')
    return FileResponse(home_path)


@app.get('/config', tags=['Config'], description='Get full configuration.')
def get_default_config():
    return app.config_worker.config


@app.put('/config', tags=['Config'], description='Update full configuration.')
def put_config(new_config: Config, persist: bool = False):
    app.config_worker.config = new_config
    if persist:
        app.config_worker.save_config()
    return {'status': 'success', 'persist': persist}


# don't need this as the FileTypeEnum
@app.get('/file_types', tags=['Config'], description='Get file types supported.')
def get_file_types():
    file_types = [e.value for e in FileTypeEnum]
    return {'file_types': file_types}


@app.post('/search', tags=['Search'],
          description='Create a search on a set of repositories based on Search criteria.  Default repository '
                      'is always Virus Total but other repositories can be searched as well.  '
                      'Results will be the intersection of each repository, i.e., '
                      'file_paths that match the search criteria and can be found in each of the repositories.')
async def post_search(search: SearchModel):
    logging.debug(f'Search request posted: {search}')

    view = await app.repository_search_worker.search_async(search)
    logging.debug(view.to_csv())
    search_db = SearchResultsTinyDB("database/se_tools.json")
    search_db.insert(search, view)
    return view.to_json()


@app.post('/download', tags=['Download'],
          description='Download files on a set of repositories based on Search criteria.  Default repository '
                      'is always Virus Total but other repositories can be searched as well.  '
                      'Results will be the intersection of each repository, i.e., '
                      'file_paths that match the search criteria and can be found in each of the repositories.')
async def post_download(search: SearchModel,
                        download_folder: str = 'SC_DOWNLOADS',
                        filename_format: str = FileNameFormatEnum.file_hash.value):
    logging.debug(f'Search request posted: {search}')
    view = await app.repository_search_worker.search_async(search)
    file_infos = view.file_infos()

    repo_id = search.repositories[0] if search.repositories else ConfigRepositoryEnum.VIRUS_TOTAL3
    download_worker = RepositoryDownloadWorker(repository_id=repo_id,
                                               repository_config=app.repository_config)
    downloaded = await download_worker.download_files_async(file_infos=file_infos,
                                                            download_folder=pathlib.Path(download_folder),
                                                            filename_format=filename_format)
    return {
        'status': 'success',
        'repository': repo_id,
        'download_folder': str(pathlib.Path(download_folder).absolute()),
        'requested': len(file_infos),
        'downloaded': len(downloaded),
        'manifest': view.to_json()
    }


@app.post('/fetch', tags=['Download'], description='Alias of /download (search + download).')
async def post_fetch(search: SearchModel,
                     download_folder: str = 'SC_DOWNLOADS',
                     filename_format: str = FileNameFormatEnum.file_hash.value):
    return await post_download(search=search, download_folder=download_folder, filename_format=filename_format)


@app.get('/test_dpa_connection', tags=['Config'], description='Test configured DSX/A scanner connectivity.')
async def get_test_dpa_connection(alternate_dpa_url: str = None):
    return await post_test_dpa_connection(ScannerTestRequest(scan_binary_url=alternate_dpa_url))


@app.post('/test_dpa_connection', tags=['Config'],
          description='Test DSX/A scanner connectivity and auth by scanning a tiny sample with the DSXA SDK.  Fields '
                      'left empty use the saved configuration.')
async def post_test_dpa_connection(test: ScannerTestRequest):
    saved = app.config_worker.config.dpa_scan_worker
    overrides = {k: (v.strip() or None) if isinstance(v, str) else v
                 for k, v in test.model_dump(exclude_unset=True).items()}
    config = saved.model_copy(update=overrides)
    if not config.scan_binary_url:
        raise HTTPException(status_code=400, detail='No DSX/A scanner URL configured.')
    try:
        async with make_dsxa_client(config, timeout=10) as client:
            response = await client.scan_binary(b'SE Tools connection test')
    except AuthenticationError:
        raise HTTPException(status_code=401, detail='Scanner reachable, but it rejected the auth token.')
    except NotFoundError:
        raise HTTPException(status_code=502, detail=f'Reached {config.scan_binary_url}, but it has no DSX/A scan API '
                                                    '(HTTP 404) - check the URL.')
    except (BadRequestError, ServerError) as ex:
        raise HTTPException(status_code=502, detail=f'DSX/A responded with an error: {ex}')
    except DSXAError as ex:
        raise HTTPException(status_code=503, detail=f'No connectivity to DSX/A at {config.scan_binary_url}: {ex}')
    return {'status': 'success', 'message': f'Connected to DSX/A (test verdict: {response.verdict.value})',
            'description': config.scan_binary_url}


@app.post('/results/download', tags=['Download'], description='Download selected result hashes.')
async def post_results_download(action: SelectedActionModel, request: Request):
    remote, local = action.split_local(request)
    downloaded = await _download_or_copy(action, remote, local, pathlib.Path(action.download_folder))
    return {
        'status': 'success',
        'repository': action.repository,
        'requested': len(remote) + len(local),
        'downloaded': len(downloaded),
        'download_folder': str(pathlib.Path(action.download_folder).absolute())
    }


@app.post('/results/download/archive', tags=['Download'], response_class=FileResponse,
          description='Download selected result hashes as a ZIP archive.')
async def post_results_download_archive(action: SelectedActionModel, request: Request):
    remote, local = action.split_local(request)
    archive_dir = pathlib.Path(tempfile.mkdtemp(prefix='se-tools-download-'))
    samples_dir = archive_dir / 'samples'
    samples_dir.mkdir()
    archive_path = archive_dir / 'dsx-selected-samples.zip'

    try:
        downloaded = await _download_or_copy(action, remote, local, samples_dir)

        with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for sample_path in sorted(samples_dir.iterdir()):
                if sample_path.is_file():
                    archive.write(sample_path, arcname=sample_path.name)

        return FileResponse(
            archive_path,
            media_type='application/zip',
            filename='dsx-selected-samples.zip',
            background=BackgroundTask(_cleanup_download_archive, archive_dir),
            headers={
                'X-Requested-Samples': str(len(remote) + len(local)),
                'X-Downloaded-Samples': str(len(downloaded)),
            })
    except Exception:
        _cleanup_download_archive(archive_dir)
        raise


def _cleanup_download_archive(archive_dir: pathlib.Path):
    shutil.rmtree(archive_dir, ignore_errors=True)


async def _download_or_copy(action: SelectedActionModel, remote: list[FileInfoModel], local: list[FileInfoModel],
                            folder: pathlib.Path) -> list[FileInfoModel]:
    """Downloads repository samples and copies local ones into folder, both named by action.filename_format."""
    done = []
    if remote:
        download_worker = RepositoryDownloadWorker(repository_id=action.repository,
                                                   repository_config=app.repository_config)
        done += await download_worker.download_files_async(file_infos=remote, download_folder=folder,
                                                           filename_format=action.filename_format)
    if local:
        done += await asyncio.to_thread(copy_local, local, folder, action.filename_format)
    return done


@app.post('/samples/import', tags=['Samples'],
          description='Import local files (files and/or folders on the machine running SE Tools) as samples: computes '
                      'SHA256 for each file.  Streams newline-delimited JSON: {"type": "start", "total": n}, then one '
                      '{"type": "file", "row": {...}} or {"type": "error", ...} line per file.')
async def post_samples_import(import_request: ImportRequest, request: Request):
    require_local_client(request)
    paths = [pathlib.Path(p).expanduser() for p in import_request.paths if p.strip()]
    missing = [str(p) for p in paths if not p.exists()]
    if not paths or missing:
        raise HTTPException(status_code=404, detail=f'Not found: {", ".join(missing) or "no path given"}')

    async def stream():
        async for item in import_files(paths, recursive=import_request.recursive):
            yield json.dumps(item) + '\n'

    return StreamingResponse(stream(), media_type='application/x-ndjson')


@app.post('/results/scan', tags=['Scan'],
          description='Download selected samples in-memory and scan each with DSX/A.  Streams newline-delimited JSON: '
                      'one {"type": "result", ...} line per sample as its verdict arrives, then a {"type": "summary"} line.')
async def post_results_scan(action: SelectedActionModel, request: Request):
    remote, local = action.split_local(request)
    scan_binary_url = app.config_worker.config.dpa_scan_worker.scan_binary_url
    if not scan_binary_url:
        raise HTTPException(status_code=400, detail='No DSX/A scanner URL configured - set it in Settings.')

    file_infos = remote + local
    scanner_config = app.config_worker.config.dpa_scan_worker
    concurrency = scanner_config.scan_concurrent_connections or 10

    async def stream_results():
        counts = {}
        async with make_dsxa_client(scanner_config) as client:
            async for result in download_and_scan(file_infos=file_infos,
                                                  repository_id=action.repository,
                                                  repository_config=app.repository_config,
                                                  client=client,
                                                  concurrency=concurrency):
                counts[result['category']] = counts.get(result['category'], 0) + 1
                yield json.dumps({'type': 'result', **result}) + '\n'
        yield json.dumps({'type': 'summary', 'requested': len(file_infos), 'scanner_url': scan_binary_url,
                          'counts': counts}) + '\n'

    return StreamingResponse(stream_results(), media_type='application/x-ndjson')


# ---------------------------------------------------------------------------------------------------------------------
# DIANNA: upload selected samples for AI analysis, then poll results (analyses run asynchronously on the server)

def _dianna_config(overrides: dict | None = None) -> ConfigDIANNA:
    saved = app.config_worker.config.dianna or ConfigDIANNA()
    return saved.model_copy(update=overrides or {})


@app.post('/test_dianna_connection', tags=['Config'],
          description='Check the DIANNA server URL and API token by reading the DIANNA configuration (quota). '
                      'Fields included in the request replace the saved settings, even when empty.')
async def post_test_dianna_connection(test: DiannaTestRequest):
    overrides = {k: (v.strip() or None) if isinstance(v, str) else v
                 for k, v in test.model_dump(exclude_unset=True).items()}
    try:
        async with DiannaClient(_dianna_config(overrides), timeout=20) as client:
            config = await client.get_config()
    except DiannaError as ex:
        raise HTTPException(status_code=ex.status_code if ex.status_code in (401, 403, 404) else 502, detail=str(ex))
    return {'status': 'success', **config}


@app.get('/dianna/quota', tags=['DIANNA'], description='Remaining DIANNA analysis quota for the configured connector.')
async def get_dianna_quota():
    try:
        async with DiannaClient(_dianna_config(), timeout=20) as client:
            return await client.get_config()
    except DiannaError as ex:
        raise HTTPException(status_code=ex.status_code if ex.status_code in (401, 403, 404) else 502, detail=str(ex))


@app.post('/results/dianna', tags=['DIANNA'],
          description='Upload selected samples to DIANNA.  Streams newline-delimited JSON: one {"type": "result", '
                      '"sha256_hash": ..., "dianna": {...}} line per sample once its upload is accepted (status is '
                      'usually still in progress - poll /dianna/results), then a {"type": "summary"} line.')
async def post_results_dianna(action: DiannaSubmitRequest, request: Request):
    remote, local = action.split_local(request)
    file_infos = remote + local
    config = _dianna_config()
    try:
        client = DiannaClient(config)
    except DiannaError as ex:
        raise HTTPException(status_code=400, detail=str(ex))

    async def upload(file_info: FileInfoModel, content: bytes) -> dict:
        try:
            done = await client.analyze(dianna_upload_name(file_info), content, action.archive_password)
            summary = dianna_summary(done)
        except DiannaError as ex:
            summary = dianna_error(str(ex))
        return {'sha256_hash': file_info.sha256_hash, 'dianna': summary}

    def unavailable(file_info: FileInfoModel, category: str, description: str) -> dict:
        return {'sha256_hash': file_info.sha256_hash, 'dianna': dianna_error(description, category)}

    async def stream():
        counts = {}
        async with client:
            async for result in process_samples(file_infos, action.repository, app.repository_config, upload,
                                                unavailable, concurrency=config.concurrent_uploads or 3):
                category = result['dianna']['category']
                counts[category] = counts.get(category, 0) + 1
                yield json.dumps({'type': 'result', **result}) + '\n'
        yield json.dumps({'type': 'summary', 'requested': len(file_infos), 'counts': counts}) + '\n'

    return StreamingResponse(stream(), media_type='application/x-ndjson')


@app.post('/dianna/restart', tags=['DIANNA'],
          description='Restart FAILED/TIMEOUT/TOO_MANY_REQUESTS analyses on the files already uploaded (no re-upload). '
                      'Returns {"results": {"<id>": {...summary...}}}; restarted analyses are back in progress.')
async def post_dianna_restart(restart_request: DiannaResultsRequest):
    try:
        client = DiannaClient(_dianna_config())
    except DiannaError as ex:
        raise HTTPException(status_code=400, detail=str(ex))

    async def restart(analysis_id: int) -> tuple[int, dict]:
        try:
            await client.restart(analysis_id)
            return analysis_id, dianna_summary(await client.get_result(analysis_id))
        except DiannaError as ex:
            return analysis_id, dianna_error(f'Restart failed: {ex}', analysis_id=analysis_id)

    async with client:
        restarted = await asyncio.gather(*(restart(i) for i in dict.fromkeys(restart_request.analysis_ids)))
    return {'results': {str(analysis_id): summary for analysis_id, summary in restarted}}


@app.post('/dianna/results', tags=['DIANNA'],
          description='Current state of DIANNA analyses by ID: {"results": {"<id>": {...summary...}}}.')
async def post_dianna_results(results_request: DiannaResultsRequest):
    try:
        client = DiannaClient(_dianna_config())
    except DiannaError as ex:
        raise HTTPException(status_code=400, detail=str(ex))
    semaphore = asyncio.Semaphore(8)

    async def fetch(analysis_id: int) -> tuple[int, dict]:
        async with semaphore:
            try:
                return analysis_id, dianna_summary(await client.get_result(analysis_id))
            except DiannaError as ex:
                # connection problems and server errors are worth retrying; 4xx (not found, forbidden) are final
                retry = ex.status_code is None or ex.status_code >= 500
                return analysis_id, {**dianna_error(str(ex), analysis_id=analysis_id), 'retry': retry}

    async with client:
        fetched = await asyncio.gather(*(fetch(i) for i in dict.fromkeys(results_request.analysis_ids)))
    return {'results': {str(analysis_id): summary for analysis_id, summary in fetched}}


class HashLookupRequest(BaseModel):
    hashes: list[Annotated[str, Field(pattern=r'^[a-fA-F0-9]{64}$')]] = Field(min_length=1, max_length=20000)


@app.post('/samples/hashes', tags=['Samples'], description='Look up SHA256 hashes on VirusTotal; stream metadata and per-hash outcomes.')
async def post_sample_hashes(body: HashLookupRequest):
    config = app.repository_config.virustotal
    api_key = config.api_key if config else None
    if not api_key or not api_key.strip():
        raise HTTPException(status_code=400, detail='Set your VirusTotal API key in Settings before adding hashes.')
    hashes = list(dict.fromkeys(h.lower() for h in body.hashes))

    async def stream():
        counts = {}
        async for result in lookup_hashes(hashes, api_key):
            counts[result['status']] = counts.get(result['status'], 0) + 1
            yield json.dumps({'type': 'result', **result}) + '\n'
        yield json.dumps({'type': 'summary', 'total': len(hashes), 'counts': counts}) + '\n'

    return StreamingResponse(stream(), media_type='application/x-ndjson')
