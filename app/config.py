import os
from CONFIG import *

WEBSITE_API_BASE_URL = ""
WEBSITE_API_KEY = os.getenv("WEBSITE_API_KEY", "")

# Channel settings. A private invite link alone cannot be converted into a Telegram
# chat ID by the Bot API, so the log/force channel ID is captured from admin setup.
DEFAULT_LOG_CHANNEL_LINK = "https://t.me/happy_key_official"
DEFAULT_LOG_CHANNEL_ID = -1004293284683
DEFAULT_FORCE_CHANNEL_LINK = "https://t.me/happy_key_official"
