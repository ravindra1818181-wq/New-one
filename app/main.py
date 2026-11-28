import asyncio
import os
import uvicorn
import hashlib
from pathlib import Path
from datetime import timedelta
from aiogram import Bot, Dispatcher, BaseMiddleware
from aiogram.types import (
    FSInputFile, BotCommandScopeDefault,
    BotCommandScopeAllPrivateChats, BotCommandScopeAllGroupChats,
    BotCommandScopeChat,
)
from app.config import ADMIN_IDS, BOT_TOKEN, UPI_ID, TELEGRAM_WEBHOOK_BASE_URL, TELEGRAM_WEBHOOK_SECRET, DEFAULT_LOG_CHANNEL_LINK, DEFAULT_LOG_CHANNEL_ID, DEFAULT_FORCE_CHANNEL_LINK
from app.db import ping, settings, users, now, clear_all_product_descriptions, reset_catalog_once, seed_selected_29_once
from app.famgateway_handler import verify_pending_famgateway_payments
from app.handlers import start, shop, admin, user_commands
from app.ui import is_admin as ui_is_admin
from app.logging_utils import get_setting



class MaintenanceMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if get_setting("maintenance_mode", False):
            user = getattr(event, "from_user", None)
            if not (user and ui_is_admin(user.id, ADMIN_IDS)):
                if hasattr(event, "message") and hasattr(event, "data"):
                    await event.answer(
                        "🛠️ Bot is under maintenance. Contact Owner: @happy_huu",
                        show_alert=True,
                    )
                elif hasattr(event, "answer"):
                    await event.answer(
                        "🛠️ <b>BOT UNDER MAINTENANCE</b>\n\n"
                        "The bot is currently undergoing maintenance. Please try again later.\n\n"
                        "📩 <b>Contact Owner:</b> @happy_huu",
                        parse_mode="HTML",
                    )
                return
        return await handler(event, data)


async def ensure_payment_qr(bot):
    qr_path = Path(__file__).resolve().parents[1] / "assets" / "payment_qr.jpeg"
    if not qr_path.exists() or not ADMIN_IDS:
        return

    source_hash = hashlib.sha256(qr_path.read_bytes()).hexdigest()
    current = settings.find_one({"key": "upi_qr_source_hash"})
    stored_qr = settings.find_one({"key": "upi_qr_file_id"})
    settings.update_one(
        {"key": "upi_id"},
        {"$set": {"value": UPI_ID, "updated_at": now()}},
        upsert=True,
    )
    if current and current.get("value") == source_hash and stored_qr and stored_qr.get("value"):
        return

    message = await bot.send_photo(
        chat_id=ADMIN_IDS[0],
        photo=FSInputFile(str(qr_path)),
        caption="Payment QR updated. This image is now used for customer payments.",
    )
    settings.update_one(
        {"key": "upi_qr_file_id"},
        {"$set": {"value": message.photo[-1].file_id, "updated_at": now()}},
        upsert=True,
    )
    settings.update_one(
        {"key": "upi_qr_source_hash"},
        {"$set": {"value": source_hash, "updated_at": now()}},
        upsert=True,
    )

async def reseller_watchdog():
    while True:
        try:
            cutoff=now()-timedelta(days=30)
            users.update_many(
                {"reseller":True,
                 "$or":[{"last_service_purchase":{"$lt":cutoff}},
                        {"last_service_purchase":{"$exists":False},"reseller_since":{"$lt":cutoff}}]},
                {"$set":{"reseller":False,"reseller_downgraded_at":now(),"updated_at":now()}}
            )
        except Exception as e:
            print("Reseller watchdog:",e)
        await asyncio.sleep(21600)


async def famgateway_watchdog(bot):
    """Background automatic payment verification loop for orders, wallet top-ups, and reseller upgrades.
    Runs a 7-day catch-up pass on startup (to recover any already-paid pending upgrades/topups)
    followed by a 15-second continuous check."""
    first_pass = True
    while True:
        try:
            hours = 168 if first_pass else 24
            first_pass = False
            await verify_pending_famgateway_payments(bot, lookback_hours=hours)
        except Exception as exc:
            print("FamGateway watchdog:", exc)
        await asyncio.sleep(15)


async def main():
    if not BOT_TOKEN or BOT_TOKEN.startswith("PASTE_"):
        raise RuntimeError("Open CONFIG.py and add your new BotFather token.")
    ping()
    reset_catalog_once()
    seed_selected_29_once()
    clear_all_product_descriptions()
    settings.update_one({"key":"log_channel_link"},{"$setOnInsert":{"value":DEFAULT_LOG_CHANNEL_LINK,"updated_at":now()}},upsert=True)
    settings.update_one({"key":"log_channel_id"},{"$setOnInsert":{"value":DEFAULT_LOG_CHANNEL_ID,"updated_at":now()}},upsert=True)
    settings.update_one({"key":"force_channel_enabled"},{"$setOnInsert":{"value":True,"updated_at":now()}},upsert=True)
    settings.update_one({"key":"force_channel_link"},{"$setOnInsert":{"value":DEFAULT_FORCE_CHANNEL_LINK,"updated_at":now()}},upsert=True)
    settings.update_one({"key":"force_channel_id"},{"$setOnInsert":{"value":-1004293284683,"updated_at":now()}},upsert=True)
    bot = Bot(BOT_TOKEN)
    # Remove the old slash-command suggestion grid from Telegram's menu.
    # Admin navigation is now provided by the inline dashboard buttons.
    for command_scope in (
        BotCommandScopeDefault(),
        BotCommandScopeAllPrivateChats(),
        BotCommandScopeAllGroupChats(),
    ):
        try:
            await bot.delete_my_commands(scope=command_scope)
        except Exception as exc:
            print("Could not clear Telegram command menu for", command_scope, exc)
    # Some older builds registered a command list specifically for each admin
    # private chat; clear those overrides as well.
    for admin_id in ADMIN_IDS:
        try:
            await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=int(admin_id)))
        except Exception as exc:
            print("Could not clear admin-specific command menu:", admin_id, exc)
    from admin.server import app as admin_app
    admin_app.state.bot = bot
    # WEBHOOK_PORT remains a
    # supported override for local/Docker runs.
    webhook_port = int(os.getenv("PORT") or os.getenv("WEBHOOK_PORT", "8000"))
    webhook_host = os.getenv("WEBHOOK_HOST", "0.0.0.0")
    web_config = uvicorn.Config(admin_app, host=webhook_host, port=webhook_port, log_level="warning")
    web_server = uvicorn.Server(web_config)
    dp = Dispatcher()
    _maint_mw = MaintenanceMiddleware()
    dp.message.outer_middleware(_maint_mw)
    dp.callback_query.outer_middleware(_maint_mw)
    dp.include_router(start.router)
    dp.include_router(shop.router)
    dp.include_router(admin.router)
    dp.include_router(user_commands.router)
    # Expose the dispatcher to FastAPI so Telegram can deliver updates over HTTPS.
    admin_app.state.dp = dp
    admin_app.state.telegram_webhook_secret = TELEGRAM_WEBHOOK_SECRET

    watchdog=asyncio.create_task(reseller_watchdog())
    fam_watchdog=asyncio.create_task(famgateway_watchdog(bot))
    webhook_task=asyncio.create_task(web_server.serve())
    print("Happy Key Bot bot is running.")
    try:
        if TELEGRAM_WEBHOOK_BASE_URL:
            webhook_url = TELEGRAM_WEBHOOK_BASE_URL.rstrip('/') + "/webhooks/telegram"
            await bot.set_webhook(
                url=webhook_url,
                secret_token=TELEGRAM_WEBHOOK_SECRET or None,
                drop_pending_updates=False,
            )
            print("Telegram webhook enabled:", webhook_url)
            while True:
                await asyncio.sleep(3600)
        else:
            print("Telegram polling mode enabled (set TELEGRAM_WEBHOOK_BASE_URL to switch to webhook mode).")
            await dp.start_polling(bot)
    finally:
        watchdog.cancel()
        fam_watchdog.cancel()
        webhook_task.cancel()
        if TELEGRAM_WEBHOOK_BASE_URL:
            try:
                await bot.delete_webhook(drop_pending_updates=False)
            except Exception as e:
                print("Webhook cleanup:", e)
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
