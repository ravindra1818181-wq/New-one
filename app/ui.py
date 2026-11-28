from time import monotonic
from app.db import settings, now

_UI_CACHE = {}
_UI_CACHE_SECONDS = 5

DEFAULT_BUTTONS = {
    "shop": {"label": "SHOP NOW", "emoji": "🛒", "custom_emoji_id": ""},
    "orders": {"label": "All History", "emoji": "🔑", "custom_emoji_id": ""},
    "profile": {"label": "My Profile", "emoji": "👤", "custom_emoji_id": ""},
    "reseller": {"label": "Upgrade to Reseller", "emoji": "⬆️", "custom_emoji_id": ""},
    "howto": {"label": "Tutorial", "emoji": "🎬", "custom_emoji_id": ""},
    "support": {"label": "Support", "emoji": "❓", "custom_emoji_id": ""},
    "referral": {"label": "Refer And Earn", "emoji": "🎁", "custom_emoji_id": ""},
    "wallet": {"label": "Wallet", "emoji": "💰", "custom_emoji_id": ""},
    "addbalance": {"label": "Add Balance", "emoji": "➕", "custom_emoji_id": ""},
    "addfund": {"label": "Add Fund", "emoji": "💰", "custom_emoji_id": ""},
    "ludo_spin": {"label": "Spin Ludo", "emoji": "🎲", "custom_emoji_id": ""},
    "wallethistory": {"label": "Wallet History", "emoji": "📜", "custom_emoji_id": ""},
    "allfiles": {"label": "All Files Download ↗", "emoji": "", "custom_emoji_id": ""},
    "back_home": {"label": "Main Menu", "emoji": "🏠", "custom_emoji_id": ""},
    "back_shop": {"label": "Back to Shop", "emoji": "⬅️", "custom_emoji_id": ""},
    "back_services": {"label": "Back to Services", "emoji": "⬅️", "custom_emoji_id": ""},
    "pay_upi": {"label": "Pay via UPI", "emoji": "💳", "custom_emoji_id": ""},
    "coupon": {"label": "Apply Coupon", "emoji": "🎟️", "custom_emoji_id": ""},
    "pay_balance": {"label": "Pay with Balance", "emoji": "💰", "custom_emoji_id": ""},
    "open_payment": {"label": "Open Secure Payment Page", "emoji": "🌐", "custom_emoji_id": ""},
    "check_payment": {"label": "Check Payment Status", "emoji": "🔄", "custom_emoji_id": ""},
    "cancel_payment": {"label": "Cancel Order", "emoji": "❌", "custom_emoji_id": ""},
    "watch_tutorial": {"label": "Watch Tutorial Video", "emoji": "▶️", "custom_emoji_id": ""},
    "contact_admin": {"label": "Contact Admin", "emoji": "💬", "custom_emoji_id": ""},
    "share_referral": {"label": "Share Referral Link", "emoji": "📤", "custom_emoji_id": ""},
    "join_channel": {"label": "Join Official Channel", "emoji": "📢", "custom_emoji_id": ""},
    "verify_channel": {"label": "Verify Membership", "emoji": "✅", "custom_emoji_id": ""},
    "reseller_upgrade_pay": {"label": "Pay ₹800 & Upgrade", "emoji": "💳", "custom_emoji_id": ""},
    "back_payment": {"label": "Back", "emoji": "🔴", "custom_emoji_id": ""},
    "pay_binance": {"label": "Pay With Binance", "emoji": "🟡", "custom_emoji_id": ""},
    "addfund_upi": {"label": "Pay With UPI", "emoji": "💳", "custom_emoji_id": ""},
    "addfund_binance": {"label": "Pay With Binance", "emoji": "🟡", "custom_emoji_id": ""},
    "addfund_other": {"label": "Other Method", "emoji": "🔗", "custom_emoji_id": ""},
    "binance_upload": {"label": "Add Payment Screenshot", "emoji": "📸", "custom_emoji_id": ""},
    "telegram_support": {"label": "Telegram Support", "emoji": "🔵", "custom_emoji_id": ""},
    "whatsapp_support": {"label": "WhatsApp", "emoji": "🟢", "custom_emoji_id": ""},
    "create_ticket": {"label": "Create Ticket", "emoji": "🎫", "custom_emoji_id": ""},
}

DEFAULT_PAGES = {
    "home": {"title": "HAPPY KEY BOT", "description":
        "<tg-emoji emoji-id='5312361253610475399'>🛒</tg-emoji> <b>Shop Now</b> : all key purchase & instantly delivery\n\n"
        "<tg-emoji emoji-id='4967667085606912536'>👤</tg-emoji> <b>My Profile</b> : check your account information\n\n"
        "<tg-emoji emoji-id='5278467510604160626'>💰</tg-emoji> <b>Add Balance</b> : deposit balance & secure service\n\n"
        "<tg-emoji emoji-id='6176966310920983412'>🔑</tg-emoji> <b>All History</b> : check all key purchase history\n\n"
        "<tg-emoji emoji-id='6147764669361692707'>🎁</tg-emoji> <b>Referral</b> : invite friends & earn rewards\n\n"
        "<tg-emoji emoji-id='5983495398788962050'>🎬</tg-emoji> <b>Tutorial</b> : view tutorial and work this bot\n\n"
        "<tg-emoji emoji-id='5436113877181941026'>❓</tg-emoji> <b>Support</b> : bot problem fixed for support admin\n\n"
        "✨ <b>Choose an option below</b>"},
    "shop": {"title": "HAPPY KEY — SHOP", "description": "Choose a product 👇"},
    "orders": {"title": "MY ORDERS", "description": "You haven't placed any orders yet.\n\nTap 🛒 Shop Now to get started!"},
    "profile": {"title": "MY PROFILE", "description": "Check your account information below."},
    "reseller": {"title": "UPGRADE TO RESELLER", "description":
        "🔥 <b>Benefits:</b>\n\n• Special reseller prices on ALL products\n\n"
        "• Priority support\n\n• Balance tracking dashboard\n\n"
        "💰 <b>One-time Investment:</b> ₹800"},
    "howto": {"title": "How to Buy — Happy Key Bot", "description":
        "1️⃣ Tap 🛒 <b>Shop Now</b>\n\n2️⃣ Pick your product & plan\n\n"
        "3️⃣ Scan the UPI QR or copy UPI ID\n\n4️⃣ Pay the <b>exact</b> amount shown (with paisa!)\n\n"
        "5️⃣ Tap ✅ <b>I Have Paid</b>\n\n6️⃣ Enter your UPI registered name / UTR\n\n"
        "7️⃣ Sit back — your key arrives in seconds! 🚀"},
    "support": {"title": "OFFICIAL SUPPORT CENTER", "description":
        "If you face any issues or have questions regarding our services, feel free to contact our expert team.\n\n"
        "├ ⏱ <b>Active Time:</b> 9 AM - 11 PM\n\n├ ✅ <b>Response:</b> Waiting 5-10 Minutes"},
    "referral": {"title": "REFER AND EARN", "description":
        "Share your referral link with friends and earn 5% of their completed purchase as credit."},
    "wallet": {"title": "RESELLER WALLET", "description":
        "Use your balance to buy services at reseller prices."},
    "wallethistory": {"title": "WALLET HISTORY", "description": "No wallet transactions yet."},
    "payment": {"title": "PAYMENT METHOD", "description": "Choose payment method 👇"},
    "addfund": {"title": "ADD FUND", "description": "💳 <b>Add money to your balance</b>\n\nChoose a payment method below. Your current balance is shown here."},
    "binance": {"title": "PAY WITH BINANCE", "description": "Send the required USDT to our Binance ID and upload your payment screenshot for manual verification."},
    "categories": {"title": "SHOP CATEGORIES", "description": "Choose a category to browse available products."},
    "ludo_spin": {"title": "LUDO SPIN", "description": "🎲 <b>Daily Ludo Spin</b>\n\nSpin once every 24 hours and win a reward. Your prize is added directly to your balance."},
    "ludo_denied": {"title": "SPIN NOT AVAILABLE", "description": "🚫 <b>Access denied.</b>\n\nYou can spin Ludo only once every 24 hours.\n\n⏳ Next spin in: {countdown}"},
    "ludo_result": {"title": "LUDO RESULT", "description": "🎲 <b>You rolled {value}!</b>\n\n🎁 Prize: <b>₹{prize:.2f}</b>\n💰 Balance: <b>₹{balance:.2f}</b>"},
    "binance_upload": {"title": "PAYMENT SCREENSHOT", "description": "📸 Upload your Binance payment screenshot. An admin will verify it manually."},
    "support_ticket": {"title": "CREATE SUPPORT TICKET", "description": "Describe your issue in one message. An admin will review and reply."},
}

def _read_map(key, default):
    cached = _UI_CACHE.get(key)
    if cached and monotonic() - cached[0] < _UI_CACHE_SECONDS:
        value = cached[1]
        return value.copy() if isinstance(value, dict) else default.copy()
    doc = settings.find_one({"key": key}) or {}
    value = doc.get("value")
    value = value.copy() if isinstance(value, dict) else default.copy()
    _UI_CACHE[key] = (monotonic(), value)
    return value.copy()

def button(key):
    data = DEFAULT_BUTTONS.get(key, {"label": key, "emoji": "", "custom_emoji_id": ""}).copy()
    saved = _read_map("ui_button_" + key, {})
    data.update({k: v for k, v in saved.items() if v is not None})

    # Preserve deliberate admin customizations, but transparently migrate the
    # old built-in labels/emojis to the new home-page wording.
    legacy_defaults = {
        "orders": {"label": "My Orders", "emoji": "📦"},
        "profile": {"label": "Profile", "emoji": "👤"},
        "reseller": {"label": "Upgrade To Reseller", "emoji": "💎"},
        "howto": {"label": "How To Use", "emoji": "📖"},
    }
    legacy = legacy_defaults.get(key)
    if legacy:
        if saved.get("label") == legacy["label"]:
            data["label"] = DEFAULT_BUTTONS[key]["label"]
        if saved.get("emoji") == legacy["emoji"]:
            data["emoji"] = DEFAULT_BUTTONS[key]["emoji"]
    return data

def button_text(key, fallback=None):
    b = button(key)
    label = str(b.get("label") or fallback or key)
    emoji = str(b.get("emoji") or "").strip()
    return f"{emoji} {label}".strip()

def button_custom_emoji(key):
    value = str(button(key).get("custom_emoji_id") or "").strip()
    return value or None

def page(key):
    data = DEFAULT_PAGES.get(key, {"title": key, "description": ""}).copy()
    saved = _read_map("ui_page_" + key, {})
    data.update({k: v for k, v in saved.items() if v is not None})
    return data

def page_title_html(key, fallback_title=None, fallback_emoji=""):
    p = page(key)
    title = str(p.get("title") or fallback_title or key)

    if p.get("raw_title_html"):
        return title

    # Pages that have a matching keyboard action always mirror that button's
    # Unicode/custom emoji. Admin changes therefore stay synchronized.
    page_button_keys = {
        "home": "back_home", "shop": "shop", "orders": "orders",
        "profile": "profile", "reseller": "reseller", "howto": "howto",
        "support": "support", "referral": "referral", "wallet": "wallet",
        "wallethistory": "wallethistory", "addfund": "addfund",
        "ludo_spin": "ludo_spin", "binance": "pay_binance",
        "binance_upload": "binance_upload",
    }
    linked_button = button(page_button_keys[key]) if key in page_button_keys else {}
    custom_id = str(linked_button.get("custom_emoji_id") or p.get("custom_emoji_id") or "").strip()
    emoji = str(linked_button.get("emoji") or p.get("emoji") or fallback_emoji or "").strip()

    if custom_id:
        fallback = emoji or "✨"
        return f'<tg-emoji emoji-id="{custom_id}">{fallback}</tg-emoji> <b>{title}</b>'

    if emoji:
        return f'{emoji} <b>{title}</b>'

    return f'<b>{title}</b>'

def set_button(key, **fields):
    current = button(key)
    current.update(fields)
    settings.update_one({"key": "ui_button_" + key},
                        {"$set": {"value": current, "updated_at": now()}}, upsert=True)
    _UI_CACHE.pop("ui_button_" + key, None)

def set_page(key, **fields):
    current = page(key)
    current.update(fields)
    settings.update_one({"key": "ui_page_" + key},
                        {"$set": {"value": current, "updated_at": now()}}, upsert=True)
    _UI_CACHE.pop("ui_page_" + key, None)

def reset_button(key):
    settings.delete_one({"key": "ui_button_" + key})
    _UI_CACHE.pop("ui_button_" + key, None)

def reset_page(key):
    settings.delete_one({"key": "ui_page_" + key})
    _UI_CACHE.pop("ui_page_" + key, None)

def dynamic_admin_ids():
    doc = settings.find_one({"key": "runtime_admin_ids"}) or {}
    value = doc.get("value", [])
    try:
        return {int(x) for x in value}
    except Exception:
        return set()

def all_admin_ids(static_ids):
    return set(static_ids) | dynamic_admin_ids()

def is_admin(uid, static_ids):
    return int(uid) in all_admin_ids(static_ids)

def add_admin(uid):
    ids = sorted(dynamic_admin_ids() | {int(uid)})
    settings.update_one({"key": "runtime_admin_ids"},
                        {"$set": {"value": ids, "updated_at": now()}}, upsert=True)

def remove_admin(uid):
    ids = sorted(dynamic_admin_ids() - {int(uid)})
    settings.update_one({"key": "runtime_admin_ids"},
                        {"$set": {"value": ids, "updated_at": now()}}, upsert=True)


# One-time premium content upgrade. The version marker prevents later restarts
# from overwriting changes an admin makes through Bot Content & Keyboard.
PREMIUM_CONTENT_VERSION = 5

# Verified Telegram custom emoji IDs already used by HAPPY KEY. Reusing this
# set keeps rendering reliable in titles, descriptions and inline keyboards.
ANIMATED_EMOJI_IDS = {
    "🛒": "5312361253610475399", "👤": "4967667085606912536",
    "💰": "5350452584119279096", "🔑": "6176966310920983412",
    "🎁": "6147764669361692707", "🎓": "5983495398788962050",
    "🛟": "5436113877181941026", "📦": "5258134813302332906",
    "💳": "5201873447554145566", "⏳": "5382194935057372936",
    "📸": "6123169616450555342", "🎉": "6123169616450555342",
    "✅": "6064568365404396804", "⚡": "6123040393769521180",
    "🔐": "6255861213721270794", "📅": "5274055917766202507",
    "🛍️": "5312361253610475399", "🗂️": "5312361253610475399",
    "💎": "5350452584119279096", "👛": "5350452584119279096",
    "📊": "5274055917766202507", "🟡": "5350452584119279096",
    "🎲": "6123040393769521180", "🎫": "6176966310920983412",
}

PREMIUM_BUTTON_ICONS = {
    "shop": "🛒", "orders": "🔑", "profile": "👤", "reseller": "💎",
    "howto": "🎓", "support": "🛟", "referral": "🎁", "wallet": "👛",
    "addfund": "💰", "ludo_spin": "🎲", "wallethistory": "📊",
    "pay_upi": "💳", "pay_binance": "🟡", "addfund_upi": "💳",
    "addfund_binance": "🟡", "binance_upload": "📸",
    "check_payment": "✅", "open_payment": "⚡", "create_ticket": "🎫",
    "back_home": "🛒",
}
PREMIUM_PAGES = {
    "home": {"title": "HAPPY KEY — PREMIUM STORE", "emoji": "💎", "description":
        "✨ <b>Welcome to HAPPY KEY</b>\n\n"
        "Your trusted destination for fast, secure and reliable digital services.\n\n"
        "🛒 <b>Shop Now</b> — Browse premium products\n"
        "👤 <b>My Profile</b> — View your account details\n"
        "💰 <b>Add Fund</b> — Add balance securely\n"
        "🔑 <b>All History</b> — Track your purchases\n"
        "🎁 <b>Refer & Earn</b> — Invite friends and earn rewards\n"
        "🛟 <b>Support</b> — Get assistance from our team\n\n"
        "⚡ <b>Fast delivery • Secure payments • Dedicated support</b>\n\nChoose an option below to continue."},
    "shop": {"title": "PREMIUM DIGITAL STORE", "emoji": "🛍️", "description":
        "Explore our carefully selected digital products and services.\n\n✅ Competitive pricing\n⚡ Fast fulfilment\n🛡️ Reliable service\n\nSelect a product to view available plans."},
    "categories": {"title": "SHOP CATEGORIES", "emoji": "🗂️", "description":
        "Find the right service quickly by choosing a category below.\n\nEach category contains its latest available products and plans."},
    "orders": {"title": "PURCHASE HISTORY", "emoji": "📦", "description":
        "Review your latest orders, delivery status and license details in one secure place.\n\nYour most recent purchases will appear below."},
    "profile": {"title": "MY ACCOUNT", "emoji": "👤", "description":
        "View your account information, membership status, balance and completed-order summary."},
    "payment": {"title": "SECURE CHECKOUT", "emoji": "💳", "description":
        "Choose your preferred payment method to complete this order.\n\n🔒 Your payment is processed securely. Please verify the order details before continuing."},
    "addfund": {"title": "ADD FUNDS", "emoji": "💰", "description":
        "Add money to your wallet using one of the secure methods below.\n\nYour balance will be updated after successful verification."},
    "binance": {"title": "PAY WITH BINANCE", "emoji": "🟡", "description":
        "Complete your payment securely with Binance Pay.\n\n1️⃣ Send the exact required amount\n2️⃣ Confirm the recipient details\n3️⃣ Upload a clear payment screenshot\n\nOur team will review your submission and update its status."},
    "binance_upload": {"title": "PAYMENT VERIFICATION", "emoji": "📸", "description":
        "Upload a clear, complete screenshot of your Binance payment.\n\nMake sure the payment amount and transaction status are visible for faster verification."},
    "reseller": {"title": "RESELLER MEMBERSHIP", "emoji": "💎", "description":
        "Unlock a professional reseller experience designed for regular buyers.\n\n✨ <b>Member benefits</b>\n• Exclusive reseller pricing\n• Dedicated wallet dashboard\n• Faster repeat ordering\n• Priority assistance\n\nReview the upgrade price below and continue when ready."},
    "wallet": {"title": "RESELLER WALLET", "emoji": "👛", "description":
        "Manage your reseller balance and use it for quick purchases at eligible reseller prices."},
    "wallethistory": {"title": "WALLET ACTIVITY", "emoji": "📊", "description":
        "Track wallet credits, purchases and adjustments with clear transaction records."},
    "referral": {"title": "REFER & EARN", "emoji": "🎁", "description":
        "Invite friends to HAPPY KEY and earn rewards when they complete eligible purchases.\n\nShare your personal referral link below and track your rewards from your account."},
    "howto": {"title": "HOW TO PLACE AN ORDER", "emoji": "🎓", "description":
        "1️⃣ Open <b>Shop Now</b>\n2️⃣ Choose a category, product and plan\n3️⃣ Review the price and select a payment method\n4️⃣ Complete the payment using the exact details shown\n5️⃣ Wait for verification and delivery\n\n🔐 Keep every delivered license key private."},
    "support": {"title": "PREMIUM SUPPORT CENTER", "emoji": "🛟", "description":
        "Need help with an order, payment or account feature? Our support team is ready to assist.\n\n🕘 <b>Support hours:</b> 9:00 AM – 11:00 PM\n⚡ <b>Typical response:</b> 5–10 minutes\n\nChoose a support channel below and describe your issue clearly."},
    "support_ticket": {"title": "CREATE SUPPORT TICKET", "emoji": "🎫", "description":
        "Send a clear description of your issue in one message. Include the relevant Order ID or Payment ID when available.\n\nOur team will review your ticket and respond as soon as possible."},
    "ludo_spin": {"title": "DAILY REWARD SPIN", "emoji": "🎲", "description":
        "Try your daily reward spin for a chance to receive a wallet bonus.\n\nYou can participate once every 24 hours. Tap the button below when you are ready."},
    "ludo_denied": {"title": "NEXT SPIN LOCKED", "emoji": "⏳", "description":
        "Your daily spin has already been used.\n\n⏳ <b>Next spin available in:</b> {countdown}\n\nReturn when the timer finishes to try again."},
    "ludo_result": {"title": "REWARD RESULT", "emoji": "🎉", "description":
        "🎲 <b>You rolled {value}!</b>\n\n🎁 Reward credited: <b>₹{prize:.2f}</b>\n💰 Updated balance: <b>₹{balance:.2f}</b>\n\nThank you for using HAPPY KEY."},
}

def _apply_premium_content_once():
    marker = settings.find_one({"key": "premium_content_version"}) or {}
    try:
        current_version = int(marker.get("value", 0) or 0)
    except (TypeError, ValueError):
        current_version = 0
    if current_version >= PREMIUM_CONTENT_VERSION:
        return
    def animated_html(value):
        result = str(value)
        for glyph, emoji_id in ANIMATED_EMOJI_IDS.items():
            result = result.replace(glyph, f'<tg-emoji emoji-id="{emoji_id}">{glyph}</tg-emoji>')
        return result

    for key, premium in PREMIUM_PAGES.items():
        existing = page(key)
        upgraded = premium.copy()
        upgraded["description"] = animated_html(upgraded.get("description", ""))
        title_glyph = str(upgraded.get("emoji") or "")
        if title_glyph in ANIMATED_EMOJI_IDS:
            upgraded["custom_emoji_id"] = ANIMATED_EMOJI_IDS[title_glyph]
        if key == "categories":
            upgraded["emoji"] = "🛒"
            upgraded["custom_emoji_id"] = "6093562529978522804"
        existing.update(upgraded)
        settings.update_one(
            {"key": "ui_page_" + key},
            {"$set": {"value": existing, "updated_at": now()}},
            upsert=True,
        )
        _UI_CACHE.pop("ui_page_" + key, None)
    for key, glyph in PREMIUM_BUTTON_ICONS.items():
        existing = button(key)
        # Keyboard shows one animated icon only. The normal Unicode glyph is
        # removed from the text to prevent a duplicated-emoji appearance.
        existing["emoji"] = ""
        existing["custom_emoji_id"] = ANIMATED_EMOJI_IDS[glyph]
        settings.update_one(
            {"key": "ui_button_" + key},
            {"$set": {"value": existing, "updated_at": now()}},
            upsert=True,
        )
        _UI_CACHE.pop("ui_button_" + key, None)
    settings.update_one(
        {"key": "premium_content_version"},
        {"$set": {"value": PREMIUM_CONTENT_VERSION, "updated_at": now()}},
        upsert=True,
    )

_apply_premium_content_once()
