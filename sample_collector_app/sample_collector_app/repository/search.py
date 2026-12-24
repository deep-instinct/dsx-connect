from abc import ABC, abstractmethod

from sample_collector_app.utils.async_ops import run_async
from sample_collector_app.models.config import ConfigRepository
from sample_collector_app.repository.view import View
from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.repository.models.search import SearchModel


class SearchCallback:
    """
    The `SearchCallback` class is responsible for providing callbacks during the repository search process.
    It provides methods to notify the start and end of individual file information retrievals.

    Simply create a class that inherits this class and override the methods of interest.
    """

    def __init__(self):
        pass

    def start_repo_search(self, repo: str):
        pass

    def search_file_start(self, file_info: FileInfoModel):
        pass

    def search_file_end(self, file_info: FileInfoModel):
        pass

    def done(self):
        pass


class Search(ABC):
    """
    Abstract base class for repository searches.  Derived classes should
      * implement the logic for building search queries based on either hashes or a SearchModel
      * implement functionality for executing searches, e.g. API calls to a repository

    Search methods always return a View, a repository agnostic 'snapshot' of the results of a search,
    which can further be filtered, sorted, updated, appended, etc....  This is useful when a repository
    only supports a rudimentary query capability.  Searches can pull a batch of results, by something
    the repository does support searching (such as file type), and then apply the rest of the SearchModel
    criteria once the results are in a View.
    """

    def __init__(self, config: ConfigRepository):
        self._config = config

    def search_by_criteria(self, search: SearchModel) -> View:
        '''
        Search a repository using criteria defined in a SearchModel.  This
        method initiates one or more asynchronous tasks and handles collecting and returning results in a synchronized
        method call.
        Args:
            search: a SearchModel, which will contain all criteria information needed to perform a search on any repository

        Returns:
            a View instance
        '''
        view = run_async(self.search_by_criteria_async(search))
        return view

    @abstractmethod
    async def search_by_criteria_async(self, search: SearchModel, search_callback: SearchCallback = None) -> View:
        '''
        Search a repository using criteria defined in a SearchModel.
        Args:
            search: a SearchModel, which will contain all criteria information needed to perform a search on any repository

        Returns:
            a View instance
        '''
        pass

    def search_by_hash(self, file_hash, search_callback: SearchCallback = None) -> View:
        """
        Helper method that simply calls search_by_hashes with a single element hash list
        Args:
            file_hash: a sha256 hash

        Returns: a View

        """
        return self.search_by_hashes([file_hash])

    def search_by_hashes(self, file_hashes: [], limit: int = None,  search_callback: SearchCallback = None) -> View:
        """
        Find all hashes that exist in a repository, collect all file information and return a View.  This
        method initiates one or more asynchronous tasks and handles collecting and returning results in a synchronized
        method call.
        Args:
            file_hashes: list of sha256 file hashes
            limit: if None then the limit is just the len of file_hashes

        Returns: a View

        """
        view = run_async(self.search_by_hashes_async(file_hashes, limit))
        return view

    @abstractmethod
    async def search_by_hashes_async(self, file_hashes: [], limit: int = None, search_callback: SearchCallback = None) -> View:
        """
        Find all hashes that exist in a repository, collect all file information and return a View.
        Args:
            file_hashes: list of sha256 file hashes
            limit: if None then the limit is just the len of file_hashes

        Returns: a View

        """
        pass
