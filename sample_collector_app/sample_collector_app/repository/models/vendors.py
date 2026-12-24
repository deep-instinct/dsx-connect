from enum import Enum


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
