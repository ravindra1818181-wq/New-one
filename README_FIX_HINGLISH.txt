HAPPY KEYS callback/admin response fix

Patch contains:
- app/handlers/shop.py: acknowledges Shop/Category callback queries immediately;
  ignores only Telegram's harmless 'message is not modified' edit error.
- The /admin command bypass handler now replies clearly if the Telegram account
  is not in the configured admin list, instead of silently doing nothing.

Apply from /root/telegram-bot/v9-install:
1) Back up the file:
   mkdir -p /var/backups/happy-keys-fix
   cp app/handlers/shop.py /var/backups/happy-keys-fix/shop.py.$(date +%Y%m%d-%H%M%S)
2) Extract this ZIP into the project root:
   unzip -o /root/happykeys-callback-admin-fix.zip -d /root/telegram-bot/v9-install
3) Syntax check and restart:
   .venv/bin/python -m py_compile app/handlers/shop.py
   sudo systemctl restart happy-keys-bot.service
   sudo systemctl status happy-keys-bot.service --no-pager

No database, .env, CONFIG.py, products, users, orders, or payment data is changed.
If /admin replies that access is not enabled, add the correct Telegram numeric user ID
through the existing owner/admin configuration; this patch does not grant admin access.
