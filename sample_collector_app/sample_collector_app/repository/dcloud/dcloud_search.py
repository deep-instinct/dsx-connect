import aiohttp

from sample_collector_app.repository.search import Search, SearchCallback
from sample_collector_app.repository.view import View

from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.repository.models.verdicts import DCloudEnum
from sample_collector_app.repository.models.search import SearchModel

import logging
import json

import asyncio
from aiohttp import ClientSession
from sample_collector_app.models.config import ConfigDCloud


class DCloudSearch(Search):
    def __init__(self, config: ConfigDCloud):
        super().__init__(config=config)
        self._api_url = config.api_url
        self._device_id = config.device_id

    def search_by_criteria(self, search: SearchModel, search_callback: SearchCallback = None) -> View:
        raise NotImplemented

    def search_by_criteria_async(self, search: SearchModel, search_callback: SearchCallback = None) -> View:
        raise NotImplemented

    async def search_by_hashes_async(self, file_hashes, limit: int = None, search_callback: SearchCallback = None):
        async with ClientSession(trust_env=True,
                                 connector=aiohttp.TCPConnector(ssl=False,
                                                                limit=1),
                                 ) as session:
            tasks = []
            for file_hash in file_hashes:
                tasks.append(asyncio.ensure_future(
                    self._get_file_info(session, file_hash, search_callback)
                ))

            file_infos = await asyncio.gather(*tasks)

        clean_list = [i for i in file_infos if i]  # check for None values and clean them out

        if limit:
            clean_list = clean_list[:limit]

        return View(clean_list)

    async def _get_file_info(self, session: ClientSession, file_hash, search_callback: SearchCallback = None):

        if search_callback:
            search_callback.search_file_start(FileInfoModel(sha256_hash=file_hash))

        headers = {
            'Device': json.dumps({
                'id': self._device_id
            }),
            'Connection': 'keep-alive',
            'Content-Type': 'application/json'
        }
        data = json.dumps({
            'data': {
                '0': file_hash
            }
        })

        try:
            response = await session.post(self._api_url, headers=headers, data=data)

        except (  # these are the cases in which there's something (maybe temporarily) borked with this connection
                # attempting a search... however, issue may not affect the rest of the searches, so, don't fail.
                UnicodeDecodeError,
                asyncio.TimeoutError,
                aiohttp.ClientOSError,
                aiohttp.ClientResponseError,
                aiohttp.ServerDisconnectedError,
        ) as e:
            logging.warning(f'{self._api_url} has failed. Error {str(e)}')
            return None

        json_response = await response.json()

        try:
            if json_response['status'] != 'ok':
                logging.warning(f'Response status was non-200: {response.status}')
                return None
            info = json_response['data']['0']
            file_info = FileInfoModel(sha256_hash=file_hash, dcloud_desc=str(DCloudEnum(info)), dcloud_verdict=info)
        except KeyError:
            logging.debug(f'{file_hash} not found in dcloud.')
            file_info = FileInfoModel(sha256_hash=file_hash,
                                      dcloud_desc=str(DCloudEnum.NOT_IN_DCLOUD),
                                      dcloud_verdict=DCloudEnum.NOT_IN_DCLOUD)

        if search_callback:
            search_callback.search_file_end(file_info)

        return file_info
