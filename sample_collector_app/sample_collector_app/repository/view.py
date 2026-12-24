import datetime
import json
import logging
import pathlib

import pandas as pd
from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.repository.models.verdicts import DCloudEnum
from sample_collector_app.repository.models.file_info_model_field_names import FileInfoModelFieldNames


class View:
    def __init__(self, file_infos: list[FileInfoModel]):
        """
        The base class of repository views.  This class replaces the older class View, opting to use Pydantic models
        for file info (as opposed to dicts and lists of dicts).

        This view can retrieve data from a repository based
        on one or more API queries, and results can be further filtered, searched and manipulated with methods of
        this class.

        1. A common View of file repositories regardless of the _source/search
        2. A View provides means to further filter and sort data.  For example,
        an object of this class can be initialized with a Search to the Malware Bazaar repository via a request
        for "the most recent 500 .exe file_paths uploaded".  The data returned to this class can then be further
        filtered and searched to find those hashes matching multiple criteria (exes between a time span,
        with the tag: TrickBot, for example)
        3. The file info in views can be enriched with more data.  Examples:
        - Some Searches only return hashes of file_paths.  Views can use other repository searches to retrieve more information at initialization or as needed
        - View file information can be enriched from the same or different _source repositories using different Searches
        4. Helpers for analyzing the dataset of file information
        5. Managing the view's perspective
        - if the initial query asks for the first 50 data points returned by a API call, then a subsequent data retrieval ask would possibly, retrieve the next 50, or anything new since the last query
        6. Serialization into ... something... a file, csv table, database, a string, ... etc...

        Args:
            file_infos: a list of FileInfoModel objects.

        """
        self._dataframe: pd.DataFrame = View._dataframe_from_file_infos(file_infos)
        self._original_dataframe: pd.DataFrame = self._dataframe
        self._iter_current_dataframe_row = 0

    def __getitem__(self, item):
        self._dataframe = self._dataframe[item]
        return self

    def __iter__(self):
        self._iter_current_dataframe_row = 0
        return self

    def __len__(self):
        return len(self._dataframe.index)

    def __next__(self) -> FileInfoModel:
        count = len(self._dataframe.index)
        if self._iter_current_dataframe_row < count:
            row = self._dataframe.iloc[self._iter_current_dataframe_row]

            self._iter_current_dataframe_row += 1
            return FileInfoModel(**row.to_dict())
        else:
            raise StopIteration

    def __str__(self):
        return self._dataframe.to_string(justify='left')

    def get_file_info(self, file_hash: str) -> FileInfoModel:
        """
        Retrieve the file info for the file specified by file_hash
        Args:
            file_hash: a sha256 hash of a file

        Returns: a FileInfoModel

        """
        file_info_model = FileInfoModel(**self._dataframe.loc[
            self._dataframe[FileInfoModelFieldNames.sha256_hash] == file_hash].to_dict(orient='records')[0])
        return file_info_model

    def file_infos(self) -> list[FileInfoModel]:
        """
        Retrieve all file infos in this View

        Returns: a list of FileInfoModels

        """
        models = [FileInfoModel(**row) for row in self._dataframe.to_dict(orient='records')]
        return models

    def append(self, file_info: FileInfoModel):
        """
        Appends file_info into this View.  If the View object appended to is emtpy, the resulting View will
        be a clone file_info passed in.

        Args:
            file_info: a FileInfoModel

        Returns: True if succeeded, False otherwise - typically if file info to be added already exists in View and
        update_if_exists is False
        """
        if not self._dataframe[FileInfoModelFieldNames.sha256_hash].isin([file_info.sha256_hash]).any():
            self._dataframe = pd.concat([self._dataframe, View._dataframe_from_file_infos([file_info])])
            self._dataframe.sort_values([FileInfoModelFieldNames.first_seen], inplace=True, ascending=False,
                                        na_position='last')
            return True

        return False

    def drop(self, file_hash: str):
        """
        Drop entries with key file_hash (of which there should only be one, if any)
        Args:
            file_hash: sha256 file hash

        Returns: nothing

        """
        try:
            self._dataframe.drop(self._dataframe[FileInfoModelFieldNames.sha256_hash] == file_hash, inplace=True)
        except KeyError:
            logging.debug(f'Request to drop {file_hash} from view, but it does not exist in the view')

    def empty(self):
        return self._dataframe.empty

    def extend(self, view):
        '''
        Append all elements of view into this View.  If the View object appended to is emtpy, the resulting View will
        be a clone of the view passed in.
        Args:
            view: a View object

        Returns: nothing

        '''
        self._dataframe = pd.concat([self._dataframe, view._dataframe], ignore_index=True).drop_duplicates()
        self._dataframe.sort_values([FileInfoModelFieldNames.first_seen], inplace=True, ascending=False,
                                    na_position='last')

    def hashes(self) -> list[str]:
        """
        Returns: a list of all hashes
        """
        return self._dataframe[FileInfoModelFieldNames.sha256_hash].tolist()

    def head(self, num: int):
        return self._dataframe.head(num)

    def revert(self):
        """
        Revert back to the original dataset
        Returns: nothing

        """
        self._dataframe = self._original_dataframe

    def resize(self, n: int, end: bool = True):
        """
        Method is used resize the View by dropping rows from the DataFrame in the `View` class object.

        Parameters:
        - n (int): The size of the remaining View (DataFrame).
        - end (bool): Indicates whether the rows should be removed from the end or the beginning of the DataFrame.
        By default, `end` is set to True, meaning the rows will be removed from the end.

        Returns:
        None

        Example usage:

            view = View()
            view.truncate(10, end=True)

        This will remove from the end of the dataframe to shrink the size to 10 rows .

        """
        if end:
            self._dataframe = self._dataframe.iloc[:n]
        else:
            t = len(self) - n  # how much needs to be sliced...
            self._dataframe = self._dataframe.iloc[-n:]

    def update(self, update_view, append_if_not_exists: bool = False):
        """
        Updates the current dataframe with the data from the given update view.  If a file hash exists in both views,
        original file info will be updated with info in update_view.

        Parameters:
            update_view (View): The view containing the updated data.
            append_if_not_exists: appends rows in update_view if the sha256_hash does not exist in the view
        Returns:
            None

        """
        if not len(update_view):
            logging.debug('Call to update with an empty view.  Skipping update')
            return

        file_infos = update_view.file_infos()
        for file_info in file_infos:
            self.update_file_info(file_info, overwrite_existing=True, append_if_not_exists=append_if_not_exists)

    def update_file_info(self, file_info: FileInfoModel,
                         overwrite_existing: bool = False,
                         append_if_not_exists: bool = False):
        """
        Update the View with FileInfoModel object.  The file_info supplied must have the 'sha256_hash' field defined.

        If sha256_hash does not yet exist in this view, this file_info will be appended.

        If the sha256_hash does exist
        in this View, the View will be updated with any new information.  Consider the following file info:
        file_info.
            sha256_hash = '38f20a75e04bb9a53c563152a90a5b29ab689aff58d6abd3e005d156ee4e4c73'
            file_name = 'new_file_name'
            file_sizes = None
            file_ext = None

        This method will search for existence of file info for
        '38f20a75e04bb9a53c563152a90a5b29ab689aff58d6abd3e005d156ee4e4c73', if
        it does exist, then the file_name information will be updated, but file_sizes and file_ext will remain
        the same is their original values

        Note: the revert() method will undo all update()s

        Args:
            file_info: a FileInfoModel
            append_if_not_exists: appends the file info if not in the View
            overwrite_existing: if False, don't overwrite existing info, only overwrite empty data (NaN, None, -1, etc)'

        Returns: True, if update succeeds, False update fails - typically if the
        file info does not exist in this View and append_if_not_exists is set to False
        """
        if not file_info.sha256_hash:
            return False

        self._dataframe.set_index(FileInfoModelFieldNames.sha256_hash)

        row = self._dataframe.loc[self._dataframe[FileInfoModelFieldNames.sha256_hash] == file_info.sha256_hash]
        if not row.empty:
            d = file_info.dict()
            for column, series in row.items():
                for value in series:
                    new_value = d[column] if column in d else None
                    if not new_value:
                        continue
                    if new_value == -1: # in the case of values that are ints, -1 just means that there was no value retrieved, so don't update with a -1
                        continue

                    if overwrite_existing:
                        if isinstance(new_value, DCloudEnum):
                            new_value = int(new_value.value)
                            # self._dataframe[FileInfoModelFieldNames.dcloud_verdict].fillna(0, inplace=True)
                            # self._dataframe[FileInfoModelFieldNames.dcloud_verdict].astype(int)
                        self._dataframe.loc[self._dataframe[
                                                FileInfoModelFieldNames.sha256_hash] == file_info.sha256_hash, column] = new_value
                    elif pd.isna(value):
                        if isinstance(new_value, DCloudEnum):
                            new_value = int(new_value.value)
                            # if dcloud verdict is NaN to begin with, we want to make sure force its type to int, since
                            # NaN is considered a float
                            # self._dataframe[FileInfoModelFieldNames.dcloud_verdict].fillna(0, inplace=True)
                            # self._dataframe.loc[self._dataframe[
                            #                         FileInfoModelFieldNames.sha256_hash] == file_info.sha256_hash, column] = new_value
                            # self._dataframe[FileInfoModelFieldNames.dcloud_verdict].astype(int)
                        self._dataframe.loc[self._dataframe[
                                                FileInfoModelFieldNames.sha256_hash] == file_info.sha256_hash, column] = new_value
                    break  # this ridiculous but there's only one f-ing row, and this is the easiest way to get to it
            return True
        elif append_if_not_exists:
            return self.append(file_info)

        return False

    # ===========================
    # Filtering methods
    def filter_on_file_size(self, byte_size: int = 1000000, less_than_or_equal: bool = True):
        """
        Filters the view by file byte_size.
        Args:
            byte_size: in bytes, defaults to 1000000 (1MB)
            less_than_or_equal: if True, filter on file sizes <= to byte_size; if False, filter on file sizes >= byte_size
        Returns: nothing

        """
        if less_than_or_equal:
            self._dataframe = self._dataframe[self._dataframe[FileInfoModelFieldNames.file_size] <= byte_size]
        else:
            self._dataframe = self._dataframe[self._dataframe[FileInfoModelFieldNames.file_size] >= byte_size]

    def filter_on_first_seen(self, start_date: datetime = datetime.date.today(), on_or_newer: bool = True):
        """
        Filters the view on before and after first_seen timestamp
        Args:
            start_date: start date to filter.  Default: today
            on_or_newer: if True, filter on files first seen newer than start_date. If false, filter on files first seen older than start_date
        Returns:

        """

        # think of time as such, increasing from epoch time 0 (1-1-1970) to now:
        #                                         past <--0-----20-----40-----60-----80-----> now
        # for start date of 80, with on_or_newer True:                                |-----|   <= dates from 80 up to now
        # for start date of 60, with on_or_after False:    |------------------|                 <= dates from 60 back to the earliest date
        if on_or_newer:
            upper_bound_time = self._dataframe[
                FileInfoModelFieldNames.first_seen].max()  # the newest entry is the upper datetime bound
            lower_bound_time = pd.Timestamp(start_date)
        else:
            upper_bound_time = pd.Timestamp(start_date)  # the start date is the upper date time bound
            lower_bound_time = self._dataframe[
                FileInfoModelFieldNames.first_seen].min()  # the oldest entry is the upper datetime bound

        self._dataframe = self._dataframe[(self._dataframe[FileInfoModelFieldNames.first_seen] >= lower_bound_time) &
                                          (self._dataframe[FileInfoModelFieldNames.first_seen] <= upper_bound_time)]

    # ==============================
    # Serialization methods
    def to_csv(self):
        return self._dataframe.to_csv(index=False)

    def to_json(self):
        def handle_datetime_objects(obj):
            if isinstance(obj, datetime.datetime):
                return obj.isoformat()
            raise TypeError(f"Type {type(obj)} not serializable")

        dict_data = [item.dict() for item in self.file_infos()]
        return json.dumps(dict_data, indent=2, default=handle_datetime_objects)

    @staticmethod
    def from_manifest(manifest: pathlib.Path):
        """

        This method takes a manifest filepath as input and reads its contents into a pandas DataFrame.
        It then iterates through each row of the DataFrame and creates FileInfoModel objects based on the values in
        each row. These FileInfoModel objects are stored in a list, which is then passed as an argument to create a
        new instance of the View class.

        Parameters:
        - manifest (str): The path to the manifest file.

        Returns:
        """
        df = pd.read_csv(manifest, dtype=str, na_filter=False)
        file_infos = []
        for index, row in df.iterrows():
            first_seen = row[FileInfoModelFieldNames.first_seen]
            if pd.isna(first_seen) or first_seen == '':
                first_seen = None

            dpa_verdict = row[FileInfoModelFieldNames.dpa_verdict]
            if pd.isna(dpa_verdict):
                dpa_verdict = None

            dpe_verdict = row[FileInfoModelFieldNames.dpe_verdict]
            if pd.isna(dpe_verdict):
                dpe_verdict = None

            dcloud_verdict = row[FileInfoModelFieldNames.dcloud_verdict]
            if pd.isna(dcloud_verdict) or dcloud_verdict == '':
                dcloud_verdict = -1
            else:
                dcloud_verdict = int(dcloud_verdict)

            file_info = FileInfoModel(sha256_hash=row[FileInfoModelFieldNames.sha256_hash],
                                      first_seen=first_seen,
                                      file_name=row[FileInfoModelFieldNames.file_name],
                                      file_type=row[FileInfoModelFieldNames.file_type],
                                      file_size=row[FileInfoModelFieldNames.file_size],
                                      file_ext=row[FileInfoModelFieldNames.file_ext],
                                      md5_hash=row.get(FileInfoModelFieldNames.md5_hash, 'n/a'),
                                      cpu_type=row.get(FileInfoModelFieldNames.cpu_type, 'n/a'),
                                      threat_severity=row.get(FileInfoModelFieldNames.threat_severity, 'n/a'),
                                      popular_threat_classification=row.get(
                                          FileInfoModelFieldNames.popular_threat_classification, 'n/a'),
                                      # should probably check the keys on all of these, but really the need to check keys
                                      # is only necessary when supplying a manifest that's in a different format than
                                      # expected, at which point this should probably just fail anyway
                                      last_analysis_stats=row[FileInfoModelFieldNames.last_analysis_stats],
                                      certificate_thumbprint=row[FileInfoModelFieldNames.certificate_thumbprint],
                                      vendor_cert_signer=row[FileInfoModelFieldNames.vendor_cert_signer],
                                      dpa_verdict=dpa_verdict,
                                      dpa_desc=row[FileInfoModelFieldNames.dpa_desc],
                                      dpe_verdict=dpe_verdict,
                                      dpe_desc=row[FileInfoModelFieldNames.dpe_desc],
                                      dcloud_verdict=dcloud_verdict,
                                      dcloud_desc=row[FileInfoModelFieldNames.dcloud_desc],
                                      bitdefender_verdict=row[FileInfoModelFieldNames.bitdefender_verdict],
                                      carbonblack_verdict=row[FileInfoModelFieldNames.carbonblack_verdict],
                                      clamav_verdict=row[FileInfoModelFieldNames.clamav_verdict],
                                      crowdstrike_verdict=row[FileInfoModelFieldNames.carbonblack_verdict],
                                      cylance_verdict=row[FileInfoModelFieldNames.cylance_verdict],
                                      fireeye_verdict=row[FileInfoModelFieldNames.fireeye_verdict],
                                      kaspersky_verdict=row[FileInfoModelFieldNames.kaspersky_verdict],
                                      malwarebytes_verdict=row[FileInfoModelFieldNames.malwarebytes_verdict],
                                      malware_bazaar_verdict=row[FileInfoModelFieldNames.malware_bazaar_verdict],
                                      mcafee_verdict=row[FileInfoModelFieldNames.mcafee_verdict],
                                      msdefender_verdict=row[FileInfoModelFieldNames.msdefender_verdict],
                                      paloalto_verdict=row[FileInfoModelFieldNames.paloalto_verdict],
                                      sentinelone_verdict=row[FileInfoModelFieldNames.sentinelone_verdict],
                                      sophos_verdict=row[FileInfoModelFieldNames.sophos_verdict],
                                      symantec_verdict=row[FileInfoModelFieldNames.symantec_verdict],
                                      trendmicro_verdict=row[FileInfoModelFieldNames.trendmicro_verdict]
                                      )
            file_infos.append(file_info)

        return View(file_infos=file_infos)

    @staticmethod
    def _dataframe_from_file_infos(file_infos: list[FileInfoModel]):
        if not file_infos or len(file_infos) > 0:
            return pd.DataFrame([file_info.model_dump() for file_info in file_infos])
        return pd.DataFrame()

        # TODO is this necessary or only inplace to enable the .apply function below?

        # if file_infos:
        #     df = pd.DataFrame(file_infos)
        #
        #     # this converts things never intended to be strings...
        #
        #     #df = df.apply(lambda col: pd.to_datetime(col, errors='ignore')
        #     #            if col.dtypes == object
        #     #            else col,
        #     #            axis=0)  # "auto" convert any columns that can be datetimes
        #
        #     if fi.FIRST_SEEN_KEY in df:
        #         df[fi.FIRST_SEEN_KEY] = pd.to_datetime(df[fi.FIRST_SEEN_KEY], errors='coerce')
        # #if fi.LAST_SEEN_KEY in df:
        # #    df[fi.LAST_SEEN_KEY] = pd.to_datetime(df[fi.LAST_SEEN_KEY], errors='coerce')
        # df.sort_values([fi.FIRST_SEEN_KEY], inplace=True, ascending=False, na_position='last')
        #
