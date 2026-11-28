from html import escape
from app.db import settings, now


def get_setting(key, default=None):
    x = settings.find_one({"key": key})
    return x.get("value", default) if x else default


def set_setting(key, value):
    settings.update_one({"key": key}, {"$set": {"value": value, "updated_at": now()}}, upsert=True)


async def log_event(bot, title, details=""):
    """Send an operational event to the configured log channel when available."""
    chat_id = get_setting("log_channel_id", None)
    if not chat_id:
        return False
    try:
        text = f"📝 <b>{escape(str(title))}</b>"
        if details:
            text += f"\n\n{details}"
        await bot.send_message(chat_id, text, parse_mode="HTML", disable_web_page_preview=True)
        return True
    except Exception as exc:
        print("Log channel error:", exc)
        return False
