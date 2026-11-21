DOMAIN = "deyecloud"

CONF_APP_ID          = "app_id"
CONF_APP_SECRET      = "app_secret"
CONF_EMAIL           = "email"
CONF_PASSWORD        = "password"
CONF_STATION_ID      = "station_id"
CONF_DEVICE_SN       = "device_sn"
CONF_RATED_POWER     = "rated_power"
CONF_REFRESH_INTERVAL = "refresh_interval"
CONF_PROFILE         = "profile"  # model profile id (profiles.py); options override data

DEFAULT_RATED_POWER      = 15000
DEFAULT_REFRESH_INTERVAL = 300  # seconds — telemetry poll, clock-aligned to 5-min marks
CONFIG_READ_INTERVAL     = 900  # seconds — work mode + TOU re-read (every 15 min)
# The live register read is a command through the Wi-Fi logger: keep it rare.
SETTINGS_READ_INTERVAL   = 21600  # seconds: live register re-read (every 6 h)
SETTINGS_RETRY_INTERVAL  = 1800   # seconds: wait after a failed live register read

TOKEN_TTL = 3000  # seconds — refresh after ~50 min

CONF_SERVER = "server"

# Deye Cloud regional API endpoints
SERVERS: dict[str, str] = {
    "Europe":   "https://eu1-developer.deyecloud.com/v1.0",
    "Americas": "https://us1-developer.deyecloud.com/v1.0",
    "Asia Pacific": "https://apc1-developer.deyecloud.com/v1.0",
}
DEFAULT_SERVER = "Europe"

DAYS = ["SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY"]

WORK_MODE_SELLING_FIRST = "SELLING_FIRST"
WORK_MODE_ZERO_EXPORT   = "ZERO_EXPORT_TO_CT"
WORK_MODE_ZERO_EXPORT_LOAD = "ZERO_EXPORT_TO_LOAD"
WORK_MODES = [WORK_MODE_ZERO_EXPORT, WORK_MODE_ZERO_EXPORT_LOAD, WORK_MODE_SELLING_FIRST]
ENERGY_PATTERN_LABELS = {
    "BATTERY_FIRST": "Battery First",
    "LOAD_FIRST":    "Load First",
}

SERVICE_SET_TOU_SCHEDULE = "set_tou_schedule"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"  # set_tou_schedule target

WORK_MODE_LABELS = {
    WORK_MODE_ZERO_EXPORT:   "Zero Export to CT",
    WORK_MODE_ZERO_EXPORT_LOAD: "Zero Export to Load",
    WORK_MODE_SELLING_FIRST: "Selling First",
}
