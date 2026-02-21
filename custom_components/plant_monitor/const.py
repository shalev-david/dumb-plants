"""Constants for the Plant Monitor integration."""

DOMAIN = "plant_monitor"

# Config keys
CONF_PLANT_PATH = "plant_path"
CONF_PLANT_NAME = "plant_name"
CONF_CLIMATE = "climate"
CONF_INDOOR_OUTDOOR = "indoor_outdoor"
CONF_DISPLAY_LABEL = "display_label"
CONF_HEMISPHERE = "hemisphere"
CONF_CLAUDE_API_KEY = "claude_api_key"
CONF_NOTIFICATION_COOLDOWN = "notification_cooldown"
CONF_SETUP_PATH = "setup_path"

# Setup paths
SETUP_PATH_IMPORT = "import_json"
SETUP_PATH_GENERATE = "generate_claude"

# Hemispheres
HEMISPHERE_NORTHERN = "northern"
HEMISPHERE_SOUTHERN = "southern"

# Seasons
SEASON_SPRING = "spring"
SEASON_SUMMER = "summer"
SEASON_AUTUMN = "autumn"
SEASON_WINTER = "winter"

# Sensor states
STATE_OK = "ok"
STATE_DUE_SOON = "due_soon"
STATE_OVERDUE = "overdue"
STATE_DORMANT = "dormant"
STATE_UNKNOWN = "unknown"

# Care types
CARE_WATERING = "watering"
CARE_PRUNING = "pruning"
CARE_FERTILIZING = "fertilizing"

# Event types
EVENT_WATERED = "watered"
EVENT_PRUNED = "pruned"
EVENT_FERTILIZED = "fertilized"
EVENT_CUSTOM = "custom"

EVENT_STATUS_CHANGED = "plant_monitor_status_changed"
EVENT_CLAUDE_RESPONSE = "plant_monitor_claude_response"

# Defaults
DEFAULT_NOTIFICATION_COOLDOWN = 24  # hours
DEFAULT_TOLERANCE_DAYS = 2
DEFAULT_MAX_EVENTS = 100

# Storage
STORAGE_VERSION = 1

# Schema
SCHEMA_VERSION = "1.0"

# Attributes
ATTR_ADJUSTED_INTERVAL = "adjusted_interval_days"
ATTR_MODIFIER_SUMMARY = "modifier_summary"
ATTR_LAST_EVENT_TIMESTAMP = "last_event_timestamp"
ATTR_LAST_CLAUDE_RESPONSE = "last_claude_response"
ATTR_LAST_CLAUDE_ERROR = "last_claude_error"
