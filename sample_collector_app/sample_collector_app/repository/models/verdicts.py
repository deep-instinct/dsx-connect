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
