#
# Copyright 2012 Google Inc. All Rights Reserved.
# Revised by DI

"""
This class serves as a helper class to paginate over a given ConfigVT Intelligence search and return matching hashes
"""
import asyncio
import pathlib
import datetime
import re

import urllib.parse

from sample_collector_app.repository.search import Search, SearchCallback
from sample_collector_app.repository.view import View
from sample_collector_app.models.file_info import FileInfoModel, FileNameFormatEnum
from sample_collector_app.repository.models.vendors import VirusTotalVendorNames
from sample_collector_app.repository.models.search import SearchModel, FileTypeEnum, FirstSeenNewestModel, FirstSeenDaysAgoModel, \
    FirstSeenAbsDateModel
from sample_collector_app.models.config import ConfigVT
from aiohttp import ClientSession
import os

API_BASE_URL = 'https://www.virustotal.com/api/v3'


class Error(Exception):
    """Base-class for exceptions in this module."""


class VT3Search(Search):
    def __init__(self, config: ConfigVT):
        super().__init__(config=config)
        self._api_key = config.api_key  # strictly for ease of use..., once we pass config to the base class
        self.BATCH_SEARCH_SIZE = int(os.getenv('BATCH_SEARCH_SIZE', '200'))

    async def search_by_criteria_async(self, search: SearchModel, search_callback: SearchCallback = None) -> View:
        type_clause = f'type:{search.file_type.value} '

        positives_clause = ''
        if search.positive_models:
            for positive_item in search.positive_models:
                if positives_clause:
                    positives_clause += 'AND '
                positives_clause += f'positives:{positive_item.positive}{positive_item.quantifier.value} '

        size_clause = ''
        if search.file_size_models:
            for size_item in search.file_size_models:
                if size_clause:
                    size_clause += 'AND '
                size_clause += f'size:{size_item.size}{size_item.byte_size_suffix.value}{size_item.quantifier.value} '

        query_string = f'{type_clause} {size_clause} {positives_clause} AND NOT tag:corrupt'

        view = None
        if isinstance(search.first_seen_model, FirstSeenNewestModel):
            original_query_string = query_string
            start_days_ago = 0
            end_days_ago = 1
            current_count = 0
            view = None
            while current_count < search.search_limit and end_days_ago < search.first_seen_model.days_ago_lower_bound:
                query_string = f'fs:{start_days_ago}d- AND fs:{end_days_ago}d+ ' + original_query_string

                view_res = await self._search_by_query_async(query_string, search.search_limit - current_count, search_callback=search_callback)
                # the first go around, we will attempt to search on day one, starting at search_limit - 0 (as many
                # as can be retrieved, up to search_limit).  The next iteration, if needed, should be the search limit
                # minus how many we already have.  In other words, return up to as many results are left to complete
                # the search, but no more.
                if view:
                    view.extend(view_res)
                else:
                    view = view_res
                current_count = len(view)

                start_days_ago += 1
                end_days_ago += 1
        else:
            first_seen_clause = ''
            if isinstance(search.first_seen_model, FirstSeenDaysAgoModel):
                for days_ago_model in search.first_seen_model.days_ago_models:
                    if first_seen_clause:
                        first_seen_clause += 'AND '
                    first_seen_clause += f'fs:{days_ago_model.days_ago}d{days_ago_model.quantifier.value}'
            elif isinstance(search.first_seen_model, FirstSeenAbsDateModel):
                for abs_date_model in search.first_seen_model.abs_date_models:
                    if first_seen_clause:
                        first_seen_clause += 'AND '
                    first_seen_clause += f'fs:{abs_date_model.date}d{abs_date_model.quantifier.value}'

            if first_seen_clause:
                query_string = f'{first_seen_clause} {query_string}'
            view = await self._search_by_query_async(query_string, search.search_limit, search_callback=search_callback)

        return view

    async def search_by_hashes_async(self, file_hashes, limit: int = None, search_callback: SearchCallback = None) -> View:
        headers = {'x-apikey': self._api_key}
        async with ClientSession(headers=headers, trust_env=True) as session:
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

    async def _search_by_query_async(self, vt_query, limit, search_callback: SearchCallback = None) -> View:
        """
        Args:
            vt_query: A virus total search query
            limit: maximum number of file hashes to return

        Returns: a VTView of retrieved hashes matching search
        """

        # iterations = limit // 300  # virus total limits the number of results to 300, so if we are asking for more,
        # remainder = limit % 300  # then we'll need to perform 2 or more iterations
        # for i in range(0, iterations + 1):
        # if i == iterations:
        #     count = remainder
        # elif iterations > 0:
        #     count = 300
        headers = {'x-apikey': self._api_key}
        async with ClientSession(headers=headers, trust_env=True) as session:
            vt_query = urllib.parse.quote(vt_query)

            # It may seem like wasted time to only ask for descriptors and not all the file information in this query.
            # However, for large queries there is a significant time difference, when asking for all file information
            # during a search, or just the descriptors. For example, searches for 300 file_paths can take 9+ seconds when
            # retrieving all info, whereas asking for just the descriptors (basically the file
            # hashes) takes a second.  Once this query is complete, asynchronous requests can be made for each
            # individual file's information.  While at first this may seem counter-intuitive, 300 (from our example)
            # concurrent asynchronous requests is still more than twice as fast asking for a bulk request of
            # 300 file infos in one request.
            #
            # Furthermore, retrieving file information one by one, opens up the possibility of starting a download on
            # a file as each request for file information completes.
            hashes = []
            cursor = None
            while len(hashes) < limit:
                additional_elements = min(self.BATCH_SEARCH_SIZE, limit - len(hashes))
                search_url = f'{API_BASE_URL}/intelligence/search?query={vt_query}&limit={additional_elements}&descriptors_only=true'
                if cursor:
                    search_url += f'&cursor={cursor}'
                response = await session.get(url=search_url, ssl=False)
                response.raise_for_status()

                json = await response.json()
                virustotal_file_infos = json['data']
                hashes.extend([item['id'] for item in virustotal_file_infos if 'id' in item])
                cursor = json['meta']['cursor'] if 'cursor' in json['meta'].keys() else None

        view = await self.search_by_hashes_async(hashes, limit, search_callback)
        return view  # request additional file information and return View

    async def _get_file_info(self, session: ClientSession, file_hash, search_callback: SearchCallback = None):
        if search_callback:
            search_callback.search_file_start(FileInfoModel(sha256_hash=file_hash))

        response = await session.get(f'{API_BASE_URL}/files/{file_hash}', ssl=False)

        if response.status == 404:
            return FileInfoModel(sha256_hash=file_hash,
                                 file_name=FileNameFormatEnum.file_not_found.value)

        response.raise_for_status()

        response_json = await response.json()
        info = response_json['data']

        sha256_hash = info.get('attributes', {}).get('sha256', 'n/a')
        md5_hash = info.get('attributes', {}).get('md5', 'n/a')

        file_stem = self._parse_filename(info['attributes'])
        file_ext = info.get('attributes', {}).get('type_extension', FileTypeEnum.unknown)
        type_tag = info.get('attributes', {}).get('type_tag', 'n/a')
        cpu_type = info.get('attributes', {}).get('exiftool', {}).get('CPUType', 'n/a')
        file_size = info.get('attributes', {}).get('size', -1)

        if 'first_submission_date' in info['attributes']:
            epoch = info['attributes']['first_submission_date']
            ts = datetime.datetime.fromtimestamp(epoch)
        else:
            epoch = info['attributes']['last_analysis_date']
            ts = datetime.datetime.fromtimestamp(epoch)

        threat_severity = info.get('attributes', {}).get('threat_severity', {}).get('threat_severity_level', 'n/a')
        file_class = info.get('attributes', {}).get('popular_threat_classification', {}).get('suggested_threat_label', 'n/a')

        last_analysis_stats = ''
        if 'last_analysis_stats' in info['attributes']:
            mal = info['attributes']['last_analysis_stats']['malicious']
            benign = info['attributes']['last_analysis_stats']['undetected']
            total = mal + benign
            mal = str(mal).zfill(2)
            total = str(total).zfill(2)
            last_analysis_stats = f'{mal} of {total}'

        thumbprint = 'n/a'
        try:
            thumbprint = info['attributes']['signature_info']['signers details'][0]['thumbprint']
        except KeyError:
            pass

        vendor_cert_signer = 'n/a'
        try:
            vendor_cert_signer = info['attributes']['signature_info']['signers details'][0]['name']
        except KeyError:
            pass

        file_info = FileInfoModel(sha256_hash=sha256_hash,
                                  file_name=file_stem,
                                  file_type=type_tag,
                                  first_seen=ts.strftime('%Y-%m-%d %H:%M:%S'),
                                  file_size=file_size,
                                  file_ext=file_ext,
                                  cpu_type=cpu_type,
                                  md5_hash=md5_hash,
                                  threat_severity=threat_severity,
                                  popular_threat_classification=file_class,
                                  last_analysis_stats=last_analysis_stats,
                                  certificate_thumbprint=thumbprint,
                                  vendor_cert_signer=vendor_cert_signer)

        try:
            stats = info['attributes']['last_analysis_results']
            file_info.bitdefender_verdict = stats.get(VirusTotalVendorNames.BITDEFENDER, {}).get('category', '')
            file_info.carbonblack_verdict = stats.get(VirusTotalVendorNames.CARBONBLACK, {}).get('category', '')
            file_info.clamav_verdict = stats.get(VirusTotalVendorNames.CLAMAV, {}).get('category', '')
            file_info.crowdstrike_verdict = stats.get(VirusTotalVendorNames.CROWDSTRIKE, {}).get('category', '')
            file_info.cylance_verdict = stats.get(VirusTotalVendorNames.CYLANCE, {}).get('category', '')
            file_info.fireeye_verdict = stats.get(VirusTotalVendorNames.FIREEYE, {}).get('category', '')
            file_info.kaspersky_verdict = stats.get(VirusTotalVendorNames.KASPERSKY, {}).get('category', '')
            file_info.malwarebytes_verdict = stats.get(VirusTotalVendorNames.MALWAREBYTES, {}).get('category', '')
            file_info.mcafee_verdict = stats.get(VirusTotalVendorNames.MCAFEE, {}).get('category', '')
            file_info.msdefender_verdict = stats.get(VirusTotalVendorNames.MSDEFENDER, {}).get('category', '')
            file_info.paloalto_verdict = stats.get(VirusTotalVendorNames.PALOALTO, {}).get('category', '')
            file_info.sentinelone_verdict = stats.get(VirusTotalVendorNames.SENTINELONE, {}).get('category', '')
            file_info.sophos_verdict = stats.get(VirusTotalVendorNames.SOPHOS, {}).get('category', '')
            file_info.symantec_verdict = stats.get(VirusTotalVendorNames.SYMANTEC, {}).get('category', '')
            file_info.trendmicro_verdict = stats.get(VirusTotalVendorNames.TRENDMICRO, {}).get('category', '')

        except KeyError:
            pass

        if search_callback:
            search_callback.search_file_end(file_info)

        return file_info

    def _parse_filename(self, json_response):
        """
        Parses the most 'useful' file name from the ConfigVT attributes

        Args:
            json_response: json data from ConfigVT API call for file info

        Returns: The 'best' file name, or the hash is not available. ConfigVT's interpretation of the best name for this file.

        """
        meaningful_file_name = json_response.get('meaningful_name', None)
        if meaningful_file_name:
            path = pathlib.Path(meaningful_file_name)
            stem = path.stem
            stem = re.split('\\\\', stem).pop()  # in the event that the filename stem still has \\ in them
            return stem
        else:
            return '(no_name)'


    # there's nothing particulary beneficial running this async, since it can only be called once to retrieve up to
    # 300 results, and for limits > 300, one search has to complete before the next on can be made.  However, since
    # this module is using aiohttp, we have to encapsulate these calls into something that handles async/await(s)
    # async def _search_by_query_cursor_async(self, vt_query, limit, cursor):
    #     headers = {'x-apikey': self._api_key}
    #     async with ClientSession(headers=headers, trust_env=True) as session:
    #         vt_query = urllib.parse.quote(vt_query)
    #
    #         # It may seem like wasted time to only ask for descriptors and not all the file information in this query.
    #         # However, for large queries there is a significant time difference, when asking for all file information
    #         # during a search, or just the descriptors. For example, searches for 300 file_paths can take 9+ seconds when
    #         # retrieving all info, whereas asking for just the descriptors (basically the file
    #         # hashes) takes a second.  Once this query is complete, asynchronous requests can be made for each
    #         # individual file's information.  While at first this may seem counter-intuitive, 300 (from our example)
    #         # concurrent asynchronous requests is still more than twice as fast asking for a bulk request of
    #         # 300 file infos in one request.
    #         #
    #         # Furthermore, retrieving file information one by one, opens up the possibility of starting a download on
    #         # a file as each request for file information completes.
    #         search_url = f'{API_BASE_URL}/intelligence/search?query={vt_query}&limit={limit}&descriptors_only=true'
    #         if cursor:
    #             search_url += f'&cursor={cursor}'
    #         response = await session.get(url=search_url, ssl=False)
    #         response.raise_for_status()
    #
    #         json = await response.json()
    #         continuation_cursor = json['meta']['cursor'] if 'cursor' in json['meta'].keys() else None
    #
    #     return json, continuation_cursor
