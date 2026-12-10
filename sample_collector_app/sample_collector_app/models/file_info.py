"""Sample Collector metadata schemas, retained from the SEScripts repository clients."""
from datetime import datetime

from pydantic import BaseModel
from enum import Enum


class DCloudEnum(int, Enum):
    NOT_IN_DCLOUD = -1
    UNKNOWN = 0
    BENIGN = 1
    LOW = 2
    PUA_MODERATE = 3
    HIGH = 4
    VERY_HIGH = 5


class GenericVerdictEnum(str, Enum):
    MALICIOUS = 'Malicious'
    BENIGN = 'Benign'
    UNKNOWN = 'Unknown'
    DID_NOT_SCAN = 'Did not scan'


class VirusTotalVendorNames(str, Enum):
    BITDEFENDER = 'BitDefender'
    CARBONBLACK = 'CarbonBlack'
    CLAMAV = 'ClamAV'
    CROWDSTRIKE = 'CrowdStrike'
    CYLANCE = 'Cylance'
    FIREEYE = 'FireEye'
    KASPERSKY = 'Kaspersky'
    MALWAREBYTES = 'Malwarebytes'
    MCAFEE = 'McAfee'
    MSDEFENDER = 'Microsoft'
    PALOALTO = 'Paloalto'
    SENTINELONE = 'SentinelOne'
    SOPHOS = 'Sophos'
    SYMANTEC = 'Symantec'
    TRENDMICRO = 'TrendMicro'


class FileInfoModelFieldNames(str, Enum):
    sha256_hash = 'sha256_hash'
    first_seen = 'first_seen'
    last_seen = 'last_seen'
    file_name = 'file_name'
    file_type = 'file_type'
    file_size = 'file_size'
    file_ext = 'file_ext'
    cpu_type = 'cpu_type'
    md5_hash = 'md5_hash'
    threat_severity = 'threat_severity'
    popular_threat_classification = 'popular_threat_classification'
    last_analysis_stats = 'last_analysis_stats'
    certificate_thumbprint = 'certificate_thumbprint'
    vendor_cert_signer = 'vendor_cert_signer'
    dpa_verdict = 'dpa_verdict'
    dpa_desc = 'dpa_desc'
    dpe_verdict = 'dpe_verdict'
    dpe_desc = 'dpe_desc'
    dcloud_verdict = 'dcloud_verdict'
    dcloud_desc = 'dcloud_desc'
    bitdefender_verdict = 'bitdefender_verdict'
    carbonblack_verdict = 'carbonblack_verdict'
    clamav_verdict = 'clamav_verdict'
    crowdstrike_verdict = 'crowdstrike_verdict'
    cylance_verdict = 'cylance_verdict'
    fireeye_verdict = 'fireeye_verdict'
    kaspersky_verdict = 'kaspersky_verdict'
    malwarebytes_verdict = 'malwarebytes_verdict'
    malware_bazaar_verdict = 'malware_bazaar_verdict'
    mcafee_verdict = 'mcafee_verdict'
    msdefender_verdict = 'msdefender_verdict'
    paloalto_verdict = 'paloalto_verdict'
    sentinelone_verdict = 'sentinelone_verdict'
    sophos_verdict = 'sophos_verdict'
    symantec_verdict = 'symantec_verdict'
    trendmicro_verdict = 'trendmicro_verdict'


class FileNameFormatEnum(Enum):
    file_hash: str = '{file_hash}'
    file_name: str = '{file_name}'
    file_type: str = '{file_type}'
    file_size: str = '{file_size}'
    first_seen: str = '{first_seen}'
    file_ext: str = '{file_ext}'
    file_class: str = '{file_class}'
    dsxa_verdict: str = '{dsxa_verdict}'
    file_not_found: str = '<FILE NOT FOUND>'


class FileInfoModel(BaseModel):
    sha256_hash: str
    first_seen: datetime | None = None  # optional
    # last_seen: datetime | None = None # optional
    file_name: str | None = None  # optional
    file_type: str | None = None  # optional
    file_size: int = -1  # optional
    file_ext: str | None = None  # optional
    cpu_type: str | None = None
    popular_threat_classification: str | None = None  # optional
    threat_severity: str | None = None
    last_analysis_stats: str | None = None  # optional
    certificate_thumbprint: str | None = None  # optional
    vendor_cert_signer: str | None = None  # optional
    md5_hash: str | None = None
    dpa_verdict: str | None = None  # optional
    dpa_desc: str | None = None
    dpe_verdict: str | None = None  # optional
    dpe_desc: str | None = None
    dcloud_verdict: int = -1
    dcloud_desc: str | None = None
    bitdefender_verdict: str | None = None  # optional
    carbonblack_verdict: str | None = None  # optional
    clamav_verdict: str | None = None  # optional
    crowdstrike_verdict: str | None = None  # optional
    cylance_verdict: str | None = None  # optional
    fireeye_verdict: str | None = None
    kaspersky_verdict: str | None = None
    malwarebytes_verdict: str | None = None
    malware_bazaar_verdict: str | None = None
    mcafee_verdict: str | None = None
    msdefender_verdict: str | None = None  # optional
    paloalto_verdict: str | None = None
    sentinelone_verdict: str | None = None  # optional
    sophos_verdict: str | None = None  # optional
    symantec_verdict: str | None = None
    trendmicro_verdict: str | None = None

    def to_csv(self):
        return ','.join(str(getattr(self, f)) for f in self.model_fields)
