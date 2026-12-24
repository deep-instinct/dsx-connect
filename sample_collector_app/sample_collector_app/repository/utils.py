import sample_collector_app.repository
from sample_collector_app.utils import date_ops
from sample_collector_app.utils.date_ops import parse_date_string

import logging
from sample_collector_app.repository.view import View
from sample_collector_app.repository.models.search import SearchModel, FileTypeEnum, QuantifierEnum, \
    DaysAgoModel, FileSizeModel, PositiveModel, AbsDateModel, FirstSeenNewestModel, FirstSeenAbsDateModel, FirstSeenDaysAgoModel
import re


def vt_query_to_search_model(query: str, limit: int) -> SearchModel:
    """
    Takes a search in the format used by Virus Total and extracts and populates a SearchModel.
    Acceptable queries are limited to:
    fs|first_seen:<days ago|date>+|- type:<file type> p|positives:<number>+/- file_sizes:<number>m|M|mb|MB|k|K|kb|KB|b|B)+/- tags:<some tags>

    ... and no conditionals such as fs:15d+ AND fs:30d-.

    For more finer grained searches, construct a SearchModel directly
    Args:
        query: a VirusTotal query
        limit: limits the number of results returned from a search

    Returns: a SearchModel

    """
    # file type ------------------------------------------------
    file_type_args = re.search(r'type:(\S*)', query)
    if file_type_args:
        file_type = file_type_args.group(1)
        if file_type in ('pe', 'exe', 'peexe', 'dll'):
            file_type = FileTypeEnum.peexe
        elif file_type in ('pdf',):
            file_type = FileTypeEnum.pdf
        elif file_type in ('doc', 'docx'):
            file_type = FileTypeEnum.word
        elif file_type in ('xls', 'xlsx'):
            file_type = FileTypeEnum.excel
        elif file_type in ('macho',):
            file_type = FileTypeEnum.macho
        elif file_type in ('js', 'javascript'):
            file_type = FileTypeEnum.javascript
        elif file_type in ('ps', 'ps1', 'powershell'):
            file_type = FileTypeEnum.powershell
    else:
        raise AttributeError(f'Required criteria [type:<file type>] not in {query}')

    # create a basic SearchModel with the two required elements we need
    search_model = SearchModel(file_type=file_type,
                               search_limit=limit)

    # first seen ------------------------------------------------
    first_seen_matches = re.findall(r'(fs|first_seen):(\S*)', query)
    if not first_seen_matches:
        logging.warning(f'Criteria [fs|first_seen:<first seen>] not in {query}, SearchModel will default to \'newest\'')
    else:
        for _, first_seen_arg in first_seen_matches:

            fs_days_ago = re.search(r'(\d{1,2})(d)(\+|\-)', first_seen_arg)
            if fs_days_ago:
                days_ago = fs_days_ago.group(1)
                first_seen_quantifier = fs_days_ago.group(3)
                dam = DaysAgoModel(days_ago=days_ago, quantifier=first_seen_quantifier)
                if not search_model.first_seen_model:
                    search_model.first_seen_model = FirstSeenDaysAgoModel(days_ago_models=[dam])
                elif isinstance(search_model.first_seen_model, FirstSeenDaysAgoModel):
                    search_model.first_seen_model.days_ago_models.append(dam)
                else:
                    raise NotImplementedError(f'Mixed first seen model types not supported.  '
                                              f'Expected {type(search_model.first_seen_model)}, but got: '
                                              f'FirstSeenDaysAgoModel ')
                continue

            fs_date = re.search(r'((\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01]))(\+|\-)', first_seen_arg)
            if fs_date:
                date_str = fs_date.group(1)
                date = parse_date_string(date_str)
                first_seen_quantifier = fs_date.group(5)

                adm = AbsDateModel(date=date, quantifier=first_seen_quantifier)
                if not search_model.first_seen_model:
                    search_model.first_seen_model = FirstSeenAbsDateModel(abs_date_models=[adm])
                elif isinstance(search_model.first_seen_model, FirstSeenAbsDateModel):
                    search_model.first_seen_model.abs_date_models.append(adm)
                else:
                    raise NotImplementedError(f'Mixed first seen model types not supported.  '
                                              f'Expected {type(search_model.first_seen_model)}, but got: '
                                              f'FirstSeenAbsDateModel ')
                continue

            fs_newest = re.search('newest', first_seen_arg)
            if fs_newest:
                search_model.first_seen_model = FirstSeenNewestModel()

    # positives ------------------------------------------------
    positive_matches = re.findall(r'(p|positives):(\d{1,2})(\+|\-|)', query)
    if positive_matches:
        for _, value, quantifier in positive_matches:
            search_model.positive_models.append(PositiveModel(positive=value, quantifier=quantifier))

    # file_sizes ------------------------------------------------
    size_matches = re.findall(r'(size):([0-9]+)(g|G|gb|GB|m|M|mb|MB|k|K|kb|KB|b|B)(\+|\-)', query)
    if size_matches:
        for _, value, suffix, quantifier in size_matches:
            search_model.file_size_models.append(FileSizeModel(size=value, byte_size_suffix=suffix, quantifier=quantifier))

    # tags ------------------------------------------------
    tag_matches = re.findall(r'(tag):(\S*)', query)
    if tag_matches:
        for _, value in tag_matches:
            search_model.tags.append(value)

    return search_model


def searchmodel_size_to_bytes(size: FileSizeModel) -> int:
    if size.byte_size_suffix in ('b', 'B'):
        return size.size
    elif size.byte_size_suffix in ('k', 'K', 'kb', 'KB'):
        return size.size * 1024
    elif size.byte_size_suffix in ('m', 'M', 'mb', 'MB'):
        return size.size * 1024 * 1024
    elif size.byte_size_suffix in ('g', 'G', 'gb', 'GB'):
        return size.size * 1024 * 1024 * 1024


def apply_filters(search: SearchModel, view: View) -> View:
    # now that we have file info to work with, filter it based on criteria
    # its possible that Views should be SearchModel aware or that this filtering code is moved to a helper function
    # that takes a SearchModel and View and applies all filters.
    # elif isinstance(first_seen, NewestCriteriaModel)
    # :
    if isinstance(search.first_seen_model, FirstSeenDaysAgoModel):
        for days_ago_model in search.first_seen_model.days_ago_models:
            abs_date = date_ops.relative_to_absolute(days_ago_model.days_ago)
            view.filter_on_first_seen(start_date=abs_date,
                                      on_or_newer=(True if days_ago_model.quantifier == QuantifierEnum.plus else False))
    elif isinstance(search.first_seen_model, FirstSeenAbsDateModel):
        for abs_date_model in search.first_seen_model.abs_date_models:
            view.filter_on_first_seen(start_date=abs_date_model.date,
                                      on_or_newer=(True if abs_date_model.quantifier == QuantifierEnum.plus else False))

    for file_size in search.file_size_models:
        bytes = sample_collector_app.repository.utils.searchmodel_size_to_bytes(size=file_size)
        view.filter_on_file_size(byte_size=bytes,
                                 less_than_or_equal=(True if file_size.quantifier == QuantifierEnum.minus else False))

    return view
