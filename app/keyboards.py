from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from app.ui import button_text, button_custom_emoji
from app.db import settings, resolve_plan_price
import unicodedata

def _btn(text, data=None, url=None, style="primary", custom_emoji_id=None):
    """Create a Telegram button with the requested built-in background style.

    Telegram supports three predefined button styles: primary (blue),
    success (green), and danger (red). All normal buttons default to blue.
    """
    if custom_emoji_id not in (None, ""):
        try:
            custom_emoji_id = str(custom_emoji_id)
        except (TypeError, ValueError):
            custom_emoji_id = None

    return InlineKeyboardButton(text=text, callback_data=data, url=url, style=style, icon_custom_emoji_id=custom_emoji_id)

def _label(text, limit=28):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

def _wide_label(text, width=44):
    text = " ".join(str(text).split())
    if len(text) > width:
        text = text[: width - 1].rstrip() + "…"
    return text

def _service_label(text, min_width=None, max_width=None):
    """Pad only the four selected category labels to Carrom-Pool-like width.

    Telegram has no explicit inline-button pixel-width property. The client
    sizes a one-button row from its label, so equal invisible padding widens
    short labels while keeping the visible product name centered. The target
    is deliberately 36 display cells (about the width of the Carrom Pool
    reference), not an oversized full-screen label. Long names are never cut.
    """
    value = unicodedata.normalize("NFKC", str(text or ""))
    value = "".join(
        ch for ch in value
        if unicodedata.category(ch) != "Cf"
    )
    value = " ".join(value.split()).strip()

    target_width = 36
    padding = max(0, (target_width - len(value)) // 2)
    if padding:
        blank = chr(0x2800)  # Braille blank: real Unicode, visually empty.
        value = blank * padding + value + blank * padding
    return value


def _needs_wide_centered_products(category):
    key = " ".join(str(category or "").casefold().replace("&", "and").split())
    return (
        key == "mlbb"
        or "gbox" in key
        or "esing certificate" in key
        or "esign certificate" in key
        or "call of duty" in key
        or key == "pubg"
    )


def admin_commands_keyboard():
    """Use the real inline admin dashboard instead of a persistent reply keyboard.

    Each section opens its existing inline management submenu, so admins do not
    need a large grid of slash-command text buttons.
    """
    return admin_home()


def _ui_btn(key, data=None, url=None, style="primary"):
    return _btn(button_text(key), data, url, style, button_custom_emoji(key))

def main(reseller_enabled=True, active_reseller=False):
    # Home keyboard: green buttons as requested.
    # Home layout (exact order):
    # Shop Now — full width
    # My Profile | Add Balance
    # Ludo Spin — full width
    # All History | Referral
    # Upgrade to Reseller — full width
    # Tutorial | Support
    rows = [
        [_ui_btn("shop", "shop", style="success")],
        [_ui_btn("profile", "profile", style="success"), _ui_btn("addfund", "addfund", style="success")],
        [_ui_btn("ludo_spin", "ludo_spin", style="success")],
        [_ui_btn("orders", "orders", style="success"), _ui_btn("referral", "referral", style="success")],
    ]
    if reseller_enabled:
        if active_reseller:
            reseller_icon = button_custom_emoji("reseller")
            reseller_label = "Reseller Dashboard" if reseller_icon else "💎 Reseller Dashboard"
            rows.append([_btn(reseller_label, "reseller", style="success", custom_emoji_id=reseller_icon)])
        else:
            rows.append([_ui_btn("reseller", "reseller", style="success")])
    rows.append([_ui_btn("howto", "howto", style="success"), _ui_btn("support", "support", style="success")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def category_menu():
    from app.db import products
    import re
    explicit_doc = settings.find_one({"key": "categories"}) or {}
    explicit = [str(x).strip() for x in (explicit_doc.get("value") or []) if str(x).strip()] if isinstance(explicit_doc.get("value"), list) else []
    distinct_cats = [str(x).strip() for x in products.distinct("category") if str(x).strip()]
    ordered = []
    seen = set()
    for name in explicit + distinct_cats:
        key = name.casefold()
        if key in seen:
            continue
        if products.count_documents({"category": {"$regex": f"^{re.escape(name)}$", "$options": "i"}, "active": True}) > 0:
            seen.add(key)
            ordered.append(name)
    icons_doc = settings.find_one({"key": "category_icons"}) or {}
    icons = icons_doc.get("value") if isinstance(icons_doc.get("value"), dict) else {}
    rows = []
    for name in ordered:
        name = str(name)
        icon = icons.get(name, {}) if isinstance(icons.get(name, {}), dict) else {}
        emoji = str(icon.get("emoji") or "").strip()
        if name.strip().upper() == "ANDROID NON ROOT" and emoji == "📂":
            emoji = ""
        label = f"{emoji} {name}".strip()
        custom = str(icon.get("custom_emoji_id") or "").strip() or None
        rows.append([_btn(label, f"category:{name}", style="primary", custom_emoji_id=custom)])
    rows.append([_ui_btn("back_home", "home", style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def shop_services(items, back="shop", category=None):
    rows = []
    # One inline button per row. Telegram expands a single-button row to available width.
    for item in items:
        emoji = str(item.get("emoji") or "").strip()
        name = str(item.get("name") or "Product")
        label = f"{emoji} {name}".strip()
        # Only the four requested categories get width padding. Other product
        # keyboards keep their original plain labels and layout.
        item_category = category if category is not None else item.get("category")
        shown_label = _service_label(label) if _needs_wide_centered_products(item_category) else label
        rows.append([_btn(shown_label, f"service:{item['_id']}", style="success")])
    rows.append([_ui_btn("allfiles", url="https://t.me/happy_all_panel", style="success")])
    rows.append([_ui_btn("back_home", back, style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def category_services(items):
    return shop_services(items)

def add_fund():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_ui_btn("addfund_upi", "addfund_upi", style="success")],
        [_ui_btn("addfund_binance", "addfund_binance", style="success")],
        [_ui_btn("addfund_other", url="https://t.me/happy_huu", style="success")],
        [_ui_btn("back_home", "home", style="danger")],
    ])

def plans(items, back="shop", reseller=False, user_id=None):
    rows = []
    for p in items:
        shown_price = resolve_plan_price(p, telegram_id=user_id, reseller=reseller)
        if reseller:
            price_label = f"💎 ₹{float(shown_price):.2f}"
        else:
            price_label = f"₹{float(shown_price):.2f}"
        label = f"{_label(p.get('duration','Plan'), 18)} - {price_label}".strip()

        api_stock = p.get("api_stock")
        sold_out = False
        if api_stock is not None:
            try:
                if int(api_stock) <= 0:
                    label = f"{_label(p.get('duration','Plan'), 16)} - SOLD OUT"
                    sold_out = True
            except (TypeError, ValueError):
                pass

        rows.append([_btn(
            _wide_label(label, 44),
            f"plan:{p['_id']}" if not sold_out else f"soldout:{p['_id']}",
            style=None if sold_out else "success",
            custom_emoji_id="5382194935057372936"
        )])
    rows.append([_ui_btn("back_services", back, style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def payment(oid, reseller=False, back_data=None):
    rows = [
        [_ui_btn("pay_upi", f"fampay:{oid}", style="success")],
        [_ui_btn("pay_binance", f"binance:{oid}", style="success")],
        [_ui_btn("coupon", f"coupon:{oid}", style="success")]
    ]
    rows.append([_ui_btn("pay_balance", f"walletpay:{oid}", style="success")])
    rows.append([_ui_btn("back_shop", back_data or "back_shop", style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def fampay_payment(oid, checkout_url=None, back_data=None):
    rows=[]
    if checkout_url:
        rows.append([_ui_btn("open_payment", url=checkout_url, style="success")])
    rows.append([_ui_btn("check_payment", f"fampaycheck:{oid}", style="success")])
    rows.append([_btn("🔴 Back", back_data or f"back_payment:{oid}", style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def binance_payment(oid, kind="order", back_data=None):
    return InlineKeyboardMarkup(inline_keyboard=[
        [_ui_btn("binance_upload", f"binance_upload:{oid}:{kind}", style="success")],
        [_ui_btn("back_payment", back_data or f"back_payment:{oid}", style="danger")],
    ])
def force_channel(link, title=None):
    rows=[]
    if isinstance(link, (list, tuple)):
        for item in link:
            if isinstance(item, (list, tuple)):
                url, label = item[0], item[1] if len(item) > 1 else button_text("join_channel")
            else:
                url, label = item, button_text("join_channel")
            if url:
                rows.append([_btn(label, url=url, custom_emoji_id=button_custom_emoji("join_channel"))])
    elif link:
        rows.append([_btn(title or button_text("join_channel"), url=link, custom_emoji_id=button_custom_emoji("join_channel"))])
    rows.append([_ui_btn("verify_channel", "verify_force_channel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
def profile(reseller=False):
    rows=[[_ui_btn("wallet", "wallet")]]
    rows.append([_ui_btn("back_home", "home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
def orders_actions():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_ui_btn("shop", "shop")],
        [_ui_btn("back_home", "home")],
    ])
def reseller_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_ui_btn("reseller_upgrade_pay", "reseller_upgrade")],
        [_ui_btn("back_home", "home")]
    ])
def wallet():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_ui_btn("addbalance", "addbalance")],
        [_ui_btn("wallethistory", "wallethistory")],
        [_ui_btn("back_home", "home")]
    ])
def add_balance():
    return InlineKeyboardMarkup(inline_keyboard=[[_ui_btn("back_shop", "back_shop")]])
def howto(video_url=None):
    rows=[]
    if video_url: rows.append([_ui_btn("watch_tutorial", url=video_url)])
    rows.append([_ui_btn("back_home", "home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
def support():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_ui_btn("telegram_support", url="https://t.me/happy_huu", style="primary")],
        [_ui_btn("whatsapp_support", url="https://wa.me/+255711332178", style="success")],
        [_ui_btn("create_ticket", "create_ticket", style="primary")],
        [_ui_btn("back_home", "home", style="danger")]
    ])
def referral():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_ui_btn("share_referral", "refshare")],
        [_ui_btn("back_home", "home")]
    ])
def review(oid, kind="order"):
    prefix="approve" if kind=="order" else "approve_"+kind
    reject="reject" if kind=="order" else "reject_"+kind
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("✅ Approve",f"{prefix}:{oid}"), _btn("❌ Reject",f"{reject}:{oid}")]
    ])

def admin_home():
    """Inline dashboard with alternating two-button and full-width rows."""
    maint_doc = settings.find_one({"key": "maintenance_mode"}) or {}
    maint_on = bool(maint_doc.get("value", False))
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("📦 Products / Services", "adm_products"), _btn("📋 Plans", "adm_plans")],
        [_btn("🎨 Bot Content & Keyboard", "adm_content")],
        [_btn("💳 Payments", "adm_payments"), _btn("🧾 Orders", "adm_orders")],
        [_btn("✨ New Feature Content", "adm_feature_content")],
        [_btn("👥 Users", "adm_users"), _btn("💎 Resellers", "adm_resellers")],
        [_btn("👑 Admins", "adm_admins")],
        [_btn("🎟️ Coupons", "adm_coupons"), _btn("📊 Statistics", "adm_stats")],
        [_btn("🛡️ Power Admin", "poweradmin")],
        [_btn("🔌 API Setup", "adm_api"), _btn("📢 Channels / Logs", "adm_channels")],
        [_btn("⚙️ Settings", "adm_settings")],
        [_btn("💰 Wallet Management", "adm_wallet", style="success"), _btn("🏷️ Pricing Management", "adm_pricing", style="success")],
        [_btn("🟢 Maintenance Mode: ON" if maint_on else "🔴 Maintenance Mode: OFF", "adm_toggle_maintenance", style="danger" if maint_on else "primary")],
    ])


def admin_section_menu(section):
    menus = {
        "products": [
            [_btn("➕ Add Product", "adm_action:product_add", style="success"), _btn("📦 View Products", "adm_action:product_list")],
            [_btn("⬅️ Back to Admin Home", "admin_home", style="danger")],
        ],
        "plans": [
            [_btn("➕ Add Plan", "adm_action:plan_add", style="success"), _btn("📋 View Plans", "adm_action:plan_list")],
            [_btn("⬅️ Back to Admin Home", "admin_home", style="danger")],
        ],
        "orders": [
            [_btn("🧾 Recent Orders", "adm_action:order_list"), _btn("🔎 Find Order", "adm_action:order_find")],
            [_btn("⬅️ Back to Admin Home", "admin_home", style="danger")],
        ],
        "users": [
            [_btn("👥 Recent Users", "adm_action:user_list"), _btn("🔎 Find User", "adm_action:user_find")],
            [_btn("🚫 Block / Unblock User", "adm_action:user_block")],
            [_btn("⬅️ Back to Admin Home", "admin_home", style="danger")],
        ],
        "coupons": [
            [_btn("➕ Add Coupon", "adm_action:coupon_add", style="success"), _btn("🎟️ View Coupons", "adm_action:coupon_list")],
            [_btn("⬅️ Back to Admin Home", "admin_home", style="danger")],
        ],
    }
    return InlineKeyboardMarkup(inline_keyboard=menus.get(section, [[_btn("⬅️ Back", "admin_home", style="danger")]]))


def admin_wallet_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("➕ Add Balance", "adm_wallet:add", style="success")],
        [_btn("➖ Deduct Balance", "adm_wallet:deduct", style="danger")],
        [_btn("👁️ View User Balance", "adm_wallet:view", style="primary")],
        [_btn("📜 Wallet Transactions", "adm_wallet:tx", style="primary")],
        [_btn("⬅️ Back", "admin_home", style="danger")],
    ])

def admin_pricing_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("🌐 Global Pricing", "adm_pricing:global", style="primary")],
        [_btn("👤 Personal Custom Pricing", "adm_pricing:personal", style="success")],
        [_btn("♻️ Reset Personal Price", "adm_pricing:reset", style="danger")],
        [_btn("📊 View Pricing", "adm_pricing:view", style="primary")],
        [_btn("⬅️ Back", "admin_home", style="danger")],
    ])

def admin_payment_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("⚡ FamGateway Settings", "adm_pay:fam_settings", style="primary")],
        [_btn("⏳ Pending Payments", "adm_pay:pending", style="primary")],
        [_btn("🧾 Payment Transactions", "adm_pay:transactions", style="primary")],
        [_btn("✅ Verification Status", "adm_pay:status", style="success")],
        [_btn("⬅️ Back", "admin_home", style="danger")],
    ])
