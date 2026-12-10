from sample_collector_app.repository.exceptions import RepositorySearchCreationError
from sample_collector_app.repository.search import Search
from sample_collector_app.repository.downloader import Downloader, DownloadHandler
from sample_collector_app.repository.malwarebazaar.mb_search import MalwareBazaarSearch
from sample_collector_app.repository.malwarebazaar.mb_downloader import MalwareBazaarDownloader
from sample_collector_app.repository.vt3.vt3_search import VT3Search
from sample_collector_app.repository.vt3.vt3_downloader import VT3Downloader
from sample_collector_app.repository.dcloud.dcloud_search import DCloudSearch
from sample_collector_app.models.config import ConfigRepositoryEnum, ConfigRepositoryService, ConfigMB, ConfigVT, ConfigDCloud, ConfigRepository


def create_downloader(config: ConfigRepository, download_handler: DownloadHandler) -> Downloader:
    """
    Args:
        config (ConfigRepository): The configuration object for the sample_collector_app.repository.
        download_handler (DownloadHandler): The download handler object.

    Returns:
        Downloader: The appropriate downloader object based on the given configuration.

    Raises:
        NotImplementedError: If the repository configuration is of type ConfigDCloud, as the downloader for DCloud repository is not implemented yet.
    """
    if isinstance(config, ConfigMB):
        return MalwareBazaarDownloader(download_handler=download_handler, config=config)
    # elif repository_id == ConfigRepositoryEnum.VIRUS_TOTAL:
    #     return VTDownloader(download_handler=download_handler, config=config.virustotal)
    elif isinstance(config, ConfigVT):
        return VT3Downloader(download_handler=download_handler, config=config)
    elif isinstance(config, ConfigDCloud):
        raise NotImplementedError


def create_downloader_by_id(repository_id: ConfigRepositoryEnum, config: ConfigRepositoryService,
                            download_handler: DownloadHandler) -> Downloader:
    if repository_id == ConfigRepositoryEnum.MALWARE_BAZAAR:
        return MalwareBazaarDownloader(download_handler=download_handler, config=config.malwarebazaar)
    # elif repository_id == ConfigRepositoryEnum.VIRUS_TOTAL:
    #     return VTDownloader(download_handler=download_handler, config=config.virustotal)
    elif repository_id == ConfigRepositoryEnum.VIRUS_TOTAL3:
        return VT3Downloader(download_handler=download_handler, config=config.virustotal)
    elif repository_id == ConfigRepositoryEnum.DCLOUD:
        raise NotImplementedError
    raise RepositorySearchCreationError(f'Unable to create repository search - unknown repository ID: {repository_id}')


def create_search(config: ConfigRepository) -> Search:
    """
    Creates a search object based on the given configuration.

    Args:
        config (ConfigRepository): The configuration object for the sample_collector_app.repository.

    Returns:
        Search: The search object.

    Raises:
        RepositorySearchCreationError: If the configuration is invalid or unsupported.

    Example usage:
        config_vt = ConfigVT(api_key='12345')
        search = create_search_by_id(config_vt)
    """
    if isinstance(config, ConfigMB):
        mb_repository_search = MalwareBazaarSearch(config)
        return mb_repository_search
    # elif isinstance(config, ConfigVT):
    #     vt_repository_search = VTSearch(config.virustotal)
    #     return vt_repository_search
    elif isinstance(config, ConfigVT):
        vt_repository_search = VT3Search(config)
        return vt_repository_search
    elif isinstance(config, ConfigDCloud):
        dcloud_repository_search = DCloudSearch(config)
        return dcloud_repository_search


def create_search_by_id(repository_id: ConfigRepositoryEnum, config: ConfigRepositoryService) -> Search:
    """
    Args:
        repository_id: The ID of the repository to create a search for. Should be one of the values from the `ConfigRepositoryEnum` enum.
        config: The configuration object containing the repository settings.

    Returns:
        search: The search object for the specified sample_collector_app.repository.

    Raises:
        RepositorySearchCreationError: If an unknown repository ID is provided.

    """
    if repository_id == ConfigRepositoryEnum.VIRUS_TOTAL3:
        vt_repository_search = VT3Search(config.virustotal)
        return vt_repository_search
    elif repository_id == ConfigRepositoryEnum.MALWARE_BAZAAR:
        mb_repository_search = MalwareBazaarSearch(config.malwarebazaar)
        return mb_repository_search
    elif repository_id == ConfigRepositoryEnum.DCLOUD:
        dcloud_repository_search = DCloudSearch(config.dcloud)
        return dcloud_repository_search
    else:
        raise RepositorySearchCreationError(
            f'Unable to create repository search - unknown repository ID: {repository_id}')
