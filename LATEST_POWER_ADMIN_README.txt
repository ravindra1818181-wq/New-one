HAPPY KEY BOT — LATEST POWER ADMIN BUILD

New:
- Plan emoji/custom emoji ID support from admin panel.
- Plan description field from admin panel.
- Product emoji/custom emoji ID + description management.
- Main menu/page descriptions and button labels/emoji/custom emoji IDs configurable from MongoDB.
- Content Center in Telegram admin panel.
- Runtime Admin Management: add/remove non-permanent admins from the admin panel.
- Permanent CONFIG.py ADMIN_IDS remain protected and cannot be removed from the panel.
- Dynamic admins are honored by the bot's admin checks and force-channel bypass.
- Custom Telegram keyboard icons use icon_custom_emoji_id.
- aiogram requirement updated to >=3.25,<4.

Deployment:
1. BACK UP your current live bot folder and CONFIG.py/.env.
2. Upload/replace the changed files from this archive.
3. Keep your existing CONFIG.py, .env and MongoDB URI/data.
4. Run:
   python -m py_compile app/ui.py app/keyboards.py app/states.py app/handlers/admin.py app/handlers/start.py app/handlers/shop.py
5. Restart your existing systemd service.
6. Open /admin and use 🎨 Bot Content and 👑 Admins.

Important:
- This build stores UI settings and runtime admin IDs in MongoDB.
- Adding an admin requires the target user's numeric Telegram ID.
- Permanent admins from CONFIG.py are not removable through the panel.
- Custom emoji keyboard icons require Telegram's eligibility for icon_custom_emoji_id.
