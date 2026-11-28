# ============================================================
# HAPPY KEY BOT - runtime configuration
# ============================================================
# Credentials are supplied through VPS environment variables at runtime.
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
MONGODB_URI = os.getenv("MONGODB_URI", "")

# Everything below is already configured.
ADMIN_IDS = [8011742860]
MONGODB_DB = "happy_key_bot"

STORE_NAME = "Happy Key Bot"
STORE_DESCRIPTION = "Most Trusted And Reliable Service"
CURRENCY = "INR"
SUPPORT_USERNAME = "@happy_key_official"
UPI_ID = ""

# Automatic payment configuration
PAYMENT_METHODS = ["famgateway", "wallet"]  # FamGateway automatic UPI + reseller wallet.
FAMGATEWAY_API_KEY = os.getenv("FAMGATEWAY_API_KEY", "")
FAMGATEWAY_WEBHOOK_URL = os.getenv("FAMGATEWAY_WEBHOOK_URL", "")
FAMGATEWAY_BASE_URL = os.getenv("FAMGATEWAY_BASE_URL", "https://famgateway.in")
TELEGRAM_WEBHOOK_BASE_URL = os.getenv("TELEGRAM_WEBHOOK_BASE_URL", "")
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")

# Generic external service API integration
SERVICE_API_BASE_URL = os.getenv("SERVICE_API_BASE_URL", "")
SERVICE_API_KEY = os.getenv("SERVICE_API_KEY", "")
SERVICE_API_AUTH_HEADER = os.getenv("SERVICE_API_AUTH_HEADER", "X-API-Key")
SERVICE_API_SERVICES_PATH = os.getenv("SERVICE_API_SERVICES_PATH", "/services")
SERVICE_API_ORDER_PATH = os.getenv("SERVICE_API_ORDER_PATH", "/orders")
SERVICE_API_STATUS_PATH = os.getenv("SERVICE_API_STATUS_PATH", "/orders/{order_id}")

# Aditya Reseller API (credentials stay in VPS environment variables)
ADITYA_RESELLER_ENABLED = os.getenv("ADITYA_RESELLER_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
ADITYA_RESELLER_API_BASE_URL = os.getenv("ADITYA_RESELLER_API_BASE_URL", "https://adityareseller.shop/aditya/api/reseller")
ADITYA_RESELLER_API_KEY = os.getenv("ADITYA_RESELLER_API_KEY", "")

TUTORIAL_VIDEO_URL = ""
