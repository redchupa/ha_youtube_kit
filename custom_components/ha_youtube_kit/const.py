"""Constants for YouTube Watch Kit."""

DOMAIN = "ha_youtube_kit"
VERSION = "1.0.19"

# Config / Option keys
CONF_COOKIES_TEXT = "cookies_text"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_DUPLICATE_MINUTES = "duplicate_minutes"
CONF_FETCH_RECOMMENDED = "fetch_recommended"
CONF_SCAN_INTERVAL_RECOMMENDED = "scan_interval_recommended"
CONF_SCAN_ALL_CHANNELS = "scan_all_channels"
CONF_NOTIFY_COOKIE_INVALID = "notify_cookie_invalid"
CONF_ADMIN_ONLY = "admin_only"
CONF_COOKIE_ROTATE_MINUTES = "cookie_rotate_minutes"
CONF_WEBHOOK_ID = "webhook_id"

# Defaults & anti-abuse bounds
DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 60
MAX_SCAN_INTERVAL = 300

DEFAULT_DUPLICATE_MINUTES = 5
MIN_DUPLICATE_MINUTES = 1
MAX_DUPLICATE_MINUTES = 60

DEFAULT_FETCH_RECOMMENDED = True
DEFAULT_SCAN_INTERVAL_RECOMMENDED = 1800
MIN_SCAN_INTERVAL_RECOMMENDED = 600
MAX_SCAN_INTERVAL_RECOMMENDED = 3600

DEFAULT_SCAN_ALL_CHANNELS = True
DEFAULT_NOTIFY_COOKIE_INVALID = True

# How often Home Assistant refreshes the Google cookies (RotateCookies).
# 0 turns it off: Home Assistant then never calls RotateCookies.
DEFAULT_COOKIE_ROTATE_MINUTES = 10
MIN_COOKIE_ROTATE_MINUTES = 0
MAX_COOKIE_ROTATE_MINUTES = 1440

# Pacing / rate-limit constants
SUBSCRIPTIONS_INTERVAL_SEC = 180
REFRESH_COOLDOWN_SEC = 600
COOKIE_RECOVERY_RETRY_SEC = 1800
RATE_LIMIT_BACKOFF_SEC = 300
MAX_INGEST_BYTES = 64 * 1024

# Storage paths (relative to HA config/.storage/<DOMAIN>/)
STORAGE_DIR_NAME = DOMAIN
COOKIES_FILENAME = "cookies.txt"
HISTORY_FILENAME = "history.json"
SUBSCRIPTIONS_FILENAME = "subscriptions.json"

# Panel
PANEL_URL = "ha-youtube-kit"
PANEL_TITLE = "YouTube Watch Kit"
PANEL_ICON = "mdi:youtube-subscription"

# Repairs issue ID
REPAIR_COOKIE_INVALID = "cookie_invalid"
