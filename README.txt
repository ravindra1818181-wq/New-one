HAPPY KEY BOT — PRODUCTION SETUP

Bot: Happy Key Bot
Username: @Happy_key_bot
Description: Most Trusted And Reliable Service
Tagline: Play To Win

SHOP FLOW
Shop Now -> API Service Name -> Plans

INTEGRATIONS
- Aditya Reseller API: enabled
- FamGateway: automatic payments
- MongoDB: required for persistent data

ADMIN
Admin Telegram ID: 8011742860
Order log channel: -1004293284683
Payment log channel: -1004293284683
Force-subscribe channel: https://t.me/happy_key_official

UI COLORS
- Blue: normal buttons, services and plans
- Green: Refer And Earn
- Red: Download All Files

VPS ENVIRONMENT VARIABLES
BOT_TOKEN=
MONGODB_URI=
FAMGATEWAY_API_KEY=
FAMGATEWAY_BASE_URL=https://famgateway.in
FAMGATEWAY_WEBHOOK_URL=https://YOUR-DOMAIN/webhooks/famgateway
ADITYA_RESELLER_ENABLED=true
ADITYA_RESELLER_API_KEY=
ADITYA_RESELLER_API_BASE_URL=https://adityareseller.shop/aditya/api/reseller
TELEGRAM_WEBHOOK_BASE_URL=
TELEGRAM_WEBHOOK_SECRET=
ADMIN_DASHBOARD_TOKEN=

SECURITY
Keep all secrets in VPS environment variables. Do not commit or publish the real token/API keys.
Telegram polling works without TELEGRAM_WEBHOOK_BASE_URL. Use a public HTTPS URL only when webhook delivery is required.
