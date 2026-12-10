import logging
import pathlib
import json
from typing import Optional
from pydantic import BaseModel
from pydantic_settings import BaseSettings

from enum import Enum


class ConfigRepository(BaseSettings):
    pass


class ConfigMB(ConfigRepository):
    pass


class ConfigVT(ConfigRepository):
    api_key: Optional[str]


class ConfigRepositoryEnum(str, Enum):
    NONE = ''
    VIRUS_TOTAL3 = 'VT3'
    MALWARE_BAZAAR = 'MB'
    DCLOUD = 'DC'


class ConfigDCloud(ConfigRepository):
    api_url: Optional[str] = 'https://selab-pr-dpa.customers.deepinstinctweb.com/knownThreats'
    device_id: Optional[str]


class ConfigDownloader(BaseSettings):
    test_folder: pathlib.Path = pathlib.Path.home() / 'Downloads' / 'Sample Collector' / 'testarea'
    collection_folder: pathlib.Path = pathlib.Path.home() / 'Downloads' / 'Sample Collector'


class ConfigEnabledEnum(str, Enum):
    ENABLED = 'enabled'
    DISABLED = 'disabled'


class ConfigDPAICAPMode(str, Enum):
    REQMOD = 'REQMOD'
    RESPMOD = 'RESPMOD'


class ConfigDPAICAPHandlerScannerChoice(str, Enum):
    DPA = 'dpa'
    DPA_PROXY_SCAN_SERVICE = 'dpa_proxy_scan_service'


class ConfigDPAICAPService(BaseSettings):
    dpa_icap_service_ip: str = '0.0.0.0'
    dpa_icap_service_port: int = 13443
    block_page: str = 'templates/icap_block_page.html'
    scanner: str = 'dpa'  # 'dpa
    scan_binary_url: str = 'https://localhost:443/scan/binary/v2'
    file_size_limit_in_mb: int = 2000
    logging: str = './dpa_icap_adapter.log'


#    log_level: str = logging.DEBUG


class ConfigDatabaseType(str, Enum):
    MEMORY_COLLECTION: str = 'memory'
    TINYDB: str = 'tinydb'
    SQLITE3: str = 'sqlite3'
    MONGODB: str = 'mongodb'


class ConfigDatabase(BaseSettings):
    type: ConfigDatabaseType = ConfigDatabaseType.MEMORY_COLLECTION
    loc: str | None = None
    retain: int = -1  # -1 = retain forever, 0 = retain nothing, N = retain N records


class ConfigTaskQueue(BaseModel):
    broker: str = 'redis://localhost:6379/0'
    backend: str | None = 'redis://localhost:6379/0'


###################################################################################
#  Worker and Service Configs
#

class ConfigAWSBucketWorker(BaseSettings):
    concurrent_processing_max: Optional[int] = 10
    s3_endpoint_url: str | None = None
    s3_endpoint_verify: bool | None = None


class ConfigDPAScanWorker(BaseSettings):
    scan_concurrent_connections: Optional[int] = 10
    scan_binary_url: Optional[str] = 'https://localhost:443/scan/binary/v2'
    scan_auth_token: Optional[str] = None  # sent as AUTH/AUTH_TOKEN when the scanner requires one
    protected_entity: Optional[int] = None
    verify_tls: Optional[bool] = False  # DSX/A is commonly deployed with self-signed certificates
    # scan_by_path_url: Optional[str] = 'https://localhost:443/scan/by_path/'
    # result_by_path_url: Optional[str] = 'https://localhost:443/result/by_path/'
    # file_size_limit_in_mb: Optional[int] = 2000
    save_scanned_files_folder: Optional[pathlib.Path] = pathlib.Path('scanned_files')


class ConfigDIANNA(BaseSettings):
    # Deep Instinct management server REST API, e.g. https://<server>/api/v1 (the server root also works)
    base_url: Optional[str] = None
    api_token: Optional[str] = None  # API connector key; the connector needs the DIANNA_USER permission
    msp_id: Optional[int] = None  # only for 'All MSPs' connectors
    verify_tls: Optional[bool] = False
    concurrent_uploads: Optional[int] = 3
    # analyses kept in progress at once; DIANNA works through its queue slowly and times analyses out after ~30 min,
    # so the web UI queues the rest locally instead of submitting a big batch at once
    max_in_flight: Optional[int] = 5


class ConfigResultsWorker(BaseSettings):
    scan_stats_db: str = 'data/scan_stats.db.json'
    #database: Optional[ConfigDatabase] = None


class ConfigRepositoryService(BaseSettings):
    malwarebazaar: ConfigMB | None = None
    dcloud: ConfigDCloud | None = None
    virustotal: ConfigVT | None = None


###################################################################################
##  DPA Proxy Config
##

class ConfigDPAProxy(BaseSettings):
    #icap_adapter_service: ConfigICAPAdapterService | None = None
    scan: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED
    monitor: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED
    aws: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED
    aws_util: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED
    #    icap: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED
    #    onedrive: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED
    # quarantine: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED
    # quarantine_folder: pathlib.Path = pathlib.Path('.q')
    #
    # connectors: ConfigEnabledEnum = ConfigEnabledEnum.ENABLED

class Config(BaseSettings):
    repositories: Optional[ConfigRepositoryService] = None
    task_queue: Optional[ConfigTaskQueue] = None
    database: Optional[ConfigDatabase] = None
    aws_bucket_worker: Optional[ConfigAWSBucketWorker] = None
    dpa_scan_worker: Optional[ConfigDPAScanWorker] = None
    scan_results_worker: Optional[ConfigResultsWorker] = None
    dpa_proxy: Optional[ConfigDPAProxy] = None
    dianna: Optional[ConfigDIANNA] = None


def read_config(filepath: pathlib.Path):
    """
    Reads a configuration file and returns a config object.

    Args:
        filepath (pathlib.Path): The path to the configuration file.

    Returns:
        Config: A config object (Config is a custom Pydantic models) initialized with the data from the configuration file.

    """
    with filepath.open('r') as conf_file:
        json_conf = json.load(conf_file)
    return Config(**json_conf)


def write_config(filepath: pathlib.Path, cfg: Config):
    """
    Args:
        filepath: A pathlib.Path object representing the filepath where the configuration file will be written.
        cfg: A Config object containing the configuration data that will be written to the file.  Config is a Pydantic sample_collector_app.models.

    """
    with filepath.open('w') as conf_file:
        json_str = json.dumps(json.loads(cfg.json()), indent=2)
        conf_file.write(json_str)
