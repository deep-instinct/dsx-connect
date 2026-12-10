"""
Local samples: import files already on disk into a sample set (SHA256 computed here), and read or copy them when the
set is scanned or downloaded. Rows for local files carry local_path instead of coming from a sample_collector_app.repository.

Local paths are on the machine running SE Tools, so these operations are only allowed for requests from that machine:
otherwise a remote browser could import, say, /etc and download it as a ZIP.
"""
import asyncio
import hashlib
import pathlib
import shutil
from typing import AsyncIterator

from fastapi import HTTPException, Request

from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.repository.downloader import FileDownloadHandler

HASH_CHUNK_SIZE = 1024 * 1024
LOCAL_CLIENT_HOSTS = {'127.0.0.1', '::1'}


def require_local_client(request: Request):
    host = request.client.host if request.client else None
    if host not in LOCAL_CLIENT_HOSTS:
        raise HTTPException(status_code=403,
                            detail='Local files can only be used from the machine running SE Tools.')


def is_local(file_info: FileInfoModel) -> bool:
    return bool(getattr(file_info, 'local_path', None))


def _list_files(paths: list[pathlib.Path], recursive: bool) -> list[pathlib.Path]:
    """Regular files under the given files/folders, skipping hidden files such as .DS_Store."""
    files = []
    for path in paths:
        if path.is_file():
            files.append(path)
            continue
        candidates = path.rglob('*') if recursive else path.glob('*')
        files.extend(p for p in candidates
                     if p.is_file() and not any(part.startswith('.') for part in p.relative_to(path).parts))
    return sorted(set(files))


def _hash_file(path: pathlib.Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open('rb') as f:
        while chunk := f.read(HASH_CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _row(path: pathlib.Path, sha256_hash: str, size: int) -> dict:
    return {
        'sha256_hash': sha256_hash,
        'file_name': path.stem,
        'file_ext': path.suffix.lstrip('.') or None,
        'file_size': size,
        'local_path': str(path),
    }


async def import_files(paths: list[pathlib.Path], recursive: bool = True, concurrency: int = 8) -> AsyncIterator[dict]:
    """
    Yields {'type': 'start', 'total': n}, then one {'type': 'file', 'row': {...}} or {'type': 'error', ...} per file
    as its SHA256 completes. Hashing runs in worker threads, `concurrency` files at a time.
    """
    files = await asyncio.to_thread(_list_files, [p.expanduser().resolve() for p in paths], recursive)
    yield {'type': 'start', 'total': len(files)}

    semaphore = asyncio.Semaphore(concurrency)

    async def hash_one(path: pathlib.Path) -> dict:
        async with semaphore:
            try:
                sha256_hash, size = await asyncio.to_thread(_hash_file, path)
                return {'type': 'file', 'row': _row(path, sha256_hash, size)}
            except OSError as ex:
                return {'type': 'error', 'path': str(path), 'error': str(ex)}

    for completed in asyncio.as_completed([hash_one(f) for f in files]):
        yield await completed


async def read_local(file_info: FileInfoModel) -> bytes:
    return await asyncio.to_thread(pathlib.Path(file_info.local_path).read_bytes)


def copy_local(file_infos: list[FileInfoModel], download_folder: pathlib.Path, filename_format: str) -> list[FileInfoModel]:
    """
    Copies local samples into download_folder, named exactly like repository downloads (format, sanitize, _n suffix
    on collisions). Returns the file infos that were copied; missing/unreadable files are skipped.
    """
    handler = FileDownloadHandler(download_folder=download_folder, download_callback=None,
                                  filename_format=filename_format)
    download_folder.mkdir(parents=True, exist_ok=True)
    copied = []
    for file_info in file_infos:
        name = handler._sanitize_filename(handler._format_filename(file_info)) or file_info.sha256_hash
        try:
            shutil.copyfile(file_info.local_path, handler._check_file_name(download_folder / name))
        except OSError:
            continue
        copied.append(file_info)
    return copied
