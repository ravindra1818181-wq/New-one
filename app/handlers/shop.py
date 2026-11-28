import asyncio
from html import escape
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message, FSInputFile
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from bson import ObjectId
import uuid
import re
from time import monotonic
from pathlib import Path
from app.config import UPI_ID
from app.db import (
    products, plans, orders, payments, users, coupons, wallet_transactions,
    reseller_payments, settings, now, binance_payments, resolve_plan_price, sync_user_wallet,
)
from app.integrations.aditya_api import configured as aditya_configured
from app.integrations.banti_api import configured as banti_configured
from app.keyboards import shop_services, plans as plans_kb, payment, fampay_payment, main, add_balance, category_menu, binance_payment, add_fund
from app.states import CouponApply, WalletTopup, ResellerUpgrade, ApiAndroidID, BinancePayment
from app.coupons import calculate_coupon
from app.referrals import reserve_credit, release_credit, reward_referrer
from app.fulfillment import fulfill_order
from app.logging_utils import log_event
from app.famgateway import create_payment, verify_payment, configured, poll_payment, is_payment_success
from app.famgateway_handler import confirm_famgateway_payment
from app.ui import page, button_text, page_title_html

def custom_emoji(emoji_id, fallback):
    """Telegram custom emoji HTML with visible fallback."""
    emoji_id = str(emoji_id or "").strip()
    if emoji_id.isdigit():
        return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'
    return fallback

router=Router()


def _all_products_kb():
    rows = list(products.find({"active": True}, {"name": 1, "emoji": 1, "custom_emoji_id": 1}))
    rows.sort(key=lambda row: str(row.get("name") or "").casefold())
    return shop_services(rows[:100], back="home")


def _back_to_products(p):
    return "shop"


# Admin commands must bypass any active user FSM state. The shop router is included
# before the admin router, so this guard prevents states such as WalletTopup.amount
# from consuming /admin or /poweradmin as an amount.
@router.message(Command("admin", "poweradmin", "power_admin", "poweradminpanel"))
async def admin_command_bypass(m: Message, state: FSMContext):
    from app.ui import is_admin as ui_is_admin
    from app.config import ADMIN_IDS
    if not ui_is_admin(m.from_user.id, ADMIN_IDS):
        return
    await state.clear()
    from app.handlers.admin import dashboard, power_admin
    if (m.text or "").split()[0].lstrip("/").lower() == "admin":
        await dashboard(m, state)
    else:
        await power_admin(m, admin_id=m.from_user.id)

_payment_watchers = set()
_shop_cache = {"at": 0.0, "rows": []}

def active_shop_products():
    """Keep the hot Shop Now path fast without hiding catalog changes for long."""
    if monotonic() - _shop_cache["at"] < 3:
        return [dict(row) for row in _shop_cache["rows"]]
    rows = list(
        products.find(
            {"active": True},
            {"name": 1, "emoji": 1, "custom_emoji_id": 1}
        )
    )
    rows.sort(key=lambda row: str(row.get("name") or "").casefold())
    rows = rows[:100]
    _shop_cache.update(at=monotonic(), rows=rows)
    return [dict(row) for row in rows]

def setting(key, default=None):
    x=settings.find_one({"key":key}); return x["value"] if x else default
def is_reseller(uid):
    u=users.find_one({"telegram_id":uid},{"reseller":1}); return bool(u and u.get("reseller"))
def upi(): return setting("upi_id",UPI_ID)

def binance_id(): return str(setting("binance_id", "997428786") or "")
def binance_rate():
    try: return float(setting("binance_rate_inr", 90) or 90)
    except (TypeError, ValueError): return 90.0
def binance_rate_text():
    rate = binance_rate()
    return "\n".join(f"{amount} USDT = ₹{rate * amount:.2f}" for amount in (1, 2, 5, 7, 10))

async def send_api_service_plans(bot, chat_id, user_id, api_service_id):
    """Open a product's plan page from a Telegram /start deep link using API Service ID or Object ID."""
    raw_id = str(api_service_id or "").strip()
    if not raw_id or len(raw_id) > 60:
        await bot.send_message(chat_id, "❌ This product link is invalid.")
        return False

    p = None
    # 1. Check explicit oid_<24hex>
    if raw_id.startswith("oid_"):
        oid_text = raw_id[4:]
        if re.fullmatch(r"[0-9a-fA-F]{24}", oid_text):
            try:
                p = products.find_one({"_id": ObjectId(oid_text), "active": True})
            except Exception:
                p = None

    # 2. Check API Service ID / Product ID / Slug / PanelStore PID on products
    if not p:
        candidates = [raw_id]
        if raw_id.isdigit():
            candidates.append(int(raw_id))
        p = products.find_one({
            "active": True,
            "$or": [
                {"api_service_id": {"$in": candidates}},
                {"api_product_id": {"$in": candidates}},
                {"api_product_slug": raw_id},
                {"panelstore_pid": {"$in": candidates}},
            ],
        })

    # 3. Check API Service ID / PanelStore PID on plans (for grouped PanelStore products)
    if not p:
        candidates = [raw_id]
        if raw_id.isdigit():
            candidates.append(int(raw_id))
        pl_match = plans.find_one({
            "active": True,
            "$or": [
                {"api_service_id": {"$in": candidates}},
                {"panelstore_pid": {"$in": candidates}},
            ],
        })
        if pl_match and pl_match.get("product_id"):
            p = products.find_one({"_id": pl_match["product_id"], "active": True})

    # 4. Fallback: raw 24-hex ObjectId for product or plan
    if not p and re.fullmatch(r"[0-9a-fA-F]{24}", raw_id):
        try:
            oid_obj = ObjectId(raw_id)
            p = products.find_one({"_id": oid_obj, "active": True})
            if not p:
                pl_match = plans.find_one({"_id": oid_obj, "active": True})
                if pl_match and pl_match.get("product_id"):
                    p = products.find_one({"_id": pl_match["product_id"], "active": True})
        except Exception:
            p = None

    if not p:
        await bot.send_message(
            chat_id,
            "❌ This product is unavailable or the Service ID is incorrect.",
            reply_markup=_all_products_kb(),
        )
        return False

    reseller = is_reseller(user_id)
    product_plans = list(plans.find({"product_id": p["_id"], "active": True}))
    product_plans.sort(
        key=lambda row: (
            resolve_plan_price(row, telegram_id=user_id, reseller=reseller),
            int(row.get("api_duration_days", 0) or 0),
        )
    )

    product_emoji_id = str(p.get("custom_emoji_id") or "").strip()
    product_fallback = "📦"
    if product_emoji_id:
        try:
            stickers = await bot.get_custom_emoji_stickers(
                custom_emoji_ids=[product_emoji_id]
            )
            if stickers and stickers[0].emoji:
                product_fallback = stickers[0].emoji
        except Exception:
            pass
    product_title_icon = custom_emoji(product_emoji_id, product_fallback)

    if not product_plans:
        await bot.send_message(
            chat_id,
            f"{product_title_icon} <b>{escape(str(p['name']))}</b>\n\n"
            "No plans are available yet.",
            reply_markup=_all_products_kb(),
            parse_mode="HTML",
        )
        return False

    text = (
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"{product_title_icon} <b>{escape(str(p['name']))}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Choose a plan 👇"
    )
    await bot.send_message(
        chat_id,
        text,
        reply_markup=plans_kb(product_plans, back=_back_to_products(p), reseller=reseller, user_id=user_id),
        parse_mode="HTML",
    )
    return True

async def _watch_payment(bot, chat_id, oid, fam_oid, payment_message_id=None):
    fam_oid = str(fam_oid or "").strip()
    if not fam_oid or fam_oid in _payment_watchers:
        return
    _payment_watchers.add(fam_oid)
    try:
        async def on_success(data):
            current = payments.find_one({"famgateway_order_id": fam_oid})
            if not current:
                current = reseller_payments.find_one({"famgateway_order_id": fam_oid})
            if not current or current.get("status") not in {"created", "pending", "awaiting_payment", "paid"}:
                return
            ok, msg = await confirm_famgateway_payment(bot, fam_oid, data or {})
            if ok:
                if payment_message_id:
                    try:
                        await bot.delete_message(
                            chat_id=chat_id,
                            message_id=payment_message_id
                        )
                    except Exception as delete_error:
                        print("Could not delete payment message:", delete_error)
                return
            else:
                await bot.send_message(
                    chat_id,
                    f"⚠️ Payment received, but confirmation needs attention: {msg}",
                )

        await poll_payment(fam_oid, on_success, max_seconds=600)
    finally:
        _payment_watchers.discard(fam_oid)

async def send_payment_qr(bot, chat_id, details):
    caption = f"{details}\n\n🔗 UPI ID: <code>{upi()}</code>"
    qr = setting("upi_qr_file_id", "")
    if qr:
        try:
            await bot.send_photo(chat_id, qr, caption=caption, parse_mode="HTML")
            return
        except Exception:
            pass
    path = Path(__file__).resolve().parents[1] / "assets" / "payment_qr.jpeg"
    if path.exists():
        await bot.send_photo(
            chat_id, FSInputFile(str(path)), caption=caption, parse_mode="HTML"
        )

@router.callback_query(F.data=="shop")
async def shop_view(c):
    rows = list(products.find(
        {"active": True},
        {"name": 1, "emoji": 1, "custom_emoji_id": 1}
    ))
    rows.sort(key=lambda row: str(row.get("name") or "").casefold())
    rows = rows[:100]
    if not rows:
        await c.message.edit_text(
            "━━━━━━━━━━━━━━━━━━━━\n<tg-emoji emoji-id=\"6093562529978522804\">🛒</tg-emoji> <b>SHOP PRODUCTS</b>\n━━━━━━━━━━━━━━━━━━━━\n\nNo products are available right now.",
            reply_markup=shop_services([], back="home"),
            parse_mode="HTML",
        )
        return await c.answer()
    await c.message.edit_text(
        "━━━━━━━━━━━━━━━━━━━━\n<tg-emoji emoji-id=\"6093562529978522804\">🛒</tg-emoji> <b>SHOP PRODUCTS</b>\n━━━━━━━━━━━━━━━━━━━━\n\nChoose a product 👇",
        reply_markup=shop_services(rows, back="home"),
        parse_mode="HTML",
    )
    await c.answer()

@router.callback_query(F.data.startswith("category:"))
async def category_view(c):
    await shop_view(c)

@router.callback_query(F.data.startswith("service:"))
async def service(c):
    try:p=products.find_one({"_id":ObjectId(c.data.split(":",1)[1]),"active":True})
    except:p=None
    if not p:return await c.answer("Service unavailable.",show_alert=True)
    reseller = is_reseller(c.from_user.id)
    ps = list(plans.find({"product_id": p["_id"], "active": True}))

    ps.sort(
        key=lambda x: (
            resolve_plan_price(x, telegram_id=c.from_user.id, reseller=reseller),
            int(x.get("api_duration_days", 0) or 0)
        )
    )

    product_emoji_id = str(p.get("custom_emoji_id") or "").strip()
    product_fallback = "📦"

    if product_emoji_id:
        try:
            stickers = await c.bot.get_custom_emoji_stickers(
                custom_emoji_ids=[product_emoji_id]
            )
            if stickers and stickers[0].emoji:
                product_fallback = stickers[0].emoji
        except Exception:
            pass

    product_title_icon = custom_emoji(
        product_emoji_id,
        product_fallback
    )

    if not ps:
        return await c.message.edit_text(
            f"{product_title_icon} <b>{escape(str(p['name']))}</b>\n\n"
            "No plans are available yet.",
            reply_markup=shop_services([p], back=_back_to_products(p), category=p.get("category")), parse_mode="HTML")
    text=("━━━━━━━━━━━━━━━━━━━━\n"
          f"{product_title_icon} <b>{escape(str(p['name']))}</b>\n"
          "━━━━━━━━━━━━━━━━━━━━\n\n"
          "Choose a plan 👇")
    await c.message.edit_text(
        text,
        reply_markup=plans_kb(ps, back=_back_to_products(p), reseller=reseller, user_id=c.from_user.id),
        parse_mode="HTML",
    )
    await c.answer()

@router.callback_query(F.data.startswith("plan:"))
async def plan_select(c,state:FSMContext):
    try:pl=plans.find_one({"_id":ObjectId(c.data.split(":",1)[1]),"active":True}); p=products.find_one({"_id":pl["product_id"],"active":True}) if pl else None
    except:pl=p=None
    if not pl or not p:return await c.answer("Plan unavailable.",show_alert=True)

    if p.get("api_provider") in ("aditya", "panelstore", "banti") or pl.get("api_provider") in ("aditya", "panelstore", "banti") or p.get("delivery_type") == "api":
        api_stock = None if pl.get("provider_options") else pl.get("api_stock")
        if api_stock is not None:
            try:
                if int(api_stock) <= 0:
                    return await c.answer(
                        "❌ This plan is currently OUT OF STOCK.",
                        show_alert=True
                    )
            except (TypeError, ValueError):
                pass

    from app import providers as _prov
    _has_options = bool(_prov.router.options_for_plan(pl, _prov.banti_usd_rate()))
    chosen = _prov.select_for_plan(pl) if _has_options else None
    if _has_options and not chosen:
        return await c.answer("This plan is temporarily unavailable. Please try another plan or contact support.", show_alert=True)
    selected_provider = (chosen or {}).get("provider") or pl.get("api_provider") or p.get("api_provider")
    if not _has_options and selected_provider == "aditya" and _prov._get("aditya_hidden", False):
        return await c.answer("This plan is temporarily unavailable.", show_alert=True)
    if not _has_options and (selected_provider == "aditya" or p.get("delivery_type") == "api") and not aditya_configured():
        return await c.answer("This API service is not configured yet. Ask the admin.", show_alert=True)
    reseller=is_reseller(c.from_user.id)
    price=resolve_plan_price(pl, telegram_id=c.from_user.id, reseller=reseller)
    referral_discount = reserve_credit(c.from_user.id, price)
    final_price = round(price - referral_discount, 2)
    oid="SH-"+uuid.uuid4().hex[:10].upper()
    orders.insert_one({"order_id":oid,"telegram_id":c.from_user.id,"username":c.from_user.username or "",
      "product_id":p["_id"],"product_name":p["name"],"plan_id":pl["_id"],"duration":pl["duration"],
      "amount":price,"final_amount":final_price,"discount":referral_discount,
      "referral_discount":referral_discount,"status":"awaiting_payment","created_at":now(),"updated_at":now()})
    await log_event(c.bot,"New service order",f"🆔 Order: <code>{oid}</code>\n👤 User: <code>{c.from_user.id}</code>\n📦 {p['name']} • {pl['duration']}\n💰 Customer price: ₹{final_price:.2f}")
    if chosen or p.get("api_provider") in ("aditya", "panelstore", "banti") or pl.get("api_provider") in ("aditya", "panelstore", "banti") or p.get("delivery_type") == "api":
        provider = (chosen or {}).get("provider") or pl.get("api_provider") or p.get("api_provider") or "aditya"
        fields = {"api_provider":provider, "api_cost":float(pl.get("api_cost",p.get("api_cost",0)) or 0),
                  "profit_percent":float(pl.get("profit_percent",p.get("profit_percent",0)) or 0),
                  "quantity":1,"updated_at":now()}
        if provider == "banti":
            fields.update({"banti_product_id":pl.get("banti_product_id"),"banti_duration":pl.get("banti_duration",pl.get("duration")),"api_requires_android_id":bool(pl.get("api_requires_android_id",False))})
        elif provider == "panelstore":
            fields["panelstore_pid"] = pl.get("panelstore_pid", p.get("panelstore_pid"))
        else:
            fields.update({"api_product_id":p.get("api_product_id"), "api_product_slug":p.get("api_product_slug"),
                           "api_service_id":p.get("api_service_id"),
                           "api_requires_android_id":bool(pl.get("api_requires_android_id",p.get("api_requires_android_id",False)))})
        if chosen:
            fields.update(_prov.router.order_fields(chosen))
        orders.update_one({"order_id":oid},{"$set":fields})
        if bool(chosen.get("requires_android_id") if chosen else pl.get("api_requires_android_id",p.get("api_requires_android_id",False))):
            await c.message.edit_text(
                f"📱 <b>{p['name']}</b>\n\n"
                "This service is device-bound.\n\n"
                "Send your <b>Android ID</b> (4–64 characters).\n\n"
                "Your Android ID is used only to generate this key.",
                parse_mode="HTML")
            await state.set_state(ApiAndroidID.value)
            await state.update_data(api_order_id=oid)
            return await c.answer()
    paypg = page("payment")
    pay_title = paypg.get("title", "PAYMENT METHOD")

    product_emoji_id = str(p.get("custom_emoji_id") or "").strip()

    product_fallback = "📦"
    if product_emoji_id:
        try:
            stickers = await c.bot.get_custom_emoji_stickers(
                custom_emoji_ids=[product_emoji_id]
            )
            if stickers and stickers[0].emoji:
                product_fallback = stickers[0].emoji
        except Exception:
            pass

    payment_icon = custom_emoji("5350452584119279096", "💰")
    product_icon = custom_emoji(product_emoji_id, product_fallback)
    duration_icon = custom_emoji("5382194935057372936", "⏱️")
    price_icon = custom_emoji("5350452584119279096", "💰")

    referral_line = (
        f"🎁 <b>Referral credit:</b> -₹{referral_discount:.2f}\n"
        if referral_discount else ""
    )

    text = (
        "____________________\n\n"
        f"{payment_icon} <b>{pay_title}</b>\n\n"
        "____________________\n\n"
        f"{product_icon} <b>Product:</b> {p['name']}\n"
        f"{duration_icon} <b>Duration:</b> {pl['duration']}\n"
        f"{price_icon} <b>Price:</b> ₹{price:.2f}\n"
        f"{referral_line}"
        "Choose payment method 👇"
    )
    await c.message.edit_text(text, reply_markup=payment(oid, reseller, back_data=f"back_plan:{oid}"), parse_mode="HTML")
    await c.answer()

async def _start_famgateway_payment(bot, chat_id, oid, amount, kind="order"):
    if not configured():
        raise RuntimeError("FamGateway is not configured. Open /admin → Payments → FamGateway Settings.")
    data = await create_payment(float(amount))
    fam_oid = str(data.get("order_id", "")).strip()
    payable = data.get("payable_amount", data.get("amount"))
    if not fam_oid or payable is None:
        raise RuntimeError("FamGateway returned an incomplete payment response.")
    record = {
        "famgateway_order_id": fam_oid,
        "famgateway_payable_amount": float(payable),
        "famgateway_qr_url": data.get("qr_url", ""),
        "famgateway_upi_intent": data.get("upi_intent", ""),
        "famgateway_expires_at": data.get("expires_at_ist", ""),
        "payment_method": "famgateway",
        "updated_at": now(),
    }
    if kind == "order":
        payments.update_many({"order_id": oid, "status": {"$in": ["created", "pending"]}}, {"$set": {"status": "cancelled", "updated_at": now()}})
        payments.update_one(
            {"order_id": oid},
            {"$set": {**record, "order_id": oid, "status": "created", "created_at": now()}},
            upsert=True,
        )
        orders.update_one({"order_id": oid}, {"$set": record})
    elif kind == "topup":
        reseller_payments.update_one({"topup_id": oid}, {"$set": {**record, "status": "awaiting_payment"}})
    elif kind == "upgrade":
        reseller_payments.update_one({"upgrade_id": oid}, {"$set": {**record, "status": "awaiting_payment"}})
    return data

@router.callback_query(F.data.startswith("fampay:"))
async def fampay_payment_method(c):
    oid=c.data.split(":",1)[1]
    o=orders.find_one({"order_id":oid,"telegram_id":c.from_user.id,"status":"awaiting_payment"})
    if not o:return await c.answer("Order unavailable.",show_alert=True)
    amount=float(o.get("final_amount",o.get("amount",0)))
    try:
        data=await _start_famgateway_payment(c.bot,c.from_user.id,oid,amount,"order")
    except Exception as e:
        return await c.answer(f"Payment gateway error: {str(e)[:180]}",show_alert=True)
    payable=float(data.get("payable_amount",data.get("amount",amount)))
    qr_url=data.get("qr_url")
    checkout=data.get("checkout_url")
    product_name = escape(str(o.get("product_name", "Product")))
    duration = escape(str(o.get("duration", "Plan")))
    payment_id = escape(str(data.get("order_id") or o.get("famgateway_order_id") or oid))
    product_doc = products.find_one({"_id": o.get("product_id")}) or {}
    product_emoji_id = str(product_doc.get("custom_emoji_id") or "").strip()

    fixed_ids = [
        "5350452584119279096",
        "5382194935057372936",
        "4967853603151676186",
        "5201873447554145566",
        "6147947686508109184",
        "6123169616450555342",
    ]
    lookup_ids = fixed_ids + ([product_emoji_id] if product_emoji_id else [])

    emoji_map = {}
    try:
        stickers = await c.bot.get_custom_emoji_stickers(
            custom_emoji_ids=lookup_ids
        )
        emoji_map = {
            str(x.custom_emoji_id): (x.emoji or "")
            for x in stickers
        }
    except Exception:
        pass

    def order_ce(eid, fallback):
        return custom_emoji(eid, emoji_map.get(str(eid)) or fallback)

    order_icon = order_ce("5350452584119279096", "💰")
    product_icon = order_ce(product_emoji_id, "📦")
    duration_icon = order_ce("5382194935057372936", "⏱️")
    amount_icon = order_ce("5350452584119279096", "💰")
    payment_id_icon = order_ce("4967853603151676186", "🧾")
    pay_exactly_icon = order_ce("5201873447554145566", "💵")
    exact_amount_icon = order_ce("6147947686508109184", "⚠️")
    expires_icon = order_ce("5382194935057372936", "⏱️")
    verification_icon = order_ce("6123169616450555342", "✅")

    caption=(
        "____________________\n"
        f"{order_icon} <b>ORDER CREATED</b>\n"
        "____________________\n\n"
        f"{product_icon} <b>Product:</b> {product_name}\n\n"
        f"{duration_icon} <b>Duration:</b> {duration}\n\n"
        f"{amount_icon} <b>Amount:</b> ₹{amount:.2f}\n\n"
        f"{payment_id_icon} <b>Payment ID:</b> <code>{payment_id}</code>\n\n"
        "📲 <b>Scan the QR to pay</b>\n\n"
        f"{pay_exactly_icon} <b>Pay exactly:</b> ₹{payable:.2f}\n\n"
        f"{exact_amount_icon} The exact amount, including paisa, is required.\n\n"
        f"{expires_icon} <b>Expires in 10 minutes</b>\n\n"
        f"{verification_icon} Verification is automatic after payment.\n"
        "____________________"
    )
    if qr_url:
        try:
            payment_msg = await c.bot.send_photo(
                c.from_user.id,
                qr_url,
                caption=caption,
                parse_mode="HTML",
                reply_markup=fampay_payment(oid, checkout, back_data=f"back_payment_method:{oid}")
            )
        except Exception:
            payment_msg = await c.bot.send_message(
                c.from_user.id,
                caption,
                parse_mode="HTML",
                reply_markup=fampay_payment(oid, checkout, back_data=f"back_payment_method:{oid}")
            )
    else:
        payment_msg = await c.bot.send_message(
            c.from_user.id,
            caption,
            parse_mode="HTML",
            reply_markup=fampay_payment(oid, checkout, back_data=f"back_payment_method:{oid}")
        )

    asyncio.create_task(
        _watch_payment(
            c.bot,
            c.from_user.id,
            oid,
            data.get("order_id"),
            payment_msg.message_id
        )
    )
    try:
        await c.message.delete()
    except Exception:
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    await c.answer()

@router.callback_query(F.data.startswith("fampaycheck:"))
async def fampay_check(c):
    oid = c.data.split(":", 1)[1].strip()
    o = orders.find_one({"order_id": oid, "telegram_id": c.from_user.id})
    rp = None
    if not o:
        rp = reseller_payments.find_one({
            "telegram_id": c.from_user.id,
            "$or": [{"topup_id": oid}, {"upgrade_id": oid}],
        })
    if not o and not rp:
        return await c.answer("Payment session not found.", show_alert=True)

    target_rec = o or rp
    if target_rec.get("status") in ("completed", "approved", "paid"):
        try:
            await c.message.delete()
        except Exception:
            pass
        return await c.answer("✅ Payment already verified and processed!", show_alert=True)

    fam_oid = target_rec.get("famgateway_order_id")
    if not fam_oid:
        return await c.answer("Payment session not found. Please create a new payment.", show_alert=True)
    try:
        result = await verify_payment(fam_oid)
        status = str(result.get("status", "")).lower()
        if is_payment_success(result):
            payload = result.get("data") if isinstance(result.get("data"), dict) else result
            ok, msg = await confirm_famgateway_payment(c.bot, fam_oid, payload or {})
            if ok:
                try:
                    await c.message.delete()
                except Exception:
                    try:
                        await c.message.edit_reply_markup(reply_markup=None)
                    except Exception:
                        pass
                if rp and (rp.get("upgrade_id") or rp.get("kind") == "upgrade"):
                    await c.answer("✅ Payment verified! Your Reseller account is now active.", show_alert=True)
                elif rp:
                    await c.answer("✅ Payment verified! Your wallet balance has been credited.", show_alert=True)
                else:
                    await c.answer("✅ Payment verified and order processing started.", show_alert=True)
            else:
                await c.answer(f"❌ Payment rejected: {msg}", show_alert=True)
        elif status == "expired":
            if o:
                orders.update_one({"_id": o["_id"]}, {"$set": {"payment_status": "expired", "updated_at": now()}})
            elif rp:
                reseller_payments.update_one({"_id": rp["_id"]}, {"$set": {"status": "expired", "updated_at": now()}})
            await c.answer("Payment expired. Please create a new payment.", show_alert=True)
        else:
            await c.answer("⏳ Payment not received yet. Please wait a few seconds and check again.", show_alert=True)
    except Exception as e:
        await c.answer(f"Status check failed: {str(e)[:150]}", show_alert=True)

@router.callback_query(F.data.startswith("coupon:"))
async def coupon_prompt(c,state:FSMContext):
    oid=c.data.split(":",1)[1]
    o=orders.find_one({"order_id":oid,"telegram_id":c.from_user.id,"status":"awaiting_payment"})
    if not o:return await c.answer("Order unavailable.",show_alert=True)
    await state.update_data(coupon_order=oid); await state.set_state(CouponApply.code)
    await c.message.answer("🎟️ Enter your coupon code:"); await c.answer()

@router.message(CouponApply.code)
async def coupon_code(m:Message,state:FSMContext):
    d=await state.get_data(); oid=d.get("coupon_order")
    o=orders.find_one({"order_id":oid,"telegram_id":m.from_user.id,"status":"awaiting_payment"}) if oid else None
    if not o: await state.clear(); return await m.answer("Order expired.")
    code=(m.text or "").strip().upper().replace(" ","")
    c=coupons.find_one({"code":code})
    # per-user usage
    used=orders.count_documents({"telegram_id":m.from_user.id,"coupon_code":code,"status":"completed"})
    if c and int(c.get("per_user_limit",0)) and used>=int(c["per_user_limit"]):
        await state.clear(); return await m.answer("❌ You have reached this coupon's per-user limit.")
    coupon,discount,error=calculate_coupon(c,float(o["amount"]))
    if error:return await m.answer(f"❌ {error}")
    final=round(float(o["amount"])-discount,2)
    payments.update_many({"order_id":oid,"status":{"$in":["created","pending"]}}, {"$set":{"status":"cancelled","updated_at":now()}})
    orders.update_one({"_id":o["_id"]},{"$set":{"coupon_code":code,"discount":discount,"final_amount":final,"updated_at":now()},"$unset":{"famgateway_order_id":"","famgateway_payable_amount":"","famgateway_qr_url":"","famgateway_upi_intent":"","famgateway_expires_at":""}})
    await state.clear()
    await m.answer(f"🎟️ <b>Coupon applied</b>\n\nOriginal: ₹{o['amount']:.2f}\nDiscount: -₹{discount:.2f}\n<b>Total: ₹{final:.2f}</b>",
                   reply_markup=payment(oid,is_reseller(m.from_user.id),back_data=f"back_plan:{oid}"),parse_mode="HTML")

@router.callback_query(F.data.startswith("walletpay:"))
async def walletpay(c):
    oid=c.data.split(":",1)[1]; o=orders.find_one({"order_id":oid,"telegram_id":c.from_user.id,"status":"awaiting_payment"})
    u=users.find_one({"telegram_id":c.from_user.id})
    if not o:
        return await c.answer("This order has expired. Please create a new order.",show_alert=True)
    if not u:
        return await c.answer("User account not found. Send /start and try again.",show_alert=True)
    amount=float(o.get("final_amount",o["amount"])); bal=float(u.get("balance",0))
    if bal<amount:return await c.answer(f"Insufficient balance. Required ₹{amount:.2f}, available ₹{bal:.2f}.",show_alert=True)
    # Atomic deduction prevents double spending.
    r=users.update_one({"telegram_id":c.from_user.id,"balance":{"$gte":amount}},{"$inc":{"balance":-amount},"$set":{"updated_at":now()}})
    if not r.modified_count:return await c.answer("Balance changed. Try again.",show_alert=True)
    new_bal = sync_user_wallet(c.from_user.id)
    wallet_transactions.insert_one({"telegram_id":c.from_user.id,"type":"purchase","amount":-amount,"balance_after":new_bal,"order_id":oid,"created_at":now()})
    delivered=await fulfill_order(c.bot,oid,"wallet",f"WALLET-{oid}",notify_failure=False)
    if not delivered:
        users.update_one({"telegram_id":c.from_user.id},{"$inc":{"balance":amount},"$set":{"updated_at":now()}})
        refund_bal = sync_user_wallet(c.from_user.id)
        wallet_transactions.insert_one({"telegram_id":c.from_user.id,"type":"purchase_refund","amount":amount,"balance_after":refund_bal,"order_id":oid,"created_at":now()})
        release_credit(c.from_user.id,float(o.get("referral_discount",0) or 0))
        orders.update_one({"_id":o["_id"]},{"$set":{"status":"provider_error_refunded","wallet_refunded":True,"updated_at":now()}})
        await c.message.edit_text(
            f"⚠️ <b>Delivery failed</b>\n\nOrder: <code>{oid}</code>\n"
            f"₹{amount:.2f} has been returned to your balance.",
            reply_markup=main(bool(setting("reseller_enabled", True)), is_reseller(c.from_user.id)),
            parse_mode="HTML",
        )
        return await c.answer("Balance refunded.",show_alert=True)
    try:
        await c.message.delete()
    except Exception:
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    try:
        await c.answer()
    except TelegramBadRequest:
        pass

@router.callback_query(F.data.startswith("back_plan:"))
async def back_plan(c, state: FSMContext):
    """Return from payment-method selection to the plan page without looping."""
    oid = c.data.split(":", 1)[1]
    o = orders.find_one({"order_id": oid, "telegram_id": c.from_user.id})
    if not o:
        return await c.answer("Order unavailable.", show_alert=True)

    await state.clear()
    try:
        p = products.find_one({"_id": o.get("product_id"), "active": True})
    except Exception:
        p = None
    if not p:
        return await c.answer("Product is no longer available.", show_alert=True)

    reseller = is_reseller(c.from_user.id)
    ps = list(plans.find({"product_id": p["_id"], "active": True}))
    ps.sort(
        key=lambda x: (
            resolve_plan_price(x, telegram_id=c.from_user.id, reseller=reseller),
            int(x.get("api_duration_days", 0) or 0),
        )
    )
    if not ps:
        return await c.answer("No plans are available for this product.", show_alert=True)

    product_emoji_id = str(p.get("custom_emoji_id") or "").strip()
    product_fallback = "📦"
    if product_emoji_id:
        try:
            stickers = await c.bot.get_custom_emoji_stickers(custom_emoji_ids=[product_emoji_id])
            if stickers and stickers[0].emoji:
                product_fallback = stickers[0].emoji
        except Exception:
            pass
    product_title_icon = custom_emoji(product_emoji_id, product_fallback)
    text = (
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"{product_title_icon} <b>{escape(str(p['name']))}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Choose a plan 👇"
    )
    try:
        await c.message.delete()
    except Exception:
        pass
    await c.bot.send_message(
        c.from_user.id, text,
        reply_markup=plans_kb(ps, back=_back_to_products(p), reseller=reseller, user_id=c.from_user.id),
        parse_mode="HTML"
    )
    await c.answer()

@router.callback_query(F.data.startswith("back_order:"))
async def back_order(c, state: FSMContext):
    # Compatibility for older payment keyboards.
    return await back_plan(c, state)

@router.callback_query(F.data.startswith("back_payment_method:"))
async def back_payment_method(c, state: FSMContext):
    oid=c.data.split(":",1)[1]
    o=orders.find_one({"order_id":oid,"telegram_id":c.from_user.id,"status":"awaiting_payment"})
    if not o:
        return await c.answer("Order unavailable.", show_alert=True)

    await state.clear()

    fam_oid = o.get("famgateway_order_id")
    if fam_oid:
        payments.update_many(
            {"order_id": oid, "famgateway_order_id": fam_oid, "status": {"$in": ["created", "pending"]}},
            {"$set": {"status": "cancelled", "updated_at": now()}}
        )
    binance_payments.update_many(
        {"order_id": oid, "telegram_id": c.from_user.id, "status": {"$in": ["awaiting_screenshot", "pending_review"]}},
        {"$set": {"status": "cancelled", "updated_at": now()}}
    )

    try:
        await c.answer("↩️ Back to payment methods")
    except TelegramBadRequest:
        pass

    try:
        await c.message.delete()
    except TelegramBadRequest:
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass

    await c.bot.send_message(
        c.from_user.id,
        "💳 <b>PAYMENT METHOD</b>\n\nChoose payment method 👇",
        reply_markup=payment(oid, is_reseller(c.from_user.id), back_data=f"back_plan:{oid}"),
        parse_mode="HTML",
    )

@router.callback_query(F.data.startswith("back_addfund:"))
async def back_addfund(c, state: FSMContext):
    oid=c.data.split(":",1)[1]
    await state.clear()
    r=reseller_payments.find_one({"$or":[{"topup_id":oid},{"upgrade_id":oid}],"telegram_id":c.from_user.id})
    is_upgrade = bool(r and (r.get("upgrade_id") or r.get("kind") == "upgrade"))
    if r:
        reseller_payments.update_one({"_id":r["_id"],"status":{"$in":["created","awaiting_payment","pending"]}}, {"$set":{"status":"cancelled","updated_at":now()}})
        fam_oid = r.get("famgateway_order_id")
        if fam_oid:
            reseller_payments.update_one(
                {"_id": r["_id"], "famgateway_order_id": fam_oid, "status": {"$in": ["created", "awaiting_payment", "pending"]}},
                {"$set": {"status": "cancelled", "updated_at": now()}}
            )
        binance_payments.update_many(
            {"telegram_id": c.from_user.id, "$or": [{"topup_id": oid}, {"upgrade_id": oid}],
             "status": {"$in": ["awaiting_screenshot", "pending_review"]}},
            {"$set": {"status": "cancelled", "updated_at": now()}}
        )
    try: await c.message.delete()
    except Exception: pass
    if is_upgrade:
        pg = page("reseller")
        text = (
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"<b>{pg.get('title','UPGRADE TO RESELLER')}</b>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"{pg.get('description','')}\n\n"
            "Ready to upgrade? 👇"
        )
        from app.keyboards import reseller_menu
        await c.message.answer(text, reply_markup=reseller_menu(), parse_mode="HTML")
    else:
        await c.message.answer("💰 <b>ADD FUND</b>\n\nChoose a payment method below.", reply_markup=add_fund(), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data.startswith("back_payment:"))
async def back_payment_legacy(c, state: FSMContext):
    # Backward-compatible callback for older payment messages.
    oid=c.data.split(":",1)[1]
    if orders.find_one({"order_id":oid,"telegram_id":c.from_user.id}):
        return await back_payment_method(c, state)
    return await back_addfund(c, state)

@router.callback_query(F.data.startswith("binance:"))
async def binance_order(c, state:FSMContext):
    oid=c.data.split(":",1)[1]
    o=orders.find_one({"order_id":oid,"telegram_id":c.from_user.id,"status":"awaiting_payment"})
    if not o: return await c.answer("Order unavailable.", show_alert=True)
    amount=float(o.get("final_amount",o.get("amount",0)) or 0)
    bid="BN-"+uuid.uuid4().hex[:10].upper()
    binance_payments.insert_one({
        "binance_id":bid,"kind":"order","order_id":oid,"telegram_id":c.from_user.id,
        "amount":amount,"status":"awaiting_screenshot","created_at":now(),"updated_at":now()
    })
    await state.set_state(BinancePayment.screenshot)
    await state.update_data(binance_id=bid, kind="order", order_id=oid)
    payment_msg=await c.message.answer(
        "🟡 <b>PAY WITH BINANCE</b>\n\n"
        f"{binance_rate_text()}\n\n"
        f"Binance ID: <code>{escape(binance_id())}</code>\n\n"
        f"Order amount: <b>₹{amount:.2f}</b>\n\n"
        "Complete the payment and then upload the payment screenshot.",
        reply_markup=binance_payment(oid,"order", back_data=f"back_payment_method:{oid}"), parse_mode="HTML")
    try:
        await c.message.delete()
    except Exception:
        pass
    await c.answer()

@router.callback_query(F.data.startswith("binance_upload:"))
async def binance_upload(c,state:FSMContext):
    parts=c.data.split(":")
    if len(parts)<3: return await c.answer()
    target_id, kind = parts[1], parts[2]
    query = {"telegram_id": c.from_user.id, "status": "awaiting_screenshot"}
    query["order_id" if kind == "order" else "topup_id"] = target_id
    rec = binance_payments.find_one(query, sort=[("created_at", -1)])
    if not rec:
        return await c.answer("Payment session not found. Please start a new payment.", show_alert=True)
    await state.set_state(BinancePayment.screenshot)
    await state.update_data(binance_id=rec["binance_id"], kind=kind,
                            order_id=target_id if kind=="order" else None,
                            topup_id=target_id if kind=="topup" else None)
    back_data = f"back_payment_method:{target_id}" if kind == "order" else f"back_addfund:{target_id}"
    await c.message.answer(
        "📸 <b>Upload your Binance payment screenshot.</b>\n\nSend the screenshot as a photo below.",
        reply_markup=binance_payment(target_id, kind, back_data=back_data), parse_mode="HTML")
    await c.answer()

@router.message(BinancePayment.screenshot)
async def binance_screenshot(m:Message,state:FSMContext):
    data=await state.get_data()
    bid=data.get("binance_id"); kind=data.get("kind")
    if not bid: await state.clear(); return await m.answer("Payment session expired.")
    if not m.photo: return await m.answer("Please send the payment screenshot as a photo.")
    photo_id=m.photo[-1].file_id
    rec=binance_payments.find_one({"binance_id":bid,"telegram_id":m.from_user.id})
    if not rec: await state.clear(); return await m.answer("Payment session not found.")
    binance_payments.update_one({"_id":rec["_id"]},{"$set":{"photo_id":photo_id,"status":"pending_review","updated_at":now()}})
    if kind=="order":
        oid=rec.get("order_id")
        payments.update_one({"order_id":oid},{"$set":{"status":"pending_review","payment_method":"binance","amount":rec["amount"],"photo_id":photo_id,"binance_id":bid,"updated_at":now()}},upsert=True)
        target_text=f"Order: <code>{oid}</code>"
    else:
        oid=rec.get("topup_id")
        reseller_payments.update_one({"topup_id":oid},{"$set":{"status":"pending_review","payment_method":"binance","photo_id":photo_id,"binance_id":bid,"updated_at":now()}},upsert=True)
        target_text=f"Top-up: <code>{oid}</code>"
    await state.clear()
    await m.answer("✅ <b>Screenshot submitted.</b>\n\nAdmin will verify your payment manually.",parse_mode="HTML")
    from app.ui import all_admin_ids
    from app.config import ADMIN_IDS
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Approve",callback_data=f"approve:{oid}" if kind=="order" else f"approve_wallet:{oid}",style="success"),
         InlineKeyboardButton(text="❌ Reject",callback_data=f"reject:{oid}" if kind=="order" else f"reject_wallet:{oid}",style="danger")]
    ])
    for aid in all_admin_ids(ADMIN_IDS):
        try:
            await m.bot.send_photo(aid,photo_id,caption=f"🟡 <b>BINANCE PAYMENT</b>\n\nUser: <code>{m.from_user.id}</code>\n{target_text}\nAmount: ₹{float(rec['amount']):.2f}\nBinance ID: <code>{bid}</code>",parse_mode="HTML",reply_markup=markup)
        except Exception: pass

@router.callback_query(F.data.startswith("cancel:"))
async def cancel(c):
    oid=c.data.split(":",1)[1]
    o=orders.find_one({"order_id":oid,"telegram_id":c.from_user.id})
    if o and o.get("status") == "awaiting_payment":
        orders.update_one({"_id":o["_id"]},{"$set":{"status":"cancelled","updated_at":now()}})
        payments.update_many(
            {"order_id":oid,"status":{"$in":["created","pending","awaiting_payment"]}},
            {"$set":{"status":"cancelled","updated_at":now()}},
        )
        release_credit(c.from_user.id, float(o.get("referral_discount",0)))
    else:
        reseller_payments.update_many(
            {"$or":[{"topup_id":oid},{"upgrade_id":oid}],
             "status":{"$in":["awaiting_payment","created","pending"]}},
            {"$set":{"status":"cancelled","updated_at":now()}},
        )
    menu_markup = main(
        bool(setting("reseller_enabled", True)),
        is_reseller(c.from_user.id),
    )
    try:
        await c.bot.send_message(
            c.from_user.id,
            "❌ <b>Order cancelled</b>\n\n"
            "Your payment session has been closed and no payment was processed.",
            reply_markup=menu_markup,
            parse_mode="HTML",
        )
        await c.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        await c.message.answer(
            "❌ <b>Order cancelled</b>\n\n"
            "Your payment session has been closed and no payment was processed.",
            reply_markup=menu_markup,
            parse_mode="HTML",
        )
    try:
        await c.answer()
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "back_shop")
async def back_shop(c):
    try:
        await shop_view(c)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    try: await c.answer()
    except TelegramBadRequest: pass

@router.callback_query(F.data=="addfund_upi")
async def addfund_upi(c,state:FSMContext):
    await state.update_data(topup_payment_method="upi", topup_prompt_message_id=c.message.message_id)
    await state.set_state(WalletTopup.amount)
    await c.message.edit_text("💳 <b>PAY WITH UPI</b>\n\nEnter the amount you want to add (INR).",parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="addfund_binance")
async def addfund_binance(c,state:FSMContext):
    await state.update_data(topup_payment_method="binance", topup_prompt_message_id=c.message.message_id)
    await state.set_state(WalletTopup.amount)
    await c.message.edit_text(
        f"{page_title_html('binance', 'PAY WITH BINANCE', '🟡')}\n\n"
        "Enter the amount you want to add (INR).\n\n"
        f"{binance_rate_text()}\n\nBinance ID: <code>{escape(binance_id())}</code>",
        parse_mode="HTML")
    await c.answer()

# Wallet top-up
@router.message(WalletTopup.amount)
async def wallet_amount(m,state:FSMContext):
    try:
        v=round(float((m.text or "").strip()), 2)
        assert 1 <= v <= 100000
    except Exception:
        return await m.answer("Enter a valid positive amount between ₹1 and ₹100,000.")
    data=await state.get_data()
    method=data.get("topup_payment_method","upi")
    prompt_id=data.get("topup_prompt_message_id")
    if prompt_id:
        try:
            await m.bot.delete_message(m.chat.id, int(prompt_id))
        except Exception:
            pass
    oid="WB-"+uuid.uuid4().hex[:10].upper()
    reseller_payments.insert_one({
        "topup_id": oid,
        "telegram_id": m.from_user.id,
        "amount": v,
        "kind": "topup",
        "source": "bot",
        "status": "awaiting_payment",
        "created_at": now(),
        "updated_at": now(),
        "payment_method": method,
    })
    if method=="binance":
        bid="BN-"+uuid.uuid4().hex[:10].upper()
        binance_payments.insert_one({"binance_id":bid,"kind":"topup","topup_id":oid,"telegram_id":m.from_user.id,"amount":v,"status":"awaiting_screenshot","created_at":now(),"updated_at":now()})
        await state.set_state(BinancePayment.screenshot)
        await state.update_data(binance_id=bid,kind="topup",topup_id=oid)
        bpg = page("binance")
        bdesc = str(bpg.get("description", "Send the required USDT and upload your screenshot."))
        await m.answer(
            f"{page_title_html('binance', 'PAY WITH BINANCE', '🟡')}\n\n"
            f"{binance_rate_text()}\n\n"
            f"Binance ID: <code>{escape(binance_id())}</code>\n\n"
            f"Amount: <b>₹{v:.2f}</b>\n\n{bdesc}",
            parse_mode="HTML",reply_markup=binance_payment(oid,"topup", back_data=f"back_addfund:{oid}"))
        return
    try:
        data=await _start_famgateway_payment(m.bot,m.from_user.id,oid,v,"topup")
    except Exception as e:
        reseller_payments.update_one({"topup_id":oid},{"$set":{"status":"gateway_error","error":str(e)[:500],"updated_at":now()}})
        await state.clear(); return await m.answer(f"❌ Payment gateway error: {str(e)[:300]}")
    await state.clear()
    payable=float(data.get("payable_amount",data.get("amount",v)))
    qr=data.get("qr_url"); checkout=data.get("checkout_url")
    fam_oid = str(data.get("order_id") or oid)
    text=(
        "⚡ <b>ADD FUNDS — UPI PAYMENT</b>\n\n"
        f"Top-up Amount: <b>₹{v:.2f}</b>\n"
        f"Pay Exactly: <b>₹{payable:.2f}</b>\n"
        f"Payment ID: <code>{escape(fam_oid)}</code>\n\n"
        "⚠️ Pay the exact amount including paisa.\n"
        "✅ Wallet balance will be credited automatically after verification."
    )
    if qr:
        try:
            payment_msg = await m.bot.send_photo(
                m.from_user.id, qr, caption=text, parse_mode="HTML",
                reply_markup=fampay_payment(oid, checkout, back_data=f"back_addfund:{oid}")
            )
        except Exception:
            payment_msg = await m.answer(
                text, parse_mode="HTML",
                reply_markup=fampay_payment(oid, checkout, back_data=f"back_addfund:{oid}")
            )
    else:
        payment_msg = await m.answer(
            text, parse_mode="HTML",
            reply_markup=fampay_payment(oid, checkout, back_data=f"back_addfund:{oid}")
        )
    asyncio.create_task(
        _watch_payment(
            m.bot,
            m.from_user.id,
            oid,
            data.get("order_id"),
            payment_msg.message_id,
        )
    )

@router.callback_query(F.data=="wallet")
async def wallet_callback(c):
    await c.answer()

# Reseller upgrade
@router.callback_query(F.data=="reseller_upgrade")
async def reseller_upgrade(c,state:FSMContext):
    if not bool(setting("reseller_enabled",True)):
        return await c.answer("Reseller registration is currently disabled.",show_alert=True)
    u = users.find_one({"telegram_id": c.from_user.id}) or {}
    if u.get("reseller"):
        return await c.answer("You are already an active Reseller!", show_alert=True)
    oid="RU-"+uuid.uuid4().hex[:10].upper()
    amount=float(setting("reseller_upgrade_price",800) or 800)
    reseller_payments.insert_one({
        "upgrade_id": oid,
        "telegram_id": c.from_user.id,
        "amount": amount,
        "kind": "upgrade",
        "source": "bot",
        "status": "awaiting_payment",
        "created_at": now(),
        "updated_at": now(),
    })
    try:
        data=await _start_famgateway_payment(c.bot,c.from_user.id,oid,amount,"upgrade")
    except Exception as e:
        reseller_payments.update_one({"upgrade_id":oid},{"$set":{"status":"gateway_error","error":str(e)[:500],"updated_at":now()}})
        return await c.answer(f"Payment gateway error: {str(e)[:180]}",show_alert=True)
    payable=float(data.get("payable_amount",data.get("amount",amount)))
    qr=data.get("qr_url"); checkout=data.get("checkout_url")
    fam_oid = str(data.get("order_id") or oid)
    text=(
        "⚡ <b>RESELLER UPGRADE — UPI PAYMENT</b>\n\n"
        f"Upgrade Fee: <b>₹{amount:.2f}</b>\n"
        f"Pay Exactly: <b>₹{payable:.2f}</b>\n"
        f"Payment ID: <code>{escape(fam_oid)}</code>\n\n"
        "⚠️ Pay the exact amount including paisa.\n"
        "✅ Your reseller account will activate automatically after verification."
    )
    if qr:
        try:
            payment_msg = await c.bot.send_photo(
                c.from_user.id, qr, caption=text, parse_mode="HTML",
                reply_markup=fampay_payment(oid, checkout, back_data=f"back_addfund:{oid}")
            )
        except Exception:
            payment_msg = await c.message.answer(
                text, parse_mode="HTML",
                reply_markup=fampay_payment(oid, checkout, back_data=f"back_addfund:{oid}")
            )
    else:
        payment_msg = await c.message.answer(
            text, parse_mode="HTML",
            reply_markup=fampay_payment(oid, checkout, back_data=f"back_addfund:{oid}")
        )
    asyncio.create_task(
        _watch_payment(
            c.bot,
            c.from_user.id,
            oid,
            data.get("order_id"),
            payment_msg.message_id,
        )
    )
    try:
        await c.message.delete()
    except Exception:
        pass
    await c.answer()
