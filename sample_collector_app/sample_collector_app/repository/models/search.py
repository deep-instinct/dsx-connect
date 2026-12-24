"""Sample Collector metadata schemas, retained from the SEScripts repository clients."""
from datetime import datetime

from pydantic import BaseModel
from typing import Union

from sample_collector_app.models.config import ConfigRepositoryEnum
from enum import Enum


class FileTypeEnum(str, Enum):
    peexe = 'peexe'
    pedll = 'pedll'
    word = 'word'
    excel = 'excel'
    pdf = 'pdf'
    macho = 'macho'
    elf = 'elf'
    zip = 'zip'
    javascript = 'javascript'
    powershell = 'powershell'
    unknown = 'unknown'


class FirstSeenTypeEnum(str, Enum):
    newest = 'newest'
    days_ago = 'days ago'
    date = 'date'


class QuantifierEnum(str, Enum):
    exact = ''
    minus = '-'
    plus = '+'


class PositiveModel(BaseModel):
    positive: int
    quantifier: QuantifierEnum


class ByteSizeSuffixEnum(str, Enum):
    byte = ''
    kilo = 'kb'
    mega = 'mb'
    giga = 'gb'


class FileSizeModel(BaseModel):
    size: int
    byte_size_suffix: ByteSizeSuffixEnum
    quantifier: QuantifierEnum


# ------------------------------------------------------------
# First seen modeling
class FirstSeenNewestModel(BaseModel):
    """

    days_ago_lower_bound: a hint to the search from the newest date back until this lower bound is reached, or
    the search limit
    """
    days_ago_lower_bound: int = 365


class AbsDateModel(BaseModel):
    date: datetime
    quantifier: QuantifierEnum


class FirstSeenAbsDateModel(BaseModel):
    """

    Class: AbsDateCriteriaModel

    Model representing a criteria for filtering searches based on first_seen with absolute datatimes. This modal represents an AND intersection of one or more AbsDateModels.

    Attributes:
        criteria (list[AbsDateModel]): A list of AbsDateModels representing the individual criteria for filtering the search based on first_seen with absolute datetimes.

    Model representing a criteria for filtering searches based on first_seen with absolute datatimes.  This modal
    represents an AND intersection of one or more AbsDateModels, so for example:
    search_dates = AbsDateCriteriaModel(criteria=[AbsDateModel(Date(<present date>), QuantifierEnum.minus), AbsDateModel(Date(<present date - 5>), QuantifierEnum.plus)])

    ...will result in the search where (first seen is <present date> -) AND (first seen is <present date - 5 days> +)

    """
    abs_date_models: list[AbsDateModel]


class DaysAgoModel(BaseModel):
    days_ago: int
    quantifier: QuantifierEnum


class FirstSeenDaysAgoModel(BaseModel):
    """
    Model representing a criteria for filtering searches based on first_seen days ago.

    Attributes:
        days_ago_models (list[DaysAgoModel]): A list of DaysAgoModel objects representing the range of days ago.

    Example:
        search_days = FirstSeenDaysAgoModel(
            days_ago_models=[
                DaysAgoModel(1, QuantifierEnum.minus),
                DaysAgoModel(5, QuantifierEnum.plus)
            ]
        )
        ...
        # This will result in the search where (first seen is 1 day ago -) AND (first seen is 5 days ago +)
    """
    days_ago_models: list[DaysAgoModel]


# First seen modeling
# ------------------------------------------------------------

class SearchModel(BaseModel):
    search_id: str | None = None  # optional
    repositories: list[ConfigRepositoryEnum] = [ConfigRepositoryEnum.VIRUS_TOTAL3]
    search_limit: int
    first_seen_model: Union[FirstSeenDaysAgoModel, FirstSeenAbsDateModel, FirstSeenNewestModel, None] = None
    file_type: FileTypeEnum
    positive_models: list[PositiveModel] = []  # optional, but start with an empty list and not None
    file_size_models: list[FileSizeModel] = []  # optional, but start with an empty list and not None
    tags: list[str] = []  # optional
