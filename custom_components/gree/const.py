"""Constants for the Gree ducted climate integration."""

from datetime import timedelta

DOMAIN = "gree"
DATA_COORDINATORS = "coordinators"
DATA_QUERY_TARGETS = "query_targets"
DATA_YAML_CONTROLLERS = "yaml_controllers"

CONF_TARGET_TEMP_STEP = "target_temp_step"
CONF_MIN_TEMP = "min_temp"
CONF_MAX_TEMP = "max_temp"
CONF_TEMP_SENSOR = "temp_sensor"
CONF_ENCRYPTION_KEY = "encryption_key"
CONF_UID = "uid"
CONF_ENCRYPTION_VERSION = "encryption_version"
CONF_DISABLE_AVAILABLE_CHECK = "disable_available_check"
CONF_MAX_ONLINE_ATTEMPTS = "max_online_attempts"
CONF_ZONE_ID = "zone_id"
CONF_MASTER = "master"
CONF_OPEN_ZONE_NAME = "open_zone_name"
CONF_OPEN_ZONE_ID = "open_zone_id"
CONF_ALWAYS_OPEN = "always_open"
CONF_DUCTED = "ducted_zone_control"
ZONE_SUBENTRY = "zone"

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

# Leave headroom on modules that drop or reset on oversized status requests.
MAX_STATUS_COLUMNS = 20
MAX_STATUS_BYTES = 512
MAX_PROPERTY_NAME_LENGTH = 64
MAX_QUERY_PROPERTIES = 32
QUERY_REQUEST_TIMEOUT = 3
QUERY_TOTAL_TIMEOUT = 30
MAX_QUERY_FAILURES = 5

# StTem is always relative to 16°C, independent of the allowed room targets.
SETPOINT_OFFSET_C = 16
MIN_TARGET_C = 16
MAX_TARGET_C = 30
TARGET_LIMIT_STEP_C = 0.5
DEFAULT_MIN_TEMP = 16
DEFAULT_MAX_TEMP = 21

# Off is a power change. The controller retains Mod while powered down.
MASTER_MODE_CODES = {"auto": 5, "cool": 1, "heat": 2, "dry": 3, "fan_only": 4}
MASTER_MODES_BY_CODE = {code: name for name, code in MASTER_MODE_CODES.items()}
MASTER_MODES_BY_CODE[0] = "auto"  # Legacy readback only.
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
TURBO_SPEED = FAN_MODES.index("Turbo")

# Each sub-unit needs its own Pow read. Include the room's mode, setpoint
# and precision together so a separate gateway request is unnecessary.
MASTER_STATUS_COLUMNS = (
    "Pow", "Mod", "WdSpd", "Quier", "TemUnit", "VavleAllOn",
    "EnSvSt", "HeatSvStTemMax", "CoolSvStTemMin", "CSvStTemMinFlg", "HSvStTemMaxFlg",
    "AllErr", "OMod", "LowDeHumi", "Demand", "InProtocol",
)
ZONE_STATUS_COLUMNS = ("Pow", "Mod", "StTem", "StFahFlg", "TemUnit", "VavleAllOn")

# Keep core controls available when firmware omits optional columns.
MASTER_REQUIRED_COLUMNS = frozenset({"Pow", "Mod", "WdSpd", "Quier"})
ZONE_REQUIRED_COLUMNS = frozenset({"Pow", "StTem"})

GCM_IV = b"\x54\x40\x78\x44\x49\x67\x5a\x51\x6c\x5e\x63\x13"
GCM_AAD = b"qualcomm-test"
GENERIC_ECB_KEY = b"a3K8Bx%2r8Y7#xDh"
GENERIC_GCM_KEY = b"{yxAHAY_Lm6pbC/<"
