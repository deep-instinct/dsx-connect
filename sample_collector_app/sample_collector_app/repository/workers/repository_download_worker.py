import pathlib
from typing import List, Tuple, Dict
from pydantic_settings import BaseSettings

from sample_collector_app.models.config import ConfigRepositoryService, ConfigRepositoryEnum
from sample_collector_app.models.file_info import FileNameFormatEnum, FileInfoModel
from sample_collector_app.repository import factory
from sample_collector_app.repository.downloader import FileDownloadHandler, EncryptedZipDownloadHandler, DownloadCallback, MemoryDownloadHandler

class RepositoryDownloadWorker:
    def __init__(self, repository_id: ConfigRepositoryEnum, repository_config: ConfigRepositoryService):
        self._repository_config = repository_config
        self._repository_id = repository_id
        self._source = None

    async def download_files_async(self,
                                   file_infos: List[FileInfoModel],
                                   download_folder: pathlib.Path = pathlib.Path.cwd(),
                                   filename_format: str = FileNameFormatEnum.file_hash.value,
                                   download_progress: DownloadCallback = None) -> List[FileInfoModel]:
        fdh = FileDownloadHandler(download_folder=download_folder,
                                  download_callback=download_progress,
                                  filename_format=filename_format)
        downloader = factory.create_downloader_by_id(repository_id=self._repository_id,
                                                     config=self._repository_config,
                                                     download_handler=fdh)
        return await downloader.download_files_async(file_infos=file_infos)

    async def download_files_in_memory_async(self,
                                             file_infos: List[FileInfoModel],
                                             download_progress: DownloadCallback = None) -> List[FileInfoModel]:
        fdh = MemoryDownloadHandler(download_callback=download_progress)
        downloader = factory.create_downloader_by_id(repository_id=self._repository_id,
                                                     config=self._repository_config,
                                                     download_handler=fdh)
        return await downloader.download_files_async(file_infos=file_infos)

    async def download_files_encrypted_archive_async(self,
                                                     file_infos: List[FileInfoModel],
                                                     download_folder: pathlib.Path = pathlib.Path.cwd(),
                                                     archive_name: str = 'samples.zip',
                                                     filename_format: str = FileNameFormatEnum.file_hash.value,
                                                     password: bytes = b'infected',
                                                     download_progress: DownloadCallback = None) -> List[FileInfoModel]:
        fdh = EncryptedZipDownloadHandler(download_folder=download_folder,
                                          archive_name=archive_name,
                                          download_callback=download_progress,
                                          filename_format=filename_format,
                                          password=password)
        downloader = factory.create_downloader_by_id(repository_id=self._repository_id,
                                                     config=self._repository_config,
                                                     download_handler=fdh)
        return await downloader.download_files_async(file_infos=file_infos)