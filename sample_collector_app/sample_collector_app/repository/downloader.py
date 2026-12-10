import asyncio
import io
import logging
import pathlib
import re
import unicodedata

from abc import ABC, abstractmethod
from typing import List, Tuple, Dict

from pydantic import BaseConfig
import aiofiles
from aiohttp.streams import StreamReader
from aiohttp import ClientSession, ClientTimeout, ClientResponseError

import sample_collector_app.utils
from sample_collector_app.repository import const
from sample_collector_app.repository.view import View
from sample_collector_app.models.file_info import FileInfoModel, FileNameFormatEnum
from sample_collector_app.utils.async_ops import run_async
from sample_collector_app.utils.file_ops import write_encrypted_zip


class DownloadCallback:
    """
    The `DownloadCallback` class is responsible for providing callbacks during the download process.
    It provides methods to notify the start and end of individual file downloads.  Given that Download
    Handler methods are asynchronous, as well as the methods invoking the handlers, DownloadCallback
    subclasses provide an asynchronous means for notify start and completion of a file download.

    Simply create a class that inherits this class and override the methods of interest.  Instances of
    DownloadCallback are passed to a DownloadHandler subclass, which invokes DownloadCallback methods.
    """

    def __init__(self):
        pass

    async def download_file_start_async(self, file_info: FileInfoModel):
        pass

    async def download_file_end_async(self, file_info: FileInfoModel):
        pass

    async def download_file_failed(self, file_info: FileInfoModel, error: str):
        pass

    def done(self):
        pass


class DownloadHandler(ABC):
    """
    This is the base class for handling downloads of files from a malware sample_collector_app.repository.  It controls the where file_paths
    will be downloaded to - i.e., as a file on disk, or an encrypted zipfile, or memory, and retains information on file download
    location.  It also notifies listeners of the status of the entire download lifecycle, including start and end of each
    individual file using a callback class.

    DownLoadHandlers aren't utilized directly, but passed to a Downloader
    """

    def __init__(self, download_callback: DownloadCallback = None):
        self._download_callback = download_callback

    # @abstractmethod
    # async def download_http_stream_async(self, aiohttp_response_content: StreamReader, file_info: FileInfoModel):
    #     """
    #     Given an aiohttp response, write content of requested download to disk
    #     Args:
    #         file_info: a file_info dict
    #         aiohttp_response_content: aiohttp.streams.StreamReader object
    #
    #     Returns:
    #
    #     """

    async def handle_download_async(self,
                                    stream_reader: StreamReader,
                                    file_info: FileInfoModel) -> FileInfoModel:
        if self._download_callback:
            await self._download_callback.download_file_start_async(file_info)
        result = await self._handle_download_async_impl(stream_reader, file_info)
        if self._download_callback:
            await self._download_callback.download_file_end_async(file_info)
        return result

    async def handle_download_failed_async(self, file_info: FileInfoModel, failure_reason: str):
        if self._download_callback:
            await self._download_callback.download_file_failed(file_info, failure_reason)

    @abstractmethod
    async def _handle_download_async_impl(self,
                                          stream_reader: StreamReader,
                                          file_info: FileInfoModel) -> FileInfoModel:
        pass


class MemoryFileCache:
    """
    MemoryFileCache

    A class representing an in-memory file cache.

    Attributes:
        __instance (MemoryFileCache): The singleton instance of the MemoryFileCache class.
        __cache (dict): A dictionary to store the cached files.

    Usage:
        # Create an instance of MemoryFileCache (if it doesn't already exist)
        cache = MemoryFileCache()

        # Set a value in the cache
        cache.set('file1', file1_data)

        # Retrieve a value from the cache
        file1 = cache.get('file1')

        # Retrieve and remove a value from the cache
        file1 = cache.pop('file1')
    """
    __instance = None

    def __new__(cls, *args, **kwargs):
        # Check if an instance already exists
        if MemoryFileCache.__instance is None:
            # If it doesn't, create one and assign it to the class variable
            MemoryFileCache.__instance = super(MemoryFileCache, cls).__new__(cls)
            # Initialize a dictionary to use as our cache storage
            MemoryFileCache.__instance.__cache = {}
        return MemoryFileCache.__instance

    def __iter__(self):
        self.keys_iter = iter(self.__cache.keys())
        return self

    def __next__(self):
        try:
            key = next(self.keys_iter)
            return key, self.__cache[key]
        except StopIteration:
            # When there are no more items to iterate
            raise StopIteration

    def __getitem__(self, key):
        return self.get(key)

    def get(self, key):
        # Retrieve a value from the cache using a key
        return self.__cache.get(key)

    def pop(self, key):
        # Retrieve a value from the cache using a key
        try:
            return self.__cache.pop(key)
        except KeyError:
            logging.warning(f'File was not found with key: {key}')
            return None

    def set(self, key, value):
        # Set a value in the cache using a key
        self.__cache[key] = value


class MemoryDownloadHandler(DownloadHandler):
    """
    Class: MemoryDownloadHandler

    This class is responsible for handling download operations and storing downloaded files in memory.
    > NOTE: downloaded files are stored in memory and currently there isn't a mechanism to store files off onto
    temporary store.  As such, an instance of this class and a large download can consume a lot of memory.
    The proper use of this class is that once a file is downloaded, users will be notified via a DownloadCallback,
    and the file should then be 'used' and removed from this memory store, via the pop_cached_file method.

    Attributes:
    - download_callback (DownloadCallback): The callback function to execute when a download is complete.
    - cached_files (dict): Dictionary to store downloaded files in memory.

    Methods:
    - __init__(self, download_callback: DownloadCallback): Initializes a new instance of the MemoryDownloadHandler class.
    - pop_cached_file(self, key: str) -> bytes: Removes and returns the file associated with the given key from the cached_files dictionary.
    - _handle_download_async_impl(self, stream_reader: StreamReader, file_info: FileInfoModel) -> FileInfoModel: Handles the download process asynchronously and stores the downloaded file in the cached_files dictionary.

    Example usage:
    ```python
    download_handler = MemoryDownloadHandler(download_callback=my_callback)

    # Pop a cached file
    file_bytes = download_handler.pop_cached_file(sha256_hash)
    ```
    """

    def __init__(self, download_callback: DownloadCallback):
        super().__init__(download_callback=download_callback)
        self._cached_files = MemoryFileCache()

    def pop_cached_file(self, key: str) -> bytes:
        """
        Helper method for popping a file off the in-memory file cache.  The same can be accomplished via
        MemoryFileCache().pop(key) as MemoryFileCache is a Singleton
        @param key: The key of the cached file to be popped from the _cached_files dictionary.
        @return: The popped value (bytes) from the _cached_files dictionary.

        """
        return self._cached_files.pop(key)

    async def _handle_download_async_impl(self,
                                          stream_reader: StreamReader,
                                          file_info: FileInfoModel) -> FileInfoModel:
        in_memory_file = io.BytesIO()
        async for chunk in stream_reader.iter_any():
            in_memory_file.write(chunk)

        in_memory_file.seek(0)
        self._cached_files.set(file_info.sha256_hash, in_memory_file.getvalue())

        return file_info


class BaseFileDownloadHandler(DownloadHandler, ABC):
    """

    BaseFileDownloadHandler

    An abstract class that handles file downloads and provides methods for formatting filenames.  Subclasses should
    implement specific use cases, such as downloading a collection of files to location (ex: a local or
    remote filesystem), or bundled as an encrypted zipfile.

    Attributes:
        _download_name (str): The name of the file to be downloaded.
        _filename_format (str): The format of the filename.

    Methods:
        format_filename(file_info: FileInfoModel) -> str:
            Formats the filename based on the filename_format attribute.

        _handle_download_async_impl(stream_reader: StreamReader, file_info: FileInfoModel) -> FileInfoModel:
            An abstract async method to handle the download asynchronously.

    Note:
        This class should not be used directly as it is an abstract class and needs to be subclassed.

    """

    def __init__(self,
                 download_folder: pathlib.Path = pathlib.Path.cwd(),
                 filename_format: str = FileNameFormatEnum.file_hash.value,
                 download_callback: DownloadCallback = None):
        super().__init__(download_callback=download_callback)
        self._download_folder = download_folder
        self._filename_format = filename_format

    def _format_filename(self, file_info: FileInfoModel):
        """
        Formats the filename based on the filename_format supplied in the constructor of this class
        Args:
            file_info: a file_info dict

        Returns:

        """
        return sample_collector_app.utils.file_ops.format_filename(filename_format=self._filename_format, file_info=file_info)


class FileDownloadHandler(BaseFileDownloadHandler):
    def __init__(self,
                 download_folder: pathlib.Path = pathlib.Path.cwd(),
                 filename_format=FileNameFormatEnum.file_hash.value,
                 download_callback: DownloadCallback = None):
        super().__init__(download_folder=download_folder,
                         filename_format=filename_format,
                         download_callback=download_callback)
        pathlib.Path(self._download_folder).mkdir(parents=True, exist_ok=True)

    def _sanitize_filename(self, filename: str) -> str:
        """
        Sanitize the filename to remove illegal characters and byte sequences.

        Args:
            filename (str): The original filename.

        Returns:
            str: The sanitized filename.
        """
        # Normalize the filename to NFKD form
        filename = unicodedata.normalize('NFKD', filename)

        # Replace illegal characters with '_'
        # Illegal characters include those forbidden by Windows and other filesystems
        sanitized = re.sub(r'[<>:"/\\|?*\x00-\x1F]', '_', filename)

        # Remove control characters and leading/trailing whitespace
        sanitized = ''.join(c for c in sanitized if c.isprintable()).strip()

        max_length = 255
        if len(sanitized) > max_length:
            sanitized = sanitized[:max_length - 3] + '...'

        return sanitized

    def _check_file_name(self, file_name: pathlib.Path) -> pathlib.Path:
        original_file_name = str(file_name)
        i = 1
        while file_name.exists():
            file_name = pathlib.Path(str(original_file_name) + f'_{i}')
            i += 1
        return file_name

    async def _handle_download_async_impl(self,
                                          stream_reader: StreamReader,
                                          file_info: FileInfoModel) -> FileInfoModel:
        file_name = self._format_filename(file_info)

        # Sanitize the file name
        file_name = self._sanitize_filename(file_name)

        if not file_name:
            file_name = file_info.sha256_hash

        full_name = pathlib.Path(self._download_folder, file_name)
        full_name = self._check_file_name(full_name)
        async with aiofiles.open(full_name, 'wb') as fd:
            async for data in stream_reader.iter_any():
                await fd.write(data)

        return file_info


class EncryptedZipDownloadHandler(BaseFileDownloadHandler):
    def __init__(self,
                 download_folder: pathlib.Path = pathlib.Path.cwd(),
                 archive_name: str = 'samples.zip',
                 filename_format: str = FileNameFormatEnum.file_hash.value,
                 download_callback=None,
                 password=b'infected'):
        super().__init__(download_folder=download_folder,
                         filename_format=filename_format,
                         download_callback=download_callback)
        self._archive_name = archive_name
        self._password = password

    async def _handle_download_async_impl(self, stream_reader: StreamReader, file_info: FileInfoModel) -> FileInfoModel:
        file_name = self._format_filename(file_info)

        # this method of asynchronously reading in a file in its entirety, and then adding to the zipfile
        # may seem inefficient, as ideally it would be nice to read chunks from the stream, and then write
        # encrypted chunks to the zipfile.  Unfortunately pyzipper doesn't play well with async operations,
        # so for now we must read the entire file into memory before zipping.
        # To ensure memory is free once the file is downloaded and zipped, we use BytesIO and close it once
        # done instead of waiting for garbage collection
        in_memory_file = io.BytesIO()
        try:
            async for chunk in stream_reader.iter_any():
                in_memory_file.write(chunk)

            in_memory_file.seek(0)  # reset the file pointer to the start of the file
            write_encrypted_zip(zipfile_name=self._download_folder / pathlib.Path(self._archive_name),
                                file_name=file_name,
                                file_content=in_memory_file,
                                password=self._password)
        finally:
            in_memory_file.close()  # frees up memory immediately
        return file_info


class Downloader(ABC):
    def __init__(self, config: BaseConfig, download_handler: DownloadHandler, failure_threshold: int = 50):
        self._config = config
        self._download_handler = download_handler
        self._session = None
        self._failure_threshold = failure_threshold  # Stop after this many consecutive failures
        self._consecutive_failures = 0  # Track consecutive failures
        self._threshold_reached = False  # Flag to prevent duplicate threshold messages

    def get_session(self):
        """Default session creation, can be overridden by subclasses."""
        if not self._session:
            self._session = ClientSession(trust_env=True, timeout=ClientTimeout(total=60))  # 60-second timeout
        return self._session

    async def refresh_session(self):
        """Close and recreate the ClientSession."""
        if self._session:
            await self._session.close()
        self._session = None
        return self.get_session()

    def download_files(self, file_infos: List[FileInfoModel], download_folder: pathlib.Path = None,
                       filename_format: str = None, download_progress: DownloadCallback = None) -> List[FileInfoModel]:
        return run_async(self.download_files_async(file_infos, download_folder, filename_format, download_progress))

    def download_files_in_view(self, view: View, download_folder: pathlib.Path = None, filename_format: str = None,
                               download_progress: DownloadCallback = None) -> List[FileInfoModel]:
        file_infos = view.file_infos()
        return self.download_files(file_infos, download_folder, filename_format, download_progress)

    def download_hashes(self, hashes: List[str], download_folder: pathlib.Path = None, filename_format: str = None,
                        download_progress: DownloadCallback = None) -> List[FileInfoModel]:
        file_infos = [FileInfoModel(sha256_hash=file_hash) for file_hash in hashes]
        return self.download_files(file_infos, download_folder, filename_format, download_progress)

    @abstractmethod
    async def download_file_async(self, session: ClientSession, file_info: FileInfoModel) -> FileInfoModel:
        """
        Downloads the file with the given match to the file_info from a sample_collector_app.repository.

        Implemented in concrete classes file downloading specific to the repository being queried and any pre- and
        post-processing that needs to occur.

        File will be downloaded to location specified by the DownloadHandler passed in the initialization of this class

        Args:
            session: aiohttp ClientSession
            file_info: a file_info

        Returns: the file_hash if the download succeeded

        """
        pass

    async def download_files_async(self, file_infos: list[FileInfoModel]) -> List[FileInfoModel]:
        """
        Asynchronous method.
        Supply a list of file infos and download associated files.
        Args:
            file_infos: a list of FileInfoModels to download
        Returns: a list of successfully downloaded file_paths by hash

        Files will be downloaded to location specified by the DownloadHandler passed in the initialization of this class
        """
        # async with self.get_session():
        #     tasks = []
        #     for file_info in file_infos:
        #         tasks.append(asyncio.ensure_future(
        #             self.download_file_async(self.get_session(), file_info)
        #         ))
        #
        #     results = await asyncio.gather(*tasks)
        #     return results

        session = self.get_session()
        sem = asyncio.Semaphore(const.CONCURRENT_CONNECTIONS_LIMIT)

        async def sem_download(file_info: FileInfoModel) -> FileInfoModel:
            # only this many coros enter at once
            async with sem:
                return await self.download_file_async(session, file_info)

        async with session:
            # schedule all downloads, but they’ll queue on the semaphore
            tasks = [asyncio.create_task(sem_download(fi)) for fi in file_infos]
            results = await asyncio.gather(*tasks)
            return results
