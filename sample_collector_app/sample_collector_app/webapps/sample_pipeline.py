"""
Shared pipeline for actions that need each selected sample's bytes (DSX/A scans, DIANNA uploads): a producer reads
local samples from disk or downloads repository samples into memory (a chunk at a time) into a bounded queue, and
`concurrency` workers each take the next sample as soon as they finish one. Downloads overlap the work, no sample waits
for a slow neighbour, and the queue bound caps how many sample bodies are held in memory.
"""
import asyncio
import logging
from typing import AsyncIterator, Awaitable, Callable

from sample_collector_app.models.config import ConfigRepositoryEnum, ConfigRepositoryService
from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.repository.downloader import MemoryFileCache
from sample_collector_app.repository.workers.repository_download_worker import RepositoryDownloadWorker
from sample_collector_app.webapps.local_samples import is_local, read_local

# handle(file_info, content) -> result; unavailable(file_info, category, description) -> result, where category is
# 'not_found' (no such file / not in the repository) or 'error' (download or pipeline failure)
SampleHandler = Callable[[FileInfoModel, bytes], Awaitable[dict]]
UnavailableHandler = Callable[[FileInfoModel, str, str], dict]


async def process_samples(file_infos: list[FileInfoModel],
                          repository_id: ConfigRepositoryEnum,
                          repository_config: ConfigRepositoryService,
                          handle: SampleHandler,
                          unavailable: UnavailableHandler,
                          concurrency: int = 10) -> AsyncIterator[dict]:
    """Yields exactly one result per file info, in completion order."""
    samples: asyncio.Queue = asyncio.Queue(maxsize=concurrency * 2)
    results: asyncio.Queue = asyncio.Queue()
    download_worker = RepositoryDownloadWorker(repository_id=repository_id, repository_config=repository_config)
    cache = MemoryFileCache()
    handled: set[int] = set()  # indexes of file infos that have been queued or already have a result

    async def report(index: int, result: dict):
        handled.add(index)
        await results.put(result)

    async def queue_sample(index: int, file_info: FileInfoModel, content: bytes):
        handled.add(index)
        await samples.put((file_info, content))

    async def produce():
        try:
            indexed = list(enumerate(file_infos))
            for index, file_info in [(i, fi) for i, fi in indexed if is_local(fi)]:
                try:
                    content = await read_local(file_info)
                except OSError as ex:
                    await report(index, unavailable(file_info, 'not_found',
                                                    f'Local file not readable: {file_info.local_path} ({ex.strerror})'))
                    continue
                await queue_sample(index, file_info, content)

            remote = [(i, fi) for i, fi in indexed if not is_local(fi)]
            for start in range(0, len(remote), concurrency):
                chunk = remote[start:start + concurrency]
                try:
                    downloaded = await download_worker.download_files_in_memory_async(file_infos=[fi for _, fi in chunk])
                    downloaded_hashes = {fi.sha256_hash for fi in downloaded}
                except Exception as ex:
                    logging.warning(f'Download failed for {len(chunk)} sample(s): {ex}')
                    for index, file_info in chunk:
                        await report(index, unavailable(file_info, 'error', f'Download failed: {ex}'))
                    continue
                for index, file_info in chunk:
                    content = cache.pop(file_info.sha256_hash) if file_info.sha256_hash in downloaded_hashes else None
                    if not content:
                        await report(index, unavailable(file_info, 'not_found',
                                                        f'Not available for download from {repository_id.value}'))
                        continue
                    await queue_sample(index, file_info, content)
        except Exception as ex:
            # never leave the consumer waiting for results that will not come
            logging.exception('Sample producer failed')
            for index, file_info in enumerate(file_infos):
                if index not in handled:
                    await report(index, unavailable(file_info, 'error', f'Not processed: {ex}'))
        finally:
            for _ in range(concurrency):
                await samples.put(None)

    async def worker():
        while (item := await samples.get()) is not None:
            await results.put(await handle(*item))

    tasks = [asyncio.create_task(produce())] + [asyncio.create_task(worker()) for _ in range(concurrency)]
    try:
        for _ in range(len(file_infos)):
            yield await results.get()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
