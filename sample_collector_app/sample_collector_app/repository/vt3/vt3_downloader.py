from typing import Union

import aiohttp

from sample_collector_app.repository.downloader import Downloader, DownloadHandler
import asyncio
from aiohttp import ClientSession, ClientResponseError
from sample_collector_app.utils.logging import dpx_logging
from sample_collector_app.repository import const
from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.models.config import ConfigVT

class VT3Downloader(Downloader):
    def __init__(self, config: ConfigVT, download_handler: DownloadHandler):
        super().__init__(config=config, download_handler=download_handler)
        self._api_key = config.api_key

    def get_session(self):
        _USER_AGENT_FMT = '{agent}; sescripts {version}; gzip'
        if not self._session:
            headers = {
                'X-Apikey': self._api_key,
                'Accept-Encoding': 'gzip',
                'User-Agent': _USER_AGENT_FMT.format_map({
                    'agent': 'unknown', 'version': 'se-tools'})
            }

            # if self._user_headers:
            #    headers.update(self._user_headers)

            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=False, limit=const.CONCURRENT_CONNECTIONS_LIMIT),
                headers=headers,
                trust_env=False,
                timeout=aiohttp.ClientTimeout(total=60))
        return self._session

    async def download_file_async(self, session: ClientSession, file_info: FileInfoModel) -> Union[FileInfoModel, None]:
        download_url = f'https://www.virustotal.com/api/v3/files/{file_info.sha256_hash}/download'
        try:
            async with session.get(url=download_url) as response:
                if response.status == 404:
                    msg = f'File does not exist on VirusTotal: {file_info.sha256_hash}'
                    dpx_logging.warning(msg)
                    # instead of raising exception, just report the failure and move on
                    await self._download_handler.handle_download_failed_async(file_info, msg)
                    # raise ClientResponseError(
                    #     response.request_info,
                    #     response.history,
                    #     status=response.status,
                    #     message="File not found"
                    # )
                    return None
                if response.status != 200:
                    if response.content_type == 'application/json':
                        try:
                            json_response = await response.json()
                            error = json_response.get('error', {})
                            error_code = error.get('code', 'Unknown')
                            error_msg = error.get('message', 'No message')
                            msg = f'Download of {file_info.sha256_hash} failed.  HTTP {response.status}, Error code: {error_code}, Message: {error_msg}'

                            dpx_logging.warning(msg)
                            await self._download_handler.handle_download_failed_async(file_info, msg)
                        except Exception as e:
                            dpx_logging.warning(f'Failed to parse JSON error for {file_info.sha256_hash}: {str(e)}')
                    # response.raise_for_status()
                return await self._download_handler.handle_download_async(stream_reader=response.content, file_info=file_info)
        except (UnicodeDecodeError, asyncio.TimeoutError, aiohttp.ClientOSError, aiohttp.ServerDisconnectedError) as e:
            msg = f'{download_url} failed. Error: {type(e).__name__}: {str(e)}'
            dpx_logging.error(msg)
            await self._download_handler.handle_download_failed_async(file_info, msg)
            # raise
