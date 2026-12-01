"""Constants for the Gree ducted climate integration."""

from datetime import timedelta

DOMAIN = "gree"
DATA_COORDINATORS = "coordinators"
DATA_QUERY_TARGETS = "query_targets"

DEFAULT_NAME = "Gree Ducted Heatpump Zone"
DEFAULT_PORT = 7000
DEFAULT_TIMEOUT = 3
DEFAULT_TARGET_TEMP_STEP = 1
DEFAULT_MAX_ONLINE_ATTEMPTS = 3

POLL_INTERVAL = timedelta(seconds=30)
POLL_GAP_SECONDS = 0.25
POLL_RETRIES = 1
COMMAND_VERIFY_DELAY_SECONDS = 1
STALE_KEY_FAILURE_POLLS = 3

# The deployed controller accepts this count in its normal poll. Never probe
# larger counts automatically; also bound the actual UTF-8 status JSON size.
MAX_STATUS_COLUMNS = 22
MAX_STATUS_BYTES = 512
MAX_PROPERTY_NAME_LENGTH = 64
MAX_QUERY_PROPERTIES = 32
QUERY_REQUEST_TIMEOUT = 3
QUERY_TOTAL_TIMEOUT = 30
MAX_QUERY_FAILURES = 5

MIN_TEMP = 16
MAX_TEMP = 21

HVAC_MODES = ["auto", "cool", "heat", "dry", "fan_only", "off"]
SLAVE_HVAC_MODES = ["off", "auto"]
FAN_MODES = [
    "Auto",
    "Low",
    "Medium-Low",
    "Medium",
    "Medium-High",
    "High",
    "Turbo",
    "Quiet",
]

DUCTED_STATUS_COLUMNS = (
    "Pow",
    "Mod",
    "StTem",
    "WdSpd",
    "EnSvSt",
    "StFahFlg",
    "ColdMod",
    "HeatSvStTemMax",
    "CoolSvStTemMin",
    "TemUnit",
    "IndoorType",
    "OMod",
    "LowDeHumi",
    "Quier",
    "RmType",
    "RmNum",
    "VavleAllOn",
    "CSvStTemMinFlg",
    "HSvStTemMaxFlg",
    "AllErr",
    "InProtocol",
    "Demand",
)

MASTER_REQUIRED_COLUMNS = frozenset({"Pow", "Mod", "WdSpd", "Quier"})
ZONE_REQUIRED_COLUMNS = frozenset({"Pow", "StTem"})

GCM_IV = b"\x54\x40\x78\x44\x49\x67\x5a\x51\x6c\x5e\x63\x13"
GCM_AAD = b"qualcomm-test"
GENERIC_ECB_KEY = b"a3K8Bx%2r8Y7#xDh"
GENERIC_GCM_KEY = b"{yxAHAY_Lm6pbC/<"
