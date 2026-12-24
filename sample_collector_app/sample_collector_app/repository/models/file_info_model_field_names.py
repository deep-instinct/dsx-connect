"""Sample Collector metadata schemas, retained from the SEScripts repository clients."""

from enum import Enum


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


    def to_csv(self):
        return ','.join(str(getattr(self, f)) for f in self.model_fields)
