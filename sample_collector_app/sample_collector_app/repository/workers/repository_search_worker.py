from sample_collector_app.models.config import ConfigRepositoryService, ConfigRepositoryEnum
from sample_collector_app.repository.models.search import SearchModel
from sample_collector_app.repository.search import SearchCallback
from sample_collector_app.repository.view import View
from sample_collector_app.repository import factory


class RepositorySearchWorker():
    def __init__(self,
                 config: ConfigRepositoryService = None):
        super().__init__()
        self._config = None  # serves as a "localized" copy of configuration
        if config:
            self.update(config)

    def update(self, config: ConfigRepositoryService = None):
        self._config = config

    def shutdown(self):
        pass

    async def search_async(self, search: SearchModel, search_callback: SearchCallback = None) -> View:
        first_repo = True
        view = None

        for repo_id in search.repositories:
            if not isinstance(repo_id, ConfigRepositoryEnum) or repo_id == ConfigRepositoryEnum.NONE:
                raise ValueError(f"Invalid repository ID: {repo_id}")
            repo_search = factory.create_search_by_id(repo_id, self._config)
            if search_callback:
                search_callback.start_repo_search(repo_id)

            if first_repo:
                view = await repo_search.search_by_criteria_async(search, search_callback=search_callback)
                first_repo = False
            else:
                hashes = [file_info.sha256_hash for file_info in view.file_infos()]
                tmp_view = await repo_search.search_by_hashes_async(hashes, search_callback=search_callback)
                view.update(tmp_view, append_if_not_exists=True)

        if search_callback:
            search_callback.done()

        return view

    async def search_hashes_async(self, hashes: list[str], repositories: list[ConfigRepositoryEnum],
                                  search_callback: SearchCallback = None) -> View:
        """
        Searches repositories for the existence of hashes
        """
        view = None
        for repo_id in repositories:
            if search_callback:
                search_callback.start_repo_search(repo_id)

            repo_search = factory.create_search_by_id(repo_id, self._config)
            view_tmp = await repo_search.search_by_hashes_async(hashes, limit=len(hashes),
                                                                search_callback=search_callback)
            if not view:
                view = view_tmp
                continue
            view.update(view_tmp, append_if_not_exists=True)

        if search_callback:
            search_callback.done()

        return view
