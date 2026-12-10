"""
Sample sets: a named, saved collection of samples built up from one or more searches and vetted against DSX/A.
A set holds the result rows (FileInfoModel fields plus the DSX/A verdict) and the search models used to build it.

Sets are stored as one JSON file each under SAMPLE_SETS_DIR, relative to the working directory (the repo root for the
webapp, ~/Library/Application Support/SE Tools for the desktop app).
"""
import datetime
import pathlib
import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from sample_collector_app.models.file_info import FileInfoModel

SAMPLE_SETS_DIR = pathlib.Path('sample_sets')


class SampleModel(FileInfoModel):
    dsxa: dict | None = None  # latest DSX/A result for this sample, as produced by sample_collector_app.webapps.dsxa_scan
    local_path: str | None = None  # set for samples imported from local files (sample_collector_app.webapps.local_samples)
    dianna: dict | None = None  # latest DIANNA analysis state for this sample, as produced by sample_collector_app.webapps.dianna


class SearchRecordModel(BaseModel):
    search: dict                     # the SearchModel request as sent to /search or /fetch
    searched_at: datetime.datetime
    found: int = 0                   # rows the search returned
    added: int = 0                   # rows that were new to the set


class SampleSetModel(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    created: datetime.datetime | None = None
    updated: datetime.datetime | None = None
    searches: list[SearchRecordModel] = []
    samples: list[SampleModel] = []


class SampleSetSummaryModel(BaseModel):
    name: str
    updated: datetime.datetime | None = None
    sample_count: int
    search_count: int
    verdict_counts: dict[str, int]


def _set_path(name: str) -> pathlib.Path:
    # names become file names, so keep them to a safe character set and inside SAMPLE_SETS_DIR
    slug = re.sub(r'[^A-Za-z0-9 ._-]', '_', name).strip().strip('.')
    if not slug:
        raise HTTPException(status_code=400, detail=f'Invalid sample set name: {name!r}')
    return SAMPLE_SETS_DIR / f'{slug}.json'


def _read_set(path: pathlib.Path) -> SampleSetModel:
    return SampleSetModel.model_validate_json(path.read_text())


def _summary(sample_set: SampleSetModel) -> SampleSetSummaryModel:
    counts: dict[str, int] = {}
    for sample in sample_set.samples:
        category = (sample.dsxa or {}).get('category', 'unscanned')
        counts[category] = counts.get(category, 0) + 1
    return SampleSetSummaryModel(name=sample_set.name, updated=sample_set.updated,
                                 sample_count=len(sample_set.samples), search_count=len(sample_set.searches),
                                 verdict_counts=counts)


router = APIRouter(prefix='/sample_sets', tags=['Sample Sets'])


@router.get('', description='List saved sample sets, most recently updated first.')
def list_sample_sets() -> list[SampleSetSummaryModel]:
    if not SAMPLE_SETS_DIR.is_dir():
        return []
    summaries = []
    for path in SAMPLE_SETS_DIR.glob('*.json'):
        try:
            summaries.append(_summary(_read_set(path)))
        except Exception:
            continue  # skip unreadable files rather than failing the whole listing
    epoch = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    return sorted(summaries, key=lambda s: s.updated or epoch, reverse=True)


@router.get('/{name}', description='Get a saved sample set.')
def get_sample_set(name: str) -> SampleSetModel:
    path = _set_path(name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f'Sample set not found: {name}')
    return _read_set(path)


@router.put('/{name}', description='Save (create or replace) a sample set.')
def put_sample_set(name: str, sample_set: SampleSetModel) -> SampleSetSummaryModel:
    path = _set_path(name)
    now = datetime.datetime.now(datetime.timezone.utc)
    sample_set.name = name
    sample_set.created = sample_set.created or now
    sample_set.updated = now
    SAMPLE_SETS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix('.json.tmp')
    tmp_path.write_text(sample_set.model_dump_json(indent=2))
    tmp_path.replace(path)  # atomic, so a failed write never leaves a truncated set
    return _summary(sample_set)


@router.delete('/{name}', description='Delete a saved sample set.')
def delete_sample_set(name: str):
    path = _set_path(name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f'Sample set not found: {name}')
    path.unlink()
    return {'status': 'success', 'name': name}
