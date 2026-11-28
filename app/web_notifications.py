from app.db import web_users, web_notifications, now


def notify_website(telegram_id, title, message, kind="info", event_key=None, order_id=None):
    """Mirror important bot events into the linked website notification inbox."""
    if not telegram_id:
        return False
    user = web_users.find_one({"telegram_id": telegram_id, "telegram_verified": True})
    if not user:
        return False
    document = {
        "web_user_id": user["_id"],
        "title": str(title)[:120],
        "message": str(message)[:500],
        "kind": str(kind)[:40],
        "order_id": order_id,
        "read": False,
        "source": "bot",
        "created_at": now(),
    }
    if event_key:
        document["event_key"] = str(event_key)
    try:
        web_notifications.insert_one(document)
        return True
    except Exception:
        # A duplicate event key means the same webhook/order was already mirrored.
        return False
