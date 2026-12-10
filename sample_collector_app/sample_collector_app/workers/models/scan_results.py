from pydantic import BaseModel

from sample_collector_app.dpa_client.dpa_models import DPAVerdictModel2
from sample_collector_app.models.file_info import DCloudEnum


class ScanResultModel(BaseModel):
    """
    ScanResultModel represents the scan result of a file in the DPA Proxy.

    Attributes:
        id (int): The unique identifier of the scan result.  Defaults to -1, which essentially means that it's not set.
        This ID will be set when added to collection or database (think of this as a primary key).
        dpa_proxy_scan_id (str): The ID of the DPA Proxy scan associated with the scan result.
        file_tag (str, optional): The tag of the file. Defaults to None.
        quarantined (bool, optional): Indicates whether the file has been quarantined. Defaults to False.
        status (str, optional): The status of the scan result. Defaults to 'OK'.
        dpa_verdict (DPAVerdictModel2 | None, optional): The DPA verdict of the scan result. Defaults to None.
        file_reputation (DCloudEnum | None, optional): The file reputation of the scan result. Defaults to None.

    Note:
        - The file_tag attribute is used to associate additional information with the file.
        - The quarantined attribute indicates whether the file has been moved to a quarantine location.
        - The status attribute represents the overall status of the scan result.
        - The dpa_verdict attribute contains the DPA verdict information for the scan result.
        - The file_reputation attribute contains the file reputation information for the scan result.
    """
    id: int = -1
    dpa_proxy_scan_id: str
    file_tag: str | None = None
    quarantined: bool = False
    status: str = 'OK'
    dpa_verdict: DPAVerdictModel2 | None = None
    file_reputation: DCloudEnum | None = None


class ScanStatsModel(BaseModel):
    files_scanned: int = 0
    total_scan_time_in_microseconds: int = -1
    total_scan_time_in_seconds: float = -1
    total_file_size: int = -1
    avg_file_size: int = -1
    avg_scan_time_in_microseconds: int = -1
    avg_scan_time_in_milliseconds: float = -1
    avg_scan_time_in_seconds: float = -1
    median_file_size_in_bytes: int = -1
    median_scan_time_in_microseconds: int = -1
    longest_scan_time_file: str = ''
    longest_scan_time_file_size_in_bytes: int = -1
    longest_scan_time_in_microseconds: int = -1
    longest_scan_time_in_milliseconds: float = -1
    longest_scan_time_in_seconds: float = -1
