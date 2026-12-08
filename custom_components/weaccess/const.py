"""Constants for the WeAccess integration (prototype)."""

DOMAIN = "weaccess"
DEFAULT_BASE_URL = "https://api.weaccess.net/api"

CONF_BASE_URL = "base_url"
CONF_PARTNER_KEY = "partner_key"
CONF_API_KEY = "api_key"
CONF_SITE_ID = "site_id"

SCAN_INTERVAL_SECONDS = 120

# Options (set under the integration's "Configure").
OPT_REQUIRE_CODE = "require_code"
OPT_CODE_HASH = "code_hash"
OPT_CODE_SALT = "code_salt"
OPT_LOW_BATTERY = "low_battery_percent"
DEFAULT_LOW_BATTERY = 20
CODE_PATTERN = r"^[0-9]{4,8}$"

# Fired once per guest access, the first time its code opens a door.
EVENT_GUEST_ARRIVED = f"{DOMAIN}_guest_arrived"
