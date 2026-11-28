from app.admin_power import dashboard_snapshot, top_products
from aiogram import Router, F
from aiogram.types import BufferedInputFile
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.fsm.context import FSMContext
from bson import ObjectId
from datetime import datetime, timezone, timedelta
from html import escape
from app.config import ADMIN_IDS, SUPPORT_USERNAME, STORE_NAME, STORE_DESCRIPTION, CURRENCY, UPI_ID, DEFAULT_LOG_CHANNEL_LINK
import uuid
import re
from app.db import (
    products, plans, orders, payments, users, web_users, admin_logs, admin_audit_logs,
    settings, now, coupons, reseller_payments, wallet_transactions, support_tickets,
    plan_price_overrides, resolve_plan_price, get_personal_price_override,
    sync_user_wallet, clear_all_product_descriptions, refund_undelivered_order_to_wallet,
)
from app.states import (
    AddProduct, AddPlan, EditProduct, Broadcast, AddCategory, CategoryEdit,
    StoreSettings, AddCoupon, QRSetup, AdminApiSetup, UIEdit, AdminManage,
    TicketAdminReply, ApiProductCategory, LudoReward, BinanceSettings,
    AdminWalletManage, AdminPricingManage, AdminFamSetup, AdminPanelStoreMarkup, BantiFlow, PanelStorePricePrompt,
)
from app.keyboards import review, admin_home, admin_wallet_menu, admin_pricing_menu, admin_payment_menu, admin_section_menu
from app.famgateway_handler import verify_pending_famgateway_payments
from app.web_notifications import notify_website
from app.referrals import release_credit, reward_referrer
from app.fulfillment import fulfill_order
from app.integrations.website_api import WebsiteAPI
from app.integrations.aditya_api import AdityaResellerAPI, configured as aditya_configured
from app.integrations.panelstore_api import PanelStoreAPI, configured as panelstore_configured
from app.integrations.banti_api import BantiAPI, configured as banti_configured, usd_rate as banti_usd_rate
from app.logging_utils import log_event
from app.ui import (
    button, button_text, button_custom_emoji, page, set_button, set_page,
    reset_button, reset_page, is_admin as ui_is_admin, all_admin_ids,
    dynamic_admin_ids, add_admin, remove_admin,
)

router=Router()


# Keep /admin available even when the admin account is currently inside another FSM state.
# This handler is registered before all state-specific message handlers so commands such as
# /admin cannot be consumed by a payment/product input state.
@router.message(Command("admin"))
async def dashboard(m:Message, state:FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    await state.clear()
    paid=list(orders.find({"status":"completed"}))
    revenue=sum(float(x.get("final_amount",x.get("amount",0))) for x in paid)
    today=datetime.now(timezone.utc).date()
    today_paid=[x for x in paid if hasattr(x.get("paid_at"),"date") and x["paid_at"].date()==today]
    today_rev=sum(float(x.get("amount",0)) for x in today_paid)
    await m.answer(
      f"🛠️ <b>{STORE_NAME} ADMIN PANEL</b>\n\n"
      f"👥 Users: <b>{users.count_documents({})}</b>\n"
      f"📦 Active products: <b>{products.count_documents({'active':True})}</b>\n"
      f"📂 Categories: <b>{len([x for x in products.distinct('category',{'active':True}) if x])}</b>\n"
      f"🧾 Orders: <b>{orders.count_documents({})}</b>\n"
      f"⏳ Pending payments: <b>{payments.count_documents({'status':'pending_review'}) + reseller_payments.count_documents({'status':'pending_review'})}</b>\n"
      f"💰 Total revenue: <b>₹{revenue:.2f}</b>\n"
      f"📈 Today: <b>₹{today_rev:.2f}</b>\n"
      f"📈 API services: <b>{products.count_documents({'api_service_id':{'$exists':True,'$ne':''}})}</b>\n\n"
      "Choose a section below:",
      parse_mode="HTML", reply_markup=admin_home())

def is_admin(uid): return ui_is_admin(uid, ADMIN_IDS)
async def deny(m): await m.answer("⛔ Admin only.")

def get_setting(key, default):
    x=settings.find_one({"key":key})
    return x["value"] if x else default

def set_setting(key,value):
    settings.update_one({"key":key},{"$set":{"value":value,"updated_at":now()}},upsert=True)

def receipt(order, payment=None):
    dt=order.get("paid_at") or order.get("created_at")
    original=float(order.get("amount",0)); discount=float(order.get("discount",0)); final=float(order.get("final_amount",original))
    return (f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🧾 <b>HAPPY KEY BOT RECEIPT</b>\n\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🆔 <b>Order ID:</b> <code>{order['order_id']}</code>\n\n"
            f"🏷️ <b>Product:</b> {order.get('product_name','-')}\n\n"
            f"⏱ <b>Duration:</b> {order.get('duration','-')}\n\n"
            f"💰 <b>Original:</b> ₹{original:.2f}\n\n"
            f"🎟️ <b>Discount:</b> -₹{discount:.2f}\n\n"
            f"💳 <b>Paid:</b> ₹{final:.2f}\n\n"
            f"🔢 <b>UTR:</b> {(payment or {}).get('utr',order.get('utr','-'))}\n\n"
            f"✅ <b>Status:</b> {order.get('status','-').upper()}\n\n"
            f"⏱ <b>Date:</b> {dt.strftime('%d/%m/%Y %I:%M %p') if hasattr(dt,'strftime') else dt}\n\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Support: {SUPPORT_USERNAME}")



@router.message(Command("fampaystatus"))
async def fampaystatus(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    from app.famgateway import configured, get_base_url, get_webhook_url, get_api_key
    key = get_api_key()
    enabled = get_setting("famgateway_enabled", True)
    await m.answer(
        f"⚡ <b>FAMGATEWAY STATUS</b>\n\n"
        f"Status: {'🟢 ON' if enabled else '🔴 OFF'}\n"
        f"API key: {'✅ Configured' if key else '❌ Missing'}\n"
        f"Base URL: <code>{get_base_url()}</code>\n"
        f"Webhook: <code>{get_webhook_url() or 'Not configured'}</code>\n\n"
        "Use /fam_setup to configure it from this admin bot.", parse_mode="HTML")

@router.message(Command("fam_setup"))
async def fam_setup(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    from app.famgateway import get_base_url, get_webhook_url, get_api_key
    await m.answer(
        "⚡ <b>FAMGATEWAY API SETUP</b>\n\n"
        f"Status: {'🟢 ON' if get_setting('famgateway_enabled', True) else '🔴 OFF'}\n"
        f"API key: {'✅ Configured' if get_api_key() else '❌ Missing'}\n"
        f"Base URL: <code>{get_base_url()}</code>\n"
        f"Webhook: <code>{get_webhook_url() or 'Not configured'}</code>\n\n"
        "Commands:\n"
        "/setfamkey YOUR_API_KEY\n"
        "/setfambase https://famgateway.in\n"
        "/setfamwebhook https://YOUR-DOMAIN/webhooks/famgateway\n"
        "/setfamapi on|off\n"
        "/fampaystatus\n\n"
        "The key is stored in the bot settings database and is not required in the source code.", parse_mode="HTML")

@router.message(Command("setfamkey"))
async def setfamkey(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2 or len(parts[1].strip())<8:
        return await m.answer("Usage: /setfamkey YOUR_FAMGATEWAY_API_KEY")
    key=parts[1].strip()
    set_setting("famgateway_api_key", key)
    set_setting("famgateway_enabled", True)
    await m.answer("✅ FamGateway API key saved securely in bot settings.\n\n⚠️ Delete your message after setup so the key is not visible in chat history.")
    try:
        await m.delete()
    except Exception:
        pass

@router.message(Command("setfambase"))
async def setfambase(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2 or not parts[1].startswith("https://"):
        return await m.answer("Usage: /setfambase https://famgateway.in")
    set_setting("famgateway_base_url", parts[1].strip().rstrip("/"))
    await m.answer("✅ FamGateway API base URL updated.")

@router.message(Command("setfamwebhook"))
async def setfamwebhook(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2 or not parts[1].startswith("https://") or "/webhooks/famgateway" not in parts[1]:
        return await m.answer("Usage: /setfamwebhook https://YOUR-DOMAIN/webhooks/famgateway")
    set_setting("famgateway_webhook_url", parts[1].strip())
    await m.answer("✅ FamGateway webhook URL saved.")

@router.message(Command("setfamapi"))
async def setfamapi(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2 or parts[1].lower() not in ("on","off"):
        return await m.answer("Usage: /setfamapi on|off")
    enabled=parts[1].lower()=="on"
    set_setting("famgateway_enabled", enabled)
    await m.answer("⚡ FamGateway automatic payments are now " + ("🟢 ON." if enabled else "🔴 OFF."))

@router.message(Command("setprofit"))
async def setprofit(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2: return await m.answer("Usage: /setprofit 20")
    try:v=float(parts[1]); assert 0<=v<=1000
    except:return await m.answer("Enter a profit percentage from 0 to 1000.")
    set_setting("api_default_profit_percent",v)
    await m.answer(f"✅ Default API profit margin set to <b>{v:.2f}%</b>.",parse_mode="HTML")

@router.message(Command("setpayment"))
async def setpayment(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /setpayment famgateway,wallet")
    methods=[x.strip().lower() for x in parts[1].split(",") if x.strip()]
    allowed={"famgateway","wallet"}
    if not methods or any(x not in allowed for x in methods):return await m.answer("Allowed: famgateway, wallet")
    set_setting("payment_methods",methods)
    await m.answer("✅ Payment methods: "+", ".join(methods))

@router.message(Command("setapiprice"))
async def setapiprice(m:Message):
    """Set a custom customer price for one API plan.

    Usage: /setapiprice PLAN_OBJECT_ID PRICE
    The custom price is stored separately from the provider cost and survives API syncs.
    """
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split()
    if len(parts)!=3:
        return await m.answer("Usage: /setapiprice PLAN_OBJECT_ID PRICE\nExample: /setapiprice 66f1... 149")
    try:
        pid=ObjectId(parts[1]); price=float(parts[2]); assert price>=0
    except Exception:
        return await m.answer("Enter a valid plan ID and a price >= 0.")
    pl=plans.find_one({"_id":pid})
    if not pl:
        return await m.answer("API plan not found.")
    if not (pl.get("api_provider") or pl.get("api_cost") is not None):
        return await m.answer("That plan is not an API plan.")
    orig_norm = pl.get("original_normal_price", pl.get("normal_price", pl.get("price", round(price, 2))))
    orig_res = pl.get("original_reseller_price", pl.get("reseller_price", orig_norm))
    plans.update_one({"_id":pid},{"$set":{"original_normal_price":orig_norm,"original_reseller_price":orig_res,"global_price":round(price,2),"global_price_enabled":True,"manual_price_fixed":True,"custom_price":round(price,2),"price":round(price,2),"normal_price":round(price,2),"reseller_price":round(price,2),"custom_price_enabled":True,"updated_at":now()}})
    await m.answer(
        f"✅ Custom API price set.\n\nPlan: <code>{pid}</code>\n"
        f"Customer price: <b>₹{price:.2f}</b>\n\n"
        "This custom price will be preserved during /syncapi.", parse_mode="HTML")

@router.message(Command("clearapiprice"))
async def clearapiprice(m:Message):
    """Remove a per-plan custom price and restore the default profit price."""
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split()
    if len(parts)!=2:
        return await m.answer("Usage: /clearapiprice PLAN_OBJECT_ID")
    try: pid=ObjectId(parts[1])
    except Exception: return await m.answer("Enter a valid plan ID.")
    pl=plans.find_one({"_id":pid})
    if not pl: return await m.answer("API plan not found.")
    cost=float(pl.get("api_cost",0) or 0)
    profit=float(pl.get("profit_percent",get_setting("api_default_profit_percent",20)) or 0)
    price=round(cost*(1+profit/100),2)
    plans.update_one({"_id":pid},{"$set":{"global_price_enabled":False,"custom_price_enabled":False,"manual_price_fixed":False,"reseller_price_fixed":False,"price":price,"normal_price":price,"reseller_price":price,"original_normal_price":price,"original_reseller_price":price,"profit_percent":profit,"updated_at":now()},"$unset":{"custom_price":"","global_price":""}})
    await m.answer(f"✅ Custom price removed. Plan restored to default profit price: ₹{price:.2f}")

@router.message(Command("apiprices"))
async def apiprices(m:Message):
    """List API plans and their provider/default/custom prices."""
    if not is_admin(m.from_user.id): return await deny(m)
    rows=list(plans.find({"api_cost":{"$exists":True}}).sort([("product_id",1),("sort",1)]).limit(100))
    if not rows: return await m.answer("No API plans found. Run /syncapi first.")
    lines=["📋 <b>API CUSTOM PRICES</b>",""]
    for pl in rows:
        pid=str(pl["_id"])
        name=products.find_one({"_id":pl.get("product_id")}) or {}
        custom=pl.get("custom_price") if pl.get("custom_price_enabled") else None
        sell=float(pl.get("price",0) or 0)
        cost=float(pl.get("api_cost",0) or 0)
        mark=f"CUSTOM ₹{float(custom):.2f}" if custom is not None else f"DEFAULT ₹{sell:.2f}"
        lines.append(f"<code>{pid}</code> • {name.get('name','API')} • {pl.get('duration','-')}\nCost ₹{cost:.2f} • {mark}")
    await m.answer("\n\n".join(lines),parse_mode="HTML")

async def _ask_api_product_category(bot, admin_id, product_id):
    p=products.find_one({"_id":product_id})
    if not p:
        return
    await bot.send_message(
        admin_id,
        f"📂 <b>New API product detected</b>\n\n<b>{escape(str(p.get('name','API Product')))}</b>\n\nEnter the category for this product.\n\nExisting categories: {', '.join(map(str, get_setting('categories', []))) or 'none'}\n\nYou can type an existing category or a new category name.",
        parse_mode="HTML"
    )
    # State is tied to the admin chat and survives the async sync handler.

@router.message(Command("syncapi"))
async def syncapi(m:Message, state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    if not aditya_configured():
        return await m.answer("ℹ️ Configure the provider first with /api_setup and /setadityakey.")
    try:
        api=AdityaResellerAPI()
        raw=await api.products()
        services=raw.get("products", raw.get("data", [])) if isinstance(raw,dict) else raw
        if not isinstance(services,list):
            return await m.answer("Aditya API returned an unexpected products format.")
        profit=float(get_setting("api_default_profit_percent",20))
        created=updated=plans_created=plans_updated=0
        new_api_products=[]
        for svc in services:
            sid=svc.get("id") or svc.get("product_id")
            slug=str(svc.get("slug") or svc.get("product_slug") or "").strip()
            if sid is None and not slug: continue
            key=str(sid if sid is not None else slug)
            name=str(svc.get("name") or svc.get("product") or svc.get("title") or slug or f"API Service {key}")
            description=""
            stock=svc.get("stock")
            durations=svc.get("durations") or svc.get("plans") or svc.get("duration_options") or []
            if isinstance(durations,dict): durations=[durations]
            # BALA MOD no longer uses device-bound generation. Keep this
            # override so a stale provider flag cannot restore the Android ID
            # prompt on a later /syncapi.
            is_bala_mod = "bala" in slug.lower() or "bala" in name.lower()
            device_bound = False if is_bala_mod else bool(svc.get("requires_android_id"))
            pdoc={"name":name,"description":"","api_provider":"aditya",
                  "api_service_id":str(sid) if sid is not None else slug,"api_product_id":sid,
                  "api_product_slug":slug,"api_stock":stock,"api_requires_android_id":device_bound,
                  "delivery_type":"api","updated_at":now()}
            existing_product=products.find_one({"api_provider":"aditya","api_service_id":pdoc["api_service_id"]})
            if existing_product:
                # Preserve an already assigned category.
                existing_category = str(
                    existing_product.get("category") or ""
                ).strip()

                # Legacy products using the old "Shop Now" default
                # must be categorized once by the admin.
                if existing_category == "Shop Now" and not existing_product.get("category_assigned"):
                    pdoc["category"] = ""
                    pdoc["category_assigned"] = False
                else:
                    pdoc["category"] = existing_category
                    pdoc["category_assigned"] = bool(
                        existing_product.get("category_assigned")
                        or existing_category
                    )

                pdoc["active"] = bool(existing_product.get("active", True))
            else:
                pdoc["category"] = ""
                pdoc["category_assigned"] = False
                pdoc["active"] = False

            r=products.update_one(
                {"api_provider":"aditya","api_service_id":pdoc["api_service_id"]},
                {"$set":pdoc,"$setOnInsert":{"created_at":now()}},
                upsert=True
            )

            if r.upserted_id:
                created += 1
            elif r.modified_count:
                updated += 1

            # Queue every API product that has not been categorized yet.
            # After categorization, category_assigned=True prevents
            # this product from being requested again.
            if not pdoc.get("category_assigned"):
                new_api_products.append(pdoc["api_service_id"])

            prod=products.find_one({"api_provider":"aditya","api_service_id":pdoc["api_service_id"]})
            for d in durations:
                if not isinstance(d,dict): continue
                did=d.get("id") or d.get("duration_id")
                days=d.get("days", d.get("duration_days"))
                price=d.get("price", d.get("unit_price", d.get("cost")))
                if did is None or days is None or price is None: continue
                cost=float(price)
                existing=plans.find_one({"product_id":prod["_id"],"api_duration_id":int(did)})
                global_enabled=bool(existing and existing.get("global_price_enabled"))
                global_price=float(existing.get("global_price")) if global_enabled and existing.get("global_price") is not None else None
                custom_enabled=bool(existing and existing.get("custom_price_enabled"))
                custom_price=float(existing.get("custom_price")) if custom_enabled and existing.get("custom_price") is not None else None
                default_selling=round(cost*(1+profit/100),2)
                selling=round(global_price,2) if global_enabled and global_price is not None else (round(custom_price,2) if custom_enabled and custom_price is not None else default_selling)

                # Preserve manually configured customer/reseller/global prices for existing plans.
                if existing:
                    normal_price = float(
                        existing.get("normal_price",
                        existing.get("price", selling)) or selling
                    )
                    reseller_price = float(
                        existing.get("reseller_price", normal_price) or normal_price
                    )
                    orig_norm = float(existing.get("original_normal_price", default_selling) or default_selling)
                    orig_res = float(existing.get("original_reseller_price", reseller_price) or reseller_price)
                else:
                    normal_price = selling
                    reseller_price = selling
                    orig_norm = default_selling
                    orig_res = default_selling
                hours_mode=device_bound
                label=f"{days} hour{'s' if int(days)!=1 else ''}" if hours_mode else f"{days} day{'s' if int(days)!=1 else ''}"
                pd={"product_id":prod["_id"],"duration":label,"description":"","api_duration_id":int(did),
                    "api_duration_days":int(days),"api_stock":int(d.get("stock", 0) or 0),
                    "api_cost":cost,"profit_percent":profit,
                    "original_normal_price":orig_norm,"original_reseller_price":orig_res,
                    "normal_price":normal_price,"reseller_price":reseller_price,"price":normal_price,
                    "global_price_enabled":global_enabled,
                    **({"global_price":global_price} if global_enabled and global_price is not None else {}),
                    "custom_price_enabled":custom_enabled,
                    **({"custom_price":custom_price} if custom_enabled and custom_price is not None else {}),
                    "api_requires_android_id":bool(d.get("requires_android_id",device_bound)),
                    "active":True,"sort":int(did),"updated_at":now()}
                if existing:
                    pd.pop("duration", None)  # Preserve admin duration
                    plans.update_one({"_id":existing["_id"]},{"$set":pd}); plans_updated+=1
                else:
                    pd["created_at"]=now(); plans.insert_one(pd); plans_created+=1
        try:
            bal=await api.balance()
            balance=bal.get("balance") if isinstance(bal,dict) else None
            set_setting("aditya_balance",balance)
            set_setting("aditya_last_sync",now().isoformat())
        except Exception:
            balance=None
        summary=(f"🔄 <b>Aditya API sync complete</b>\n\nProducts: {len(services)}\nCreated: {created}\nUpdated: {updated}\nPlans created: {plans_created}\nPlans updated: {plans_updated}\nProfit: {profit:.2f}%\nProvider balance: {balance if balance is not None else 'unavailable'}")
        if new_api_products:
            await m.answer(summary + f"\n\n📂 <b>{len(new_api_products)} new API product(s) need a category.</b>", parse_mode="HTML")
            await state.set_state(ApiProductCategory.product_id)
            await state.update_data(api_pending_products=new_api_products, api_pending_index=0)
            first=products.find_one({"api_provider":"aditya","api_service_id":new_api_products[0]})
            await m.answer(
                f"📂 <b>Category required</b>\n\nProduct: <b>{escape(str(first.get('name','API Product')))}</b>\n\nEnter the category name. If it is new, it will be created automatically.",
                parse_mode="HTML")
        else:
            await m.answer(summary, parse_mode="HTML")
    except Exception as e:
        await m.answer(f"❌ Aditya API sync failed: {str(e)[:700]}")

@router.message(ApiProductCategory.product_id)
async def api_product_category(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)

    category = (m.text or "").strip()
    if not category:
        return await m.answer("Please enter a category name.")

    data = await state.get_data()
    pending = list(data.get("api_pending_products", []))
    idx = int(data.get("api_pending_index", 0))

    if idx >= len(pending):
        await state.clear()
        return await m.answer("✅ API category assignment is already complete.")

    service_id = pending[idx]

    prod = products.find_one({
        "api_provider": "aditya",
        "api_service_id": service_id
    })

    if not prod:
        await state.update_data(api_pending_index=idx + 1)

        if idx + 1 < len(pending):
            next_service_id = pending[idx + 1]
            nxt = products.find_one({
                "api_provider": "aditya",
                "api_service_id": next_service_id
            })

            if nxt:
                return await m.answer(
                    f"⚠️ Product <b>{escape(str(service_id))}</b> was not found.\n\n"
                    f"📁 <b>Category required</b>\n\n"
                    f"Product: <b>{escape(str(nxt.get('name', 'API Product')))}</b>\n\n"
                    f"Enter the category name.",
                    parse_mode="HTML"
                )

        await state.clear()
        return await m.answer(
            "⚠️ No more API products are waiting for category assignment."
        )

    settings.update_one(
        {"key": "categories"},
        {"$addToSet": {"value": category}},
        upsert=True
    )

    products.update_one(
        {"_id": prod["_id"]},
        {"$set": {
            "category": category,
            "category_assigned": True,
            "active": True,
            "updated_at": now()
        }}
    )

    idx += 1

    if idx < len(pending):
        await state.update_data(api_pending_index=idx)

        next_service_id = pending[idx]
        nxt = products.find_one({
            "api_provider": "aditya",
            "api_service_id": next_service_id
        })

        if nxt:
            return await m.answer(
                f"✅ <b>{escape(str(prod.get('name', 'API Product')))}</b> "
                f"is now listed under <b>{escape(category)}</b>.\n\n"
                f"📁 <b>Category required</b>\n\n"
                f"Product: <b>{escape(str(nxt.get('name', 'API Product')))}</b>\n\n"
                f"Enter the category name.",
                parse_mode="HTML"
            )

    await state.clear()
    return await m.answer(
        f"🎉 <b>All new API products have been categorized and are now listed.</b>",
        parse_mode="HTML"
    )

@router.message(Command("panelstore"))
async def panelstore_setup(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    await m.answer(
        "🛍️ <b>PanelStore Setup</b>\n\n"
        f"API key: {'✅ Configured' if panelstore_configured() else '❌ Missing'}\n"
        "Commands:\n/setpanelstorekey — save/update API key\n"
        "/panelstorebalance — check wallet balance\n"
        "/syncpanelstore — import provider services as products with linked plans\n\n"
        "Catalog import will not delete old records automatically. Use a backup and review before destructive cleanup.",
        parse_mode="HTML")

@router.message(Command("setpanelstorekey"))
async def set_panelstore_key(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    await state.set_state(AdminApiSetup.api_key)
    await state.update_data(panelstore_key_entry=True, banti_api_key_entry=False, banti_master_key_entry=False)
    await m.answer("Send the PanelStore API key in your next message. It will be deleted after saving.")

@router.message(Command("panelstorebalance"))
async def panelstore_balance(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    try:
        data = await PanelStoreAPI().balance()
        bal = data.get("balance", data.get("data", data)) if isinstance(data, dict) else data
        set_setting("panelstore_balance", bal)
        await m.answer(f"💰 <b>PanelStore balance:</b> {escape(str(bal))}", parse_mode="HTML")
    except Exception as e:
        await m.answer(f"❌ PanelStore balance check failed: {escape(str(e)[:400])}", parse_mode="HTML")

@router.message(Command("setpanelstoreprices"))
async def set_panelstore_prices(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)

    parts = (m.text or "").split()
    if len(parts) != 3:
        return await m.answer(
            "Usage: /setpanelstoreprices CUSTOMER_PERCENT RESELLER_PERCENT\n"
            "Example: /setpanelstoreprices 250 75"
        )

    try:
        customer_pct = float(parts[1])
        reseller_pct = float(parts[2])
        if not (0 <= customer_pct <= 10000 and 0 <= reseller_pct <= 10000):
            raise ValueError
    except ValueError:
        return await m.answer("Percentages must be between 0 and 10000.")

    set_setting("panelstore_customer_percent", customer_pct)
    set_setting("panelstore_reseller_percent", reseller_pct)

    changed = 0
    for pl in plans.find({
        "api_provider": "panelstore",
        "api_cost": {"$exists": True}
    }):
        try:
            cost = float(pl.get("api_cost", 0) or 0)
            if cost < 0:
                continue
        except (TypeError, ValueError):
            continue

        customer_price = round(cost * (1 + customer_pct / 100), 2)
        reseller_price = round(cost * (1 + reseller_pct / 100), 2)
        update_fields = {
            "original_normal_price": customer_price,
            "original_reseller_price": reseller_price,
            "updated_at": now(),
        }
        is_fixed = bool(pl.get("manual_price_fixed") or pl.get("global_price_enabled") or pl.get("custom_price_enabled"))
        if not is_fixed:
            update_fields["normal_price"] = customer_price
            update_fields["price"] = customer_price
        if not is_fixed and not pl.get("reseller_price_fixed"):
            update_fields["reseller_price"] = reseller_price
        plans.update_one({"_id": pl["_id"]}, {"$set": update_fields})
        changed += 1

    await m.answer(
        f"PanelStore pricing saved.\nPlans updated: {changed}\n"
        f"Customer markup: {customer_pct}%\n"
        f"Reseller markup: {reseller_pct}%"
    )


async def _prompt_next_panelstore_price(target, state: FSMContext):
    data = await state.get_data()
    queue = list(data.get("ps_pending_plan_ids") or [])
    total = int(data.get("ps_pending_total") or len(queue))
    while queue:
        pid_str = queue.pop(0)
        try:
            pl = plans.find_one({"_id": ObjectId(pid_str)})
        except Exception:
            pl = None
        if not pl:
            continue
        pr = products.find_one({"_id": pl.get("product_id")}) or {}
        idx = total - len(queue)
        await state.update_data(ps_pending_plan_ids=queue, ps_current_plan_id=pid_str, ps_pending_total=total)
        await state.set_state(PanelStorePricePrompt.waiting_price)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⏭️ Skip (Keep Hidden)", callback_data="ps_price_skip", style="primary"),
             InlineKeyboardButton(text="✅ Stop / Finish", callback_data="ps_price_stop", style="danger")],
        ])
        cost = float(pl.get("api_cost", 0) or 0)
        await target.answer(
            f"💰 <b>Set Price for New Synced Plan ({idx}/{total})</b>\n\n"
            f"📦 <b>Product:</b> {escape(str(pr.get('name', 'Product')))}\n"
            f"⏳ <b>Duration:</b> {escape(str(pl.get('duration', pl.get('name', 'Plan'))))} (PID: <code>{escape(str(pl.get('panelstore_pid', '-')))}</code>)\n"
            f"💸 <b>Provider Cost:</b> ₹{cost:.2f}\n\n"
            "Send: <code>CustomerPrice ResellerPrice</code> (e.g. <code>119 59</code>)\n"
            "<i>Until you set the price, this product/plan stays hidden from users.</i>",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return True
    await state.clear()
    await target.answer("✅ All pending PanelStore prices handled!", reply_markup=admin_home())
    return False


@router.message(Command("syncpanelstore"))
async def sync_panelstore(m: Message, state: FSMContext = None, admin_id: int = None):
    """Import PanelStore services grouped into products with individual plans."""
    uid = admin_id if admin_id is not None else m.from_user.id
    if not is_admin(uid):
        return await deny(m)
    if not panelstore_configured():
        return await m.answer("Set the API key first with /setpanelstorekey.")
    try:
        raw = await PanelStoreAPI().services()
        rows = raw.get("services", raw.get("data", raw.get("products", raw.get("result", [])))) if isinstance(raw, dict) else raw
        if isinstance(rows, dict):
            rows = list(rows.values())
        if not isinstance(rows, list):
            return await m.answer("Unexpected PanelStore services response. No catalog changes made.")

        created = updated = plans_created = plans_updated = skipped = 0
        new_plan_ids = []
        customer_pct = float(get_setting("panelstore_customer_percent", 250))
        reseller_pct = float(get_setting("panelstore_reseller_percent", 75))
        seen_families = set()

        for svc in rows:
            if not isinstance(svc, dict):
                skipped += 1
                continue
            pid_raw = svc.get("pid", svc.get("service_id", svc.get("id")))
            try:
                pid = int(pid_raw)
                cost = float(svc.get("price", svc.get("cost", svc.get("rate", svc.get("amount")))))
            except (TypeError, ValueError):
                skipped += 1
                continue

            # Actual PanelStore schema: panel_name is the product family; name is the plan.
            family = str(svc.get("panel_name") or svc.get("product_name") or svc.get("service_name") or f"PanelStore {pid}").strip()
            category = str(svc.get("category") or svc.get("category_name") or "PanelStore").strip() or "PanelStore"
            device = str(svc.get("device_type") or "").strip()
            device_limit = str(svc.get("device_limit") or "").strip()
            family_key = "|".join((category.casefold(), family.casefold(), device.casefold()))
            seen_families.add(family_key)

            prod = products.find_one({"api_provider": "panelstore", "panelstore_family_key": family_key})
            if not prod:
                prod = products.find_one({"api_provider": "panelstore", "panelstore_pid": pid})
            pdoc = {
                "name": family,
                "description": "",
                "category": "",
                "category_assigned": False,
                "api_provider": "panelstore",
                "panelstore_family_key": family_key,
                "delivery_type": "api",
                "active": bool(prod.get("active", False)) if prod else False,
                "updated_at": now(),
            }
            if not prod:
                pdoc["price_pending"] = True
            if prod:
                products.update_one({"_id": prod["_id"]}, {"$set": pdoc, "$unset": {"panelstore_pid": "", "api_service_id": ""}})
                product_id = prod["_id"]
                updated += 1
            else:
                pdoc["created_at"] = now()
                product_id = products.insert_one(pdoc).inserted_id
                created += 1

            plan_name = str(svc.get("name") or svc.get("plan_name") or svc.get("duration") or f"Plan {pid}").strip()
            duration = str(svc.get("duration") or plan_name).strip()
            stock_raw = svc.get("stock", svc.get("quantity", svc.get("available")))
            try:
                stock = int(stock_raw) if stock_raw is not None else None
            except (TypeError, ValueError):
                stock = None
            customer_price = round(cost * (1 + customer_pct / 100), 2)
            reseller_price = round(cost * (1 + reseller_pct / 100), 2)

            # Duplicate product rule: if an equivalent plan for the same product & duration
            # already exists with a cheaper provider cost, keep the cheaper one.
            dup_plan = plans.find_one({
                "product_id": product_id,
                "duration": duration,
                "panelstore_pid": {"$ne": pid},
                "active": True,
            })
            if dup_plan and dup_plan.get("api_cost") is not None:
                try:
                    existing_cost = float(dup_plan.get("api_cost"))
                    if existing_cost <= cost:
                        skipped += 1
                        continue
                    else:
                        plans.update_one({"_id": dup_plan["_id"]}, {"$set": {"active": False, "updated_at": now()}})
                except (TypeError, ValueError):
                    pass

            pl = plans.find_one({"api_provider": "panelstore", "panelstore_pid": pid})
            if pl:
                # Preserve any existing normal_price, reseller_price, price, and global/custom price flags
                # so /syncpanelstore NEVER overwrites prices set by the admin.
                preserved_normal = float(pl.get("normal_price", pl.get("price", customer_price)) or customer_price)
                preserved_reseller = float(pl.get("reseller_price", reseller_price) or reseller_price)
                if pl.get("global_price_enabled") and pl.get("global_price") is not None:
                    preserved_normal = float(pl.get("global_price"))
                elif pl.get("custom_price_enabled") and pl.get("custom_price") is not None:
                    preserved_normal = float(pl.get("custom_price"))
                pl_update = {
                    "product_id": product_id,
                    "name": plan_name,
                    "duration": pl.get("duration") or duration,
                    "description": "",
                    "api_provider": "panelstore",
                    "panelstore_pid": pid,
                    "api_service_id": str(svc.get("service_id", pid)),
                    "api_cost": cost,
                    "original_normal_price": customer_price,
                    "original_reseller_price": reseller_price,
                    "normal_price": preserved_normal,
                    "reseller_price": preserved_reseller,
                    "price": preserved_normal,
                    "active": bool(pl.get("active", True)),
                    "updated_at": now(),
                    "sort": pid,
                }
                if stock is not None:
                    pl_update["api_stock"] = stock
                plans.update_one({"_id": pl["_id"]}, {"$set": pl_update})
                plans_updated += 1
            else:
                pldoc = {
                    "product_id": product_id,
                    "name": plan_name,
                    "duration": duration,
                    "description": "",
                    "api_provider": "panelstore",
                    "panelstore_pid": pid,
                    "api_service_id": str(svc.get("service_id", pid)),
                    "api_cost": cost,
                    "original_normal_price": customer_price,
                    "original_reseller_price": reseller_price,
                    "normal_price": customer_price,
                    "reseller_price": reseller_price,
                    "price": customer_price,
                    "active": False,
                    "price_pending": True,
                    "created_at": now(),
                    "updated_at": now(),
                    "sort": pid,
                }
                if stock is not None:
                    pldoc["api_stock"] = stock
                ins_pl = plans.insert_one(pldoc)
                new_plan_ids.append(str(ins_pl.inserted_id))
                plans_created += 1

        set_setting("panelstore_last_sync", now().isoformat())
        pending_all = [str(x["_id"]) for x in plans.find({"api_provider": "panelstore", "price_pending": True}, {"_id": 1}).sort("sort", 1)]
        await m.answer(
            "✅ <b>PanelStore sync finished</b>\n"
            f"Products created/updated: {created}/{updated}\n"
            f"Plans created/updated: {plans_created}/{plans_updated}\n"
            f"Skipped: {skipped}\n"
            f"Pending price setup (hidden from users): <b>{len(pending_all)}</b>",
            parse_mode="HTML",
        )
        if state is not None and pending_all:
            await state.update_data(ps_pending_plan_ids=pending_all, ps_pending_total=len(pending_all))
            await _prompt_next_panelstore_price(m, state)
    except Exception as e:
        await m.answer(f"❌ PanelStore sync failed: {escape(str(e)[:500])}", parse_mode="HTML")



@router.message(PanelStorePricePrompt.waiting_price)
async def ps_price_input(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    parts = (m.text or "").strip().split()
    try:
        if len(parts) == 1:
            cust = res = float(parts[0])
        elif len(parts) >= 2:
            cust = float(parts[0])
            res = float(parts[1])
        else:
            raise ValueError
        if cust <= 0 or res <= 0:
            raise ValueError
    except ValueError:
        return await m.answer("Send valid positive prices like: <code>119 59</code> (Customer Reseller)", parse_mode="HTML")

    data = await state.get_data()
    pid_str = data.get("ps_current_plan_id")
    if pid_str:
        pl = plans.find_one({"_id": ObjectId(pid_str)})
        if pl:
            plans.update_one(
                {"_id": pl["_id"]},
                {"$set": {
                    "normal_price": cust,
                    "price": cust,
                    "reseller_price": res,
                    "manual_price_fixed": True,
                    "reseller_price_fixed": True,
                    "price_pending": False,
                    "active": True,
                    "updated_at": now(),
                }},
            )
            products.update_one(
                {"_id": pl["product_id"]},
                {"$set": {"active": True, "price_pending": False, "updated_at": now()}},
            )
            await m.answer(f"✅ Price saved & activated: Customer ₹{cust:.2f} | Reseller ₹{res:.2f}")
    await _prompt_next_panelstore_price(m, state)


@router.callback_query(F.data == "ps_price_skip")
async def ps_price_skip(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await c.answer("Skipped (kept hidden).")
    await _prompt_next_panelstore_price(c.message, state)


@router.callback_query(F.data == "ps_price_stop")
async def ps_price_stop(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    await c.message.edit_text("⏸️ Stopped price setup. Unpriced plans remain hidden from users.", reply_markup=admin_home())
    await c.answer()

@router.message(Command("banti"))
async def banti_status(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=(m.text or "").split()
    if len(parts)==2 and parts[1].lower() in ("on","off"):
        enabled=parts[1].lower()=="on"
        if enabled and not (settings.find_one({"key":"banti_api_key"}) and settings.find_one({"key":"banti_master_key"})):
            return await m.answer("Set both credentials first: /setbantiapikey and /setbantimasterkey")
        set_setting("banti_enabled",enabled)
        if not enabled:
            # Disable only Banti plans. Keep a shared product visible when it still has
            # an active non-Banti plan; remember prior active state before hiding it.
            for pl in plans.find({"api_provider":"banti","active":True,"provider_options":{"$exists":False}}):
                plans.update_one({"_id":pl["_id"]},{"$set":{"active":False,"banti_plan_disabled":True}})
            for prod in products.find({"active":True}):
                other=plans.count_documents({"product_id":prod["_id"],"active":True,"api_provider":{"$ne":"banti"}})
                banti=plans.count_documents({"product_id":prod["_id"],"banti_plan_disabled":True})
                if banti and not other:
                    products.update_one({"_id":prod["_id"]},{"$set":{"active":False,"banti_product_disabled":True}})
        else:
            plans.update_many({"api_provider":"banti","banti_plan_disabled":True},{"$set":{"active":True},"$unset":{"banti_plan_disabled":""}})
            products.update_many({"banti_product_disabled":True},{"$set":{"active":True},"$unset":{"banti_product_disabled":""}})
        return await m.answer("Banti provider " + ("enabled." if enabled else "disabled. Banti-only products hidden."))
    enabled=bool(get_setting("banti_enabled",False))
    key_ok=bool(str(get_setting("banti_api_key","")).strip())
    master_ok=bool(str(get_setting("banti_master_key","")).strip())
    await m.answer(
        "🟣 <b>BANTI BHAIYA</b>\n\n"
        f"Provider: {'🟢 ON' if enabled else '🔴 OFF'}\n"
        f"API key: {'✅ Saved' if key_ok else '❌ Missing'}\n"
        f"Master key: {'✅ Saved' if master_ok else '❌ Missing'}\n"
        f"USD conversion: ₹{banti_usd_rate():g} / USD\n\n"
        "/setbantiapikey — save API key\n/setbantimasterkey — save x-master-key\n"
        "/banti on|off — provider toggle\n/bantirate 28 — set INR per USD\n"
        "/bantimap PLAN_ID PRODUCT_ID DURATION USD_COST [device] — map a plan\n\n"
        "/bantiimport builtin — import Banti catalog\n/bantipending — products needing category\n/bantisetcat 166,142 CATEGORY — permanent category\n/bantilink BANTI_PID PRODUCT_ID — merge with existing product (cheapest provider wins)\n\nLive Banti catalog/balance/status API is not documented, so the catalog comes from the product table.",
        parse_mode="HTML")

@router.message(Command("setbantiapikey"))
async def set_banti_api_key(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    await state.set_state(AdminApiSetup.api_key)
    await state.update_data(banti_api_key_entry=True)
    await m.answer("Send the Banti API key in your next message. It will be deleted after saving.")

@router.message(Command("setbantimasterkey"))
async def set_banti_master_key(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    await state.set_state(AdminApiSetup.api_key)
    await state.update_data(banti_master_key_entry=True)
    await m.answer("Send the Banti x-master-key value in your next message. It will be deleted after saving.")

@router.message(Command("bantirate"))
async def set_banti_rate(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=(m.text or "").split()
    try: rate=float(parts[1])
    except Exception: return await m.answer("Usage: /bantirate 28")
    if not 0.01 <= rate <= 10000: return await m.answer("Rate must be between 0.01 and 10000.")
    set_setting("banti_usd_inr_rate",rate)
    from app import banti_catalog as _bc
    _cp,_rp=_banti_markup()
    changed=_bc.reprice_plans(plans, rate, _cp, _rp)
    await m.answer(f"✅ Banti conversion rate set to ₹{rate:g}/USD. Updated {changed} mapped plans' reseller costs.")

@router.message(Command("bantimap"))
async def banti_map_plan(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=(m.text or "").split(maxsplit=5)
    if len(parts) < 5:
        return await m.answer("Usage: /bantimap PLAN_ID PRODUCT_ID DURATION USD_COST [device]\nExample: /bantimap PLAN_OBJECT_ID 109 30 Days 0.50")
    # Preserve duration strings containing spaces by parsing the final tokens from the right.
    raw=(m.text or "").split()
    if len(raw) not in (5,6): return await m.answer("Use: /bantimap PLAN_ID PRODUCT_ID DURATION USD_COST [device]. Use underscores inside multi-word durations, e.g. 30_Days.")
    plan_id, product_id, duration, cost_s = raw[1:5]
    try:
        pl=plans.find_one({"_id":ObjectId(plan_id)})
        cost_usd=float(cost_s.replace(",","."))
    except Exception:
        return await m.answer("Invalid plan ID or USD cost.")
    if not pl: return await m.answer("Plan not found.")
    if cost_usd < 0: return await m.answer("USD cost cannot be negative.")
    device_bound=(len(raw)==6 and raw[5].lower() in ("device","v1","true","yes"))
    rate=banti_usd_rate(); cost_inr=round(cost_usd*rate,2)
    product=products.find_one({"_id":pl.get("product_id")}) or {}
    if not product: return await m.answer("Parent product not found.")
    plans.update_one({"_id":pl["_id"]},{"$set":{
        "api_provider":"banti","banti_product_id":str(product_id),"banti_duration":duration.replace("_"," "),
        "api_cost_usd":cost_usd,"api_cost":cost_inr,"api_cost_inr":cost_inr,
        "api_requires_android_id":device_bound,"delivery_type":"api","updated_at":now()
    }})
    await m.answer(f"✅ Banti mapping saved.\nProduct: {escape(str(product.get('name','')))}\nPID: <code>{escape(str(product_id))}</code>\nDuration: {escape(duration.replace('_',' '))}\nReseller cost: ₹{cost_inr:.2f} (USD {cost_usd:g} × ₹{rate:g})\nDevice-bound: {'Yes' if device_bound else 'No'}")

@router.message(Command("api_setup"))
async def api_setup(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    base = settings.find_one({"key":"aditya_api_base_url"})
    enabled = settings.find_one({"key":"aditya_enabled"})
    await m.answer(
        "🔌 <b>RESELLER API SETUP</b>\n\n"
        f"Status: {'🟢 ON' if enabled and enabled.get('value') else '🔴 OFF'}\n"
        f"API key: {'✅ Configured' if aditya_configured() else '❌ Missing'}\n"
        f"Base URL: <code>{(base or {}).get('value','https://adityareseller.shop/aditya/api/reseller')}</code>\n\n"
        "Commands:\n"
        "/setadityakey — securely save/update the provider key\n"
        "/setadityabase URL — change the provider URL\n"
        "/setapi on|off — enable or disable API sales\n"
        "/syncapi — import products and plans\n"
        "/adityabalance — check provider balance",
        parse_mode="HTML")

@router.message(Command("setadityakey"))
async def setadityakey(m:Message, state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    await state.set_state(AdminApiSetup.api_key)
    await m.answer("Send the Aditya API key in your next message. It will be deleted after saving.")

@router.message(AdminApiSetup.api_key)
async def save_adityakey(m:Message, state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    key=(m.text or "").strip()
    data = await state.get_data()
    if data.get("panelstore_key_entry"):
        if not key or len(key) < 8:
            return await m.answer("That key looks invalid. Send the API key again.")
        set_setting("panelstore_api_key", key)
        await state.clear()
        try: await m.delete()
        except Exception: pass
        return await m.answer("✅ PanelStore API key saved. Run /panelstorebalance to test it, then /syncpanelstore to import the catalog.")
    if data.get("banti_api_key_entry"):
        if not key or len(key) < 8:
            return await m.answer("That key looks invalid. Send the Banti API key again.")
        set_setting("banti_api_key", key)
        await state.clear()
        try: await m.delete()
        except Exception: pass
        return await m.answer("✅ Banti API key saved securely. Now set the master key with /setbantimasterkey.")
    if data.get("banti_master_key_entry"):
        if not key or len(key) < 8:
            return await m.answer("That key looks invalid. Send the Banti master key again.")
        set_setting("banti_master_key", key)
        await state.clear()
        try: await m.delete()
        except Exception: pass
        return await m.answer("✅ Banti master key saved securely. Enable with /banti on after mapping products.")
    if not key or len(key) < 8:
        return await m.answer("That key looks invalid. Send the API key again.")
    set_setting("aditya_api_key", key)
    set_setting("aditya_enabled", True)
    await state.clear()
    try: await m.delete()
    except Exception: pass
    await m.answer("✅ Aditya API key saved and API sales enabled. Run /syncapi now.")

@router.message(Command("setadityabase"))
async def setadityabase(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2 or not parts[1].startswith(("http://","https://")):
        return await m.answer("Usage: /setadityabase https://provider.example/api/reseller")
    set_setting("aditya_api_base_url", parts[1].strip().rstrip("/"))
    await m.answer("✅ Aditya API base URL saved.")

@router.message(Command("setapi"))
async def setapi(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split()
    if len(parts)!=2 or parts[1].lower() not in ("on","off"):
        return await m.answer("Usage: /setapi on|off")
    set_setting("aditya_enabled", parts[1].lower()=="on")
    await m.answer("✅ Reseller API "+("enabled." if parts[1].lower()=="on" else "disabled."))

@router.message(Command("adityabalance"))
async def aditya_balance(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    if not aditya_configured():
        return await m.answer("ℹ️ Configure the provider first with /api_setup and /setadityakey.")
    try:
        data=await AdityaResellerAPI().balance()
        bal=data.get("balance") if isinstance(data,dict) else data
        set_setting("aditya_balance",bal)
        await m.answer(f"💰 <b>Aditya reseller balance:</b> {bal}",parse_mode="HTML")
    except Exception as e:
        await m.answer(f"❌ Balance check failed: {str(e)[:500]}")

@router.message(Command("addcoupon"))
async def coupon_start(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    await state.set_state(AddCoupon.code); await m.answer("🎟️ Enter coupon code (e.g. WELCOME20):")

@router.message(AddCoupon.code)
async def coupon_code(m,state):
    code=m.text.strip().upper().replace(" ","")
    if not 3<=len(code)<=30:return await m.answer("Coupon must be 3-30 characters.")
    if coupons.find_one({"code":code}):return await m.answer("Coupon already exists.")
    await state.update_data(code=code);await state.set_state(AddCoupon.discount_type)
    await m.answer("Discount type: percent or fixed")

@router.message(AddCoupon.discount_type)
async def coupon_type(m,state):
    v=m.text.strip().lower()
    if v not in ("percent","fixed"):return await m.answer("Type percent or fixed.")
    await state.update_data(discount_type=v);await state.set_state(AddCoupon.discount)
    await m.answer("Discount value (e.g. 20 for 20% or 50 for ₹50):")

@router.message(AddCoupon.discount)
async def coupon_discount(m,state):
    try:v=float(m.text.strip()); assert v>0
    except:return await m.answer("Enter a positive number.")
    d=await state.get_data()
    if d["discount_type"]=="percent" and v>100:return await m.answer("Percentage cannot exceed 100.")
    await state.update_data(discount=v);await state.set_state(AddCoupon.min_order);await m.answer("Minimum order amount (0 for none):")

@router.message(AddCoupon.min_order)
async def coupon_min(m,state):
    try:v=float(m.text.strip()); assert v>=0
    except:return await m.answer("Enter 0 or a valid amount.")
    await state.update_data(min_order=v);await state.set_state(AddCoupon.max_discount)
    await m.answer("Maximum discount (0 for unlimited):")

@router.message(AddCoupon.max_discount)
async def coupon_max(m,state):
    try:v=float(m.text.strip()); assert v>=0
    except:return await m.answer("Enter 0 or a valid amount.")
    await state.update_data(max_discount=v);await state.set_state(AddCoupon.usage_limit)
    await m.answer("Total usage limit (0 for unlimited):")

@router.message(AddCoupon.usage_limit)
async def coupon_usage(m,state):
    try:v=int(m.text.strip()); assert v>=0
    except:return await m.answer("Enter 0 or a whole number.")
    await state.update_data(usage_limit=v);await state.set_state(AddCoupon.per_user_limit)
    await m.answer("Per-user usage limit (0 for unlimited):")

@router.message(AddCoupon.per_user_limit)
async def coupon_user_limit(m,state):
    try:v=int(m.text.strip()); assert v>=0
    except:return await m.answer("Enter 0 or a whole number.")
    await state.update_data(per_user_limit=v);await state.set_state(AddCoupon.expires)
    await m.answer("Expiry UTC as YYYY-MM-DD, or 0 for no expiry:")

@router.message(AddCoupon.expires)
async def coupon_save(m,state):
    from datetime import datetime, timezone
    value=m.text.strip()
    if value=="0": exp=None
    else:
        try:exp=datetime.strptime(value,"%Y-%m-%d").replace(hour=23,minute=59,second=59,tzinfo=timezone.utc)
        except:return await m.answer("Use YYYY-MM-DD or 0.")
    d=await state.get_data();d.update({"expires_at":exp,"active":True,"used_count":0,"created_at":now()})
    coupons.insert_one(d);await state.clear()
    await m.answer(f"✅ Coupon <b>{d['code']}</b> created.",parse_mode="HTML")

@router.message(Command("coupons"))
async def coupon_list(m):
    if not is_admin(m.from_user.id):return await deny(m)
    rows=list(coupons.find().sort("created_at",-1))
    if not rows:return await m.answer("No coupons.")
    lines=[]
    for c in rows:
        val=f"{c['discount']}%" if c["discount_type"]=="percent" else f"₹{c['discount']}"
        lines.append(f"• <code>{c['code']}</code> — {val} — used {c.get('used_count',0)} — {'🟢' if c.get('active') else '🔴'}")
    await m.answer("🎟️ <b>Coupons</b>\n\n"+"\n".join(lines),parse_mode="HTML")

@router.message(Command("disablecoupon"))
async def coupon_disable(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /disablecoupon CODE")
    r=coupons.update_one({"code":parts[1].strip().upper()},{"$set":{"active":False,"updated_at":now()}})
    await m.answer("✅ Coupon disabled." if r.modified_count else "Coupon not found.")

@router.message(Command("deletecoupon"))
async def coupon_delete(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /deletecoupon CODE")
    r=coupons.delete_one({"code":parts[1].strip().upper()})
    await m.answer("🗑️ Coupon deleted." if r.deleted_count else "Coupon not found.")


@router.message(Command("setqr"))
async def setqr(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id):return await deny(m)
    await state.set_state(QRSetup.photo);await m.answer("📷 Send the UPI QR image now.")
@router.message(QRSetup.photo)
async def saveqr(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id):return
    if not m.photo:return await m.answer("Please send a photo.")
    set_setting("upi_qr_file_id",m.photo[-1].file_id);await state.clear();await m.answer("✅ UPI QR updated.")

    paid=list(orders.find({"status":"completed"}))
    revenue=sum(float(x.get("final_amount",x.get("amount",0))) for x in paid)
    today=datetime.now(timezone.utc).date()
    today_paid=[x for x in paid if hasattr(x.get("paid_at"),"date") and x["paid_at"].date()==today]
    today_rev=sum(float(x.get("amount",0)) for x in today_paid)
    await m.answer(
      f"🛠️ <b>{STORE_NAME} ADMIN PANEL</b>\n\n"
      f"👥 Users: <b>{users.count_documents({})}</b>\n"
      f"📦 Active products: <b>{products.count_documents({'active':True})}</b>\n"
      f"📂 Categories: <b>{len([x for x in products.distinct('category',{'active':True}) if x])}</b>\n"
      f"🧾 Orders: <b>{orders.count_documents({})}</b>\n"
      f"⏳ Pending payments: <b>{payments.count_documents({'status':'pending_review'})}</b>\n"
      f"💰 Total revenue: <b>₹{revenue:.2f}</b>\n"
      f"📈 Today: <b>₹{today_rev:.2f}</b>\n"
      f"📈 API services: <b>{products.count_documents({'api_service_id':{'$exists':True,'$ne':''}})}</b>\n\n"
      "<b>Products</b>\n/addproduct\n/products\n/editproduct ID\n/deleteproduct ID\n"
      "/addcategory\n/categories\n/deletecategory NAME\n/setproductcategory PRODUCT_ID\n\n"
      "<b>PanelStore</b>\n/panelstore\n/setpanelstorekey\n/panelstorebalance\n/syncpanelstore\n\n"
      "<b>Banti Bhaiya</b>\n/banti\n/setbantiapikey\n/setbantimasterkey\n/banti on|off\n/bantirate 28\n/bantimap PLAN_ID PRODUCT_ID DURATION USD_COST [device]\n\n"
      "<b>Orders & payments</b>\n/orders\n/order ID\n/payments\n\n"
      "<b>Users</b>\n/users\n/user TELEGRAM_ID\n/blockuser ID\n/unblockuser ID\n\n"
      "<b>Store</b>\n/settings\n/setstore FIELD VALUE\n/broadcast",
      parse_mode="HTML", reply_markup=admin_home())

@router.message(Command("addcategory"))
async def addcategory(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    await state.set_state(AddCategory.name); await m.answer("📂 Enter the new category name:")

@router.message(AddCategory.name)
async def savecategory(m:Message,state:FSMContext):
    name=m.text.strip()
    if not name or len(name)>50: return await m.answer("Enter a category name up to 50 characters.")
    # Categories are stored separately so empty categories can exist.
    settings.update_one({"key":"categories"},{"$addToSet":{"value":name}},upsert=True)
    await state.clear(); await m.answer(f"✅ Category <b>{name}</b> created.",parse_mode="HTML")

@router.message(Command("categories"))
async def categories_admin(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    explicit=get_setting("categories",[])
    used=[x for x in products.distinct("category") if x]
    names=sorted(set((explicit if isinstance(explicit,list) else [])+used))
    await m.answer("📂 <b>Categories</b>\n\n"+("\n".join(f"• {x}" for x in names) or "No categories."),parse_mode="HTML")

@router.message(Command("deletecategory"))
async def deletecategory(m:Message, state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /deletecategory NAME")
    name=parts[1].strip()
    product_rows=list(products.find({"category":name},{"_id":1}))
    product_ids=[p["_id"] for p in product_rows]
    plan_count=plans.count_documents({"product_id":{"$in":product_ids}}) if product_ids else 0
    explicit=get_setting("categories",[])
    exists=bool(product_ids) or (isinstance(explicit,list) and name in explicit)
    if not exists:
        return await m.answer(f"❌ Category <b>{escape(name)}</b> was not found.",parse_mode="HTML")
    await state.update_data(delete_category_name=name)
    kb=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑️ Confirm Permanent Delete",callback_data="deletecategory_confirm",style="danger")],
        [InlineKeyboardButton(text="❌ Cancel",callback_data="deletecategory_cancel",style="primary")],
    ])
    await m.answer(
        f"⚠️ <b>PERMANENT CATEGORY DELETION</b>\n\n"
        f"Category: <b>{escape(name)}</b>\n"
        f"Products to delete: <b>{len(product_ids)}</b>\n"
        f"Plans to delete: <b>{plan_count}</b>\n\n"
        "Existing order history will be preserved. This action cannot be undone.",
        reply_markup=kb,parse_mode="HTML")

@router.callback_query(F.data=="deletecategory_cancel")
async def deletecategory_cancel(c:CallbackQuery,state:FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    await state.update_data(delete_category_name=None)
    await c.message.edit_text("✅ Category deletion cancelled.")
    await c.answer()

@router.callback_query(F.data=="deletecategory_confirm")
async def deletecategory_confirm(c:CallbackQuery,state:FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    data=await state.get_data(); name=data.get("delete_category_name")
    if not name: return await c.answer("Deletion request expired. Run /deletecategory again.",show_alert=True)
    product_rows=list(products.find({"category":name},{"_id":1}))
    product_ids=[p["_id"] for p in product_rows]
    deleted_plans=plans.delete_many({"product_id":{"$in":product_ids}}).deleted_count if product_ids else 0
    deleted_products=products.delete_many({"_id":{"$in":product_ids}}).deleted_count if product_ids else 0
    settings.update_one({"key":"categories"},{"$pull":{"value":name}})
    icons=get_setting("category_icons",{})
    if isinstance(icons,dict) and name in icons:
        icons.pop(name,None)
        settings.update_one({"key":"category_icons"},{"$set":{"value":icons,"updated_at":now()}},upsert=True)
    await state.update_data(delete_category_name=None)
    await c.message.edit_text(
        f"✅ <b>Category permanently deleted</b>\n\n"
        f"Category: <b>{escape(str(name))}</b>\n"
        f"Products deleted: <b>{deleted_products}</b>\n"
        f"Plans deleted: <b>{deleted_plans}</b>",parse_mode="HTML")
    await c.answer("Category deleted.")

# Existing product creation flow
@router.message(Command("addproduct"))
async def add_start(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    await state.set_state(AddProduct.name); await m.answer("📦 Product name:")

@router.message(AddProduct.name)
async def add_name(m,state):
    await state.update_data(name=m.text.strip(), description="")
    await state.set_state(AddProduct.price)
    await m.answer("Price in INR:")

@router.message(AddProduct.description)
async def add_desc(m,state):
    await state.update_data(description="")
    await state.set_state(AddProduct.price)
    await m.answer("Price in INR:")

@router.message(AddProduct.price)
async def add_price(m,state):
    try:v=float(m.text.strip()); assert v>0
    except: return await m.answer("Enter a valid positive price.")
    await state.update_data(price=v); await state.set_state(AddProduct.category)
    cats=get_setting("categories",[])
    await m.answer("Category:\n"+("\n".join(f"• {x}" for x in cats) if isinstance(cats,list) and cats else "Type a new category."))

@router.message(AddProduct.category)
async def add_category(m,state):
    cat=m.text.strip()
    await state.update_data(category=cat)
    # Automatically register new category
    settings.update_one({"key":"categories"},{"$addToSet":{"value":cat}},upsert=True)
    await state.set_state(AddProduct.delivery_type); await m.answer("Delivery type: file / text / url")

@router.message(AddProduct.delivery_type)
async def add_type(m,state):
    v=m.text.strip().lower()
    if v not in ("file","text","url"): return await m.answer("Choose file, text, or url.")
    await state.update_data(delivery_type=v); await state.set_state(AddProduct.delivery_value)
    await m.answer("Send the product file, text, or URL:")

@router.message(AddProduct.delivery_value)
async def add_value(m,state):
    d=await state.get_data()
    if d["delivery_type"]=="file":
        if not m.document:return await m.answer("Send the product as a document.")
        value=m.document.file_id
    else:
        value=(m.text or "").strip()
        if not value:return await m.answer("Please provide a value.")
    products.insert_one({**d,"delivery_value":value,"active":True,"created_at":now(),"updated_at":now()})
    await state.clear(); await m.answer("✅ Product added.")

async def _answer_chunks(m: Message, text: str, parse_mode: str = "HTML", chunk_size: int = 3500):
    """Send long admin listings without hitting Telegram's 4096 character limit."""
    text = text or ""
    if len(text) <= chunk_size:
        return await m.answer(text, parse_mode=parse_mode)
    lines = text.split("\n")
    chunk = []
    size = 0
    for line in lines:
        extra = len(line) + 1
        if chunk and size + extra > chunk_size:
            await m.answer("\n".join(chunk), parse_mode=parse_mode)
            chunk = []
            size = 0
        chunk.append(line)
        size += extra
    if chunk:
        await m.answer("\n".join(chunk), parse_mode=parse_mode)

@router.message(Command("products"))
async def product_list(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)
    rows = list(products.find().sort("created_at", -1).limit(300))
    if not rows:
        return await m.answer("No products/services found.")

    lines = ["📦 <b>PRODUCTS / SERVICES</b>", ""]
    for p in rows:
        mongo_id = str(p.get("_id", "-"))
        name = escape(str(p.get("name") or "Unnamed service"))
        active = "🟢" if p.get("active", True) else "🔴"
        api_service_id = p.get("api_service_id")
        plan_count = plans.count_documents({"product_id": p.get("_id")})
        lines.append(f"{active} <b>{name}</b>")
        lines.append(f"Service Object ID: <code>{mongo_id}</code>")
        if api_service_id not in (None, ""):
            lines.append(f"API Service ID: <code>{api_service_id}</code>")
        lines.append(f"Category: <b>{escape(str(p.get('category') or 'Not assigned'))}</b>")
        lines.append(f"Plans: <b>{plan_count}</b>")
        lines.append("")

    lines.append("Use <code>/plans SERVICE_ID</code> with either the Service Object ID or API Service ID.")
    await _answer_chunks(m, "\n".join(lines))

@router.message(Command("deleteproduct"))
async def delete_product(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /deleteproduct PRODUCT_ID")
    try:oid=ObjectId(parts[1])
    except:return await m.answer("Invalid product ID.")
    r=products.update_one(
        {"_id": oid, "deleted": {"$ne": True}},
        {"$set": {
            "active": False,
            "deleted": True,
            "deleted_at": now(),
            "deleted_by": int(m.from_user.id),
            "deleted_reason": "admin_deleteproduct",
            "updated_at": now(),
        }},
    )
    await m.answer("✅ Product moved to 🗑️ Deleted Products. Plans and order history were preserved." if r.modified_count else "Product not found or already archived.")


# Products transcribed from the two admin screenshots. Exact normalized matching only:
# no fuzzy matching, no provider/API calls, and no product/plan/order hard deletion.
PHOTO_DUPLICATE_PRODUCT_NAMES = [
    # Exactly 15 requested product names, using the spellings confirmed by the admin.
    "XYZ CHEATS APKMOD",
    "AIM HACK ANDRIOD + IOS",
    "BR MODS PC",
    "DRIP 8BP EZTEAM",
    "DRIPCLIENT FF NONROOT APKMOD",
    "HG CHEATS FF APKMOD ANDROID",
    "PATOTEAM BLUE",
    "PATOTEAM ORENGE",
    "PATOTEAM REGEDIT ORANGE",
    "SLIENT CHEATS PROXY",
    "CLOUD CODM IOS",
    "DRIPCLIENT PROXY FF NONROOT ANDROID",
    "DRIPCLIENT WIRE FF ALL",
    "HG CHEATS ANDROID PROXY FF NONROOT",
    "MIGUL IPHONE IOS FF",
]

def _product_name_key(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


@router.message(Command("archive_photo_products"))
async def archive_photo_products_preview(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    wanted = {_product_name_key(x) for x in PHOTO_DUPLICATE_PRODUCT_NAMES}
    rows = list(products.find({"deleted": {"$ne": True}}))
    matched = [p for p in rows if _product_name_key(p.get("name")) in wanted]
    matched_keys = {_product_name_key(p.get("name")) for p in matched}
    missing = [x for x in PHOTO_DUPLICATE_PRODUCT_NAMES if _product_name_key(x) not in matched_keys]

    # The admin explicitly requested both duplicate AIM HACK records be archived.
    # Every other requested name must match exactly once; AIM HACK must match twice.
    counts = {}
    for p in matched:
        key = _product_name_key(p.get("name"))
        counts[key] = counts.get(key, 0) + 1
    intentional_duplicate_key = _product_name_key("AIM HACK ANDRIOD + IOS")
    unexpected_duplicates = [
        name for name in PHOTO_DUPLICATE_PRODUCT_NAMES
        if counts.get(_product_name_key(name), 0) > (2 if _product_name_key(name) == intentional_duplicate_key else 1)
    ]
    wrong_aim_count = counts.get(intentional_duplicate_key, 0) != 2

    if not matched:
        await state.update_data(photo_archive_ids=[])
        return await m.answer(
            "No exact product-name matches found. Nothing was changed. "
            "Check /products and compare the names before archiving."
        )

    safe_to_confirm = not missing and not unexpected_duplicates and not wrong_aim_count and len(matched) == len(PHOTO_DUPLICATE_PRODUCT_NAMES) + 1
    await state.update_data(
        photo_archive_ids=[str(p["_id"]) for p in matched] if safe_to_confirm else []
    )
    lines = [
        "🗑️ <b>ARCHIVE PREVIEW</b>",
        "",
        f"Exact product records: <b>{len(matched)}/{len(PHOTO_DUPLICATE_PRODUCT_NAMES) + 1}</b> (15 names; both AIM HACK records included)",
        "These products will be hidden from the customer shop.",
        "Plans, orders, payments and provider mappings will remain untouched.",
        "",
        *[f"• {escape(str(p.get('name') or 'Unnamed'))}" for p in matched],
    ]
    if missing:
        lines += ["", f"Not found by exact name ({len(missing)}):"]
        lines += [f"• {escape(x)}" for x in missing]
    if counts.get(intentional_duplicate_key, 0) == 2:
        lines += ["", "ℹ️ Both AIM HACK duplicate records will be archived, as requested."]
    if unexpected_duplicates:
        lines += ["", "⚠️ Unexpected duplicate database records; no archive confirmation:"]
        lines += [f"• {escape(x)} ({counts[_product_name_key(x)]} records)" for x in unexpected_duplicates]
    if wrong_aim_count:
        lines += ["", f"⚠️ AIM HACK records found: {counts.get(intentional_duplicate_key, 0)}; expected exactly 2."]
    if safe_to_confirm:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🗑️ Confirm Archive 16 Records", callback_data="photo_archive_confirm", style="danger")],
            [InlineKeyboardButton(text="Cancel", callback_data="photo_archive_cancel", style="primary")],
        ])
    else:
        lines += ["", "⚠️ No archive confirmation: all 15 names must match, with exactly 2 AIM HACK records and no other duplicates."]
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Cancel", callback_data="photo_archive_cancel", style="primary")],
        ])
    await m.answer("\n".join(lines), reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data == "photo_archive_cancel")
async def photo_archive_cancel(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.update_data(photo_archive_ids=[])
    await c.message.edit_text("Archive cancelled. No products were changed.")
    await c.answer()

@router.callback_query(F.data == "photo_archive_confirm")
async def photo_archive_confirm(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    data = await state.get_data()
    raw_ids = data.get("photo_archive_ids") or []
    valid_ids = []
    for raw in raw_ids:
        try:
            valid_ids.append(ObjectId(raw))
        except Exception:
            continue
    if not valid_ids:
        return await c.answer("Preview expired. Run /archive_photo_products again.", show_alert=True)
    result = products.update_many(
        {"_id": {"$in": valid_ids}, "deleted": {"$ne": True}},
        {"$set": {
            "active": False,
            "deleted": True,
            "deleted_at": now(),
            "deleted_by": int(c.from_user.id),
            "deleted_reason": "photo_duplicate_cleanup",
            "updated_at": now(),
        }},
    )
    await state.update_data(photo_archive_ids=[])
    await c.message.edit_text(
        f"✅ Archived <b>{result.modified_count}</b> exact-match products.\n"
        "Plans, orders and payment history were preserved.\n"
        "Open Admin → Product Content → Deleted Products to review or restore.",
        parse_mode="HTML",
    )
    await c.answer("Archive complete.")

@router.message(Command("deletedproducts"))
async def deleted_products_command(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)
    rows = list(products.find({"deleted": True}).sort("deleted_at", -1).limit(100))
    if not rows:
        return await m.answer("🗑️ Deleted Products is empty.")
    lines = ["🗑️ <b>DELETED PRODUCTS</b>", ""]
    for p in rows:
        lines.append(f"• <b>{escape(str(p.get('name') or 'Unnamed'))}</b>")
        lines.append(f"ID: <code>{p['_id']}</code>")
    lines.append("\nRestore with: /restoreproduct PRODUCT_ID")
    await _answer_chunks(m, "\n".join(lines))

@router.message(Command("restoreproduct"))
async def restore_product_command(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)
    parts = (m.text or "").split(maxsplit=1)
    if len(parts) != 2:
        return await m.answer("Usage: /restoreproduct PRODUCT_ID")
    try:
        oid = ObjectId(parts[1].strip())
    except Exception:
        return await m.answer("Invalid product ID.")
    result = products.update_one(
        {"_id": oid, "deleted": True},
        {"$set": {"active": True, "updated_at": now()},
         "$unset": {"deleted": "", "deleted_at": "", "deleted_by": "", "deleted_reason": ""}},
    )
    await m.answer("♻️ Product restored to the customer shop." if result.modified_count else "Archived product not found.")

@router.message(Command("editproduct"))
async def edit_product(m,state):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /editproduct PRODUCT_ID")
    try:oid=ObjectId(parts[1])
    except:return await m.answer("Invalid product ID.")
    if not products.find_one({"_id":oid}):return await m.answer("Product not found.")
    await state.update_data(product_id=oid); await state.set_state(EditProduct.field)
    await m.answer("Field: name / price / category / delivery_value\n\nFor category, send an existing category or a new category name.")

@router.message(EditProduct.field)
async def edit_field(m,state):
    if m.text.strip().lower() not in {"name","price","category","delivery_value"}:return await m.answer("Invalid field. Choose: name, price, category, or delivery_value.")
    await state.update_data(field=m.text.strip().lower()); await state.set_state(EditProduct.value); await m.answer("New value:")

@router.message(EditProduct.value)
async def edit_value(m,state):
    d=await state.get_data();v=m.text.strip()
    if d["field"]=="price":
        try:v=float(v)
        except:return await m.answer("Invalid price.")
    if d["field"]=="category":settings.update_one({"key":"categories"},{"$addToSet":{"value":v}},upsert=True)
    products.update_one({"_id":d["product_id"]},{"$set":{d["field"]:v,"updated_at":now()}})
    await state.clear();await m.answer("✅ Product updated.")

# User management
@router.message(Command("setproductcategory"))
async def set_product_category_start(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    parts = m.text.split(maxsplit=1)
    if len(parts) != 2:
        return await m.answer("Usage: /setproductcategory PRODUCT_ID")
    try:
        oid = ObjectId(parts[1].strip())
    except Exception:
        return await m.answer("Invalid product ID.")
    product = products.find_one({"_id": oid})
    if not product:
        return await m.answer("Product not found.")
    await state.update_data(product_id=oid, field="category")
    await state.set_state(EditProduct.value)
    cats = get_setting("categories", [])
    listing = "\n".join(f"• {x}" for x in cats) if isinstance(cats, list) and cats else "No categories created yet."
    await m.answer(
        f"📂 <b>Set category</b>\n\nProduct: <b>{escape(str(product.get('name','Product')))}</b>\n\n"
        f"Existing categories:\n{listing}\n\nSend an existing category or a new category name.",
        parse_mode="HTML"
    )

@router.message(Command("users"))
async def users_list(m):
    if not is_admin(m.from_user.id):return await deny(m)
    rows=list(users.find().sort("updated_at",-1).limit(50))
    await m.answer("👥 <b>Recent users</b>\n\n"+("\n".join(
      f"• <code>{u['telegram_id']}</code> @{u.get('username') or '-'} {'🚫' if u.get('blocked') else '🟢'}" for u in rows) or "No users."),parse_mode="HTML")

@router.message(Command("user"))
async def user_detail(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /user TELEGRAM_ID")
    try:uid=int(parts[1])
    except:return await m.answer("Invalid ID.")
    u=users.find_one({"telegram_id":uid}); os=list(orders.find({"telegram_id":uid}).sort("created_at",-1).limit(10))
    if not u:return await m.answer("User not found.")
    await m.answer(f"👤 <b>User</b>\nID: <code>{uid}</code>\nUsername: @{u.get('username') or '-'}\n"
                    f"Blocked: {u.get('blocked',False)}\nOrders: {orders.count_documents({'telegram_id':uid})}\n\n"
                    + ("\n".join(f"• {o['order_id']} • ₹{o['amount']:.2f} • {o['status']}" for o in os) or "No orders."),parse_mode="HTML")

@router.message(Command("blockuser"))
async def block(m):
    if not is_admin(m.from_user.id):return await deny(m)
    try:uid=int(m.text.split(maxsplit=1)[1])
    except:return await m.answer("Usage: /blockuser TELEGRAM_ID")
    users.update_one({"telegram_id":uid},{"$set":{"blocked":True,"updated_at":now()}})
    await m.answer("🚫 User blocked.")

@router.message(Command("unblockuser"))
async def unblock(m):
    if not is_admin(m.from_user.id):return await deny(m)
    try:uid=int(m.text.split(maxsplit=1)[1])
    except:return await m.answer("Usage: /unblockuser TELEGRAM_ID")
    users.update_one({"telegram_id":uid},{"$set":{"blocked":False,"updated_at":now()}})
    await m.answer("✅ User unblocked.")

# Orders, receipts, statistics
@router.message(Command("orders"))
async def order_list(m):
    if not is_admin(m.from_user.id):return await deny(m)
    rows=list(orders.find().sort("created_at",-1).limit(40))
    await m.answer("\n".join(f"<code>{o['order_id']}</code> • {o['product_name']} • ₹{o['amount']:.2f} • {o['status']}" for o in rows) or "No orders.",parse_mode="HTML")

@router.message(Command("order"))
async def order_detail(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /order ORDER_ID")
    o=orders.find_one({"order_id":parts[1]})
    if not o:return await m.answer("Order not found.")
    p=payments.find_one({"order_id":o["order_id"]})
    await m.answer(receipt(o,p),parse_mode="HTML")

@router.message(Command("payments"))
async def payment_list(m):
    if not is_admin(m.from_user.id):return await deny(m)
    rows=list(payments.find({"status":"pending_review"}).sort("created_at",-1).limit(30))
    reseller_rows=list(reseller_payments.find({"status":"pending_review"}).sort("created_at",-1).limit(30))
    if not rows and not reseller_rows:return await m.answer("No pending payments.")
    for p in rows:
        cap=f"🧾 Order: {p['order_id']}\nAmount: ₹{p['amount']:.2f}\nUTR: {p.get('utr','')}"
        if p.get("photo_id"):await m.answer_photo(p["photo_id"],caption=cap,reply_markup=review(p["order_id"]))
        else:await m.answer(cap,reply_markup=review(p["order_id"]))
    for r in reseller_rows:
        kind=r.get("kind","topup")
        identifier=r.get("upgrade_id") or r.get("topup_id")
        cap=f"💎 {kind.upper()}\nUser: {r['telegram_id']}\nAmount: ₹{float(r['amount']):.2f}\nUTR: {r.get('utr','')}\nID: {identifier}"
        markup=review(identifier,"reseller" if kind=="upgrade" else "wallet")
        if r.get("photo_id"):await m.answer_photo(r["photo_id"],caption=cap,reply_markup=markup)
        else:await m.answer(cap,reply_markup=markup)

@router.callback_query(F.data.startswith("approve:"))
async def approve(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    oid=c.data.split(":",1)[1];o=orders.find_one({"order_id":oid});pay=payments.find_one({"order_id":oid,"status":"pending_review"})
    if not o or not pay:return await c.answer("Payment not found.",show_alert=True)
    payments.update_one({"_id":pay["_id"]},{"$set":{"status":"approved","reviewed_by":c.from_user.id,"updated_at":now()}})
    pay_method = str(pay.get("payment_method") or "binance")
    pay_ref = pay.get("utr") or pay.get("binance_id") or oid
    try:
        delivered = await fulfill_order(c.bot, oid, pay_method, pay_ref, notify_failure=False)
    except TypeError:
        delivered = await fulfill_order(c.bot, oid, pay_method, pay_ref)
    after_o = orders.find_one({"order_id": oid}) or {}
    if not delivered or after_o.get("status") != "completed":
        _, new_bal = await refund_undelivered_order_to_wallet(c.bot, oid, pay_method)
        amt = float(o.get("final_amount", o.get("amount", 0)) or 0)
        msg_cap = f"⚠️ OUT OF STOCK — REFUNDED TO WALLET\nOrder: {oid}\nCredited: +₹{amt:.2f} (User Balance: ₹{new_bal:.2f})"
        try:
            await c.message.edit_caption(caption=msg_cap)
        except Exception:
            try:
                await c.message.edit_text(msg_cap)
            except Exception:
                pass
        return await c.answer(f"⚠️ Product out of stock! ₹{amt:.2f} credited to user's wallet.", show_alert=True)
    try:await c.message.edit_caption(caption=f"✅ APPROVED & DELIVERED\nOrder: {oid}")
    except:pass
    await c.answer("Approved, payment recorded and product delivered.")

@router.callback_query(F.data.startswith("reject:"))
async def reject(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    oid=c.data.split(":",1)[1];o=orders.find_one({"order_id":oid});pay=payments.find_one({"order_id":oid,"status":"pending_review"})
    if not o or not pay:return await c.answer("Payment not found.",show_alert=True)
    release_credit(o["telegram_id"], float(o.get("referral_discount", 0)))
    orders.update_one({"order_id":oid},{"$set":{"status":"payment_rejected","updated_at":now()}})
    payments.update_one({"_id":pay["_id"]},{"$set":{"status":"rejected","reviewed_by":c.from_user.id,"updated_at":now()}})
    await c.bot.send_message(o["telegram_id"],f"❌ Payment rejected for <code>{oid}</code>.\nSupport: {SUPPORT_USERNAME}",parse_mode="HTML")
    await c.answer("Rejected.")

@router.message(Command("setforcechannel"))
async def setforcechannel(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=2)
    chat_id=None; link=None
    if m.reply_to_message and getattr(m.reply_to_message,"forward_origin",None):
        origin=m.reply_to_message.forward_origin
        chat=getattr(origin,"chat",None)
        if chat:
            chat_id=chat.id
            link=parts[1] if len(parts)>=2 and parts[1].startswith("http") else get_setting("force_channel_link","")
    elif len(parts)>=2:
        chat_id=parts[1]
        link=parts[2] if len(parts)>=3 else ""
    if chat_id is None:
        return await m.answer("Usage: /setforcechannel CHAT_ID INVITE_LINK\n\nFor a private channel, you can also reply to a forwarded post from that channel with /setforcechannel INVITE_LINK")
    try: chat_id=int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id
    except: pass
    if not link:
        return await m.answer("Please provide the channel invite/public link too. Example: /setforcechannel -1001234567890 https://t.me/+abc")
    set_setting("force_channel_id",chat_id)
    set_setting("force_channel_link",link)
    set_setting("force_channel_enabled",True)
    users.update_many({"telegram_id":{"$nin":ADMIN_IDS}},{"$set":{"force_channel_verified":False,"updated_at":now()}})
    await m.answer(f"✅ Force channel enabled.\n\nChat ID: <code>{chat_id}</code>\nLink: {link}\n\nExisting users will verify the new channel on their next /start.",parse_mode="HTML")

@router.message(Command("disableforcechannel"))
async def disableforcechannel(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    set_setting("force_channel_enabled",False)
    await m.answer("✅ Force channel disabled.")

@router.message(Command("setlogchannel"))
async def setlogchannel(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts=m.text.split(maxsplit=2)
    chat_id=None; link=None
    if m.reply_to_message and getattr(m.reply_to_message,"forward_origin",None):
        origin=m.reply_to_message.forward_origin
        chat=getattr(origin,"chat",None)
        if chat:
            chat_id=chat.id
            link=parts[1] if len(parts)>=2 and parts[1].startswith("http") else get_setting("log_channel_link",DEFAULT_LOG_CHANNEL_LINK)
    elif len(parts)>=2:
        chat_id=parts[1]
        link=parts[2] if len(parts)>=3 else get_setting("log_channel_link",DEFAULT_LOG_CHANNEL_LINK)
    if chat_id is None:
        return await m.answer("Usage: /setlogchannel CHAT_ID [LINK]\n\nFor a private channel, forward one post from the channel to this bot and reply to it with /setlogchannel")
    try: chat_id=int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id
    except: pass
    set_setting("log_channel_id",chat_id)
    set_setting("log_channel_link",link or DEFAULT_LOG_CHANNEL_LINK)
    await m.answer(f"✅ Log channel configured.\n\nChat ID: <code>{chat_id}</code>\nLink: {link or DEFAULT_LOG_CHANNEL_LINK}",parse_mode="HTML")
    await log_event(m.bot,"Log channel test",f"Configured by admin <code>{m.from_user.id}</code>")

@router.message(Command("channelsettings"))
async def channelsettings(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    await m.answer(
        "📢 <b>CHANNEL SETTINGS</b>\n\n"
        f"Force channel: {'🟢 ON' if get_setting('force_channel_enabled',False) else '🔴 OFF'}\n"
        f"Force ID: <code>{get_setting('force_channel_id','Not set')}</code>\n"
        f"Force link: {get_setting('force_channel_link','Not set')}\n\n"
        f"Log ID: <code>{get_setting('log_channel_id','Not set')}</code>\n"
        f"Log link: {get_setting('log_channel_link',DEFAULT_LOG_CHANNEL_LINK)}\n\n"
        "Commands: /setforcechannel /disableforcechannel /setlogchannel",parse_mode="HTML")

@router.message(Command("settings"))
async def settings_cmd(m):
    if not is_admin(m.from_user.id):return await deny(m)
    await m.answer(f"⚙️ <b>Store Settings</b>\n\nStore: {get_setting('store_name',STORE_NAME)}\n"
                    f"Description: {get_setting('store_description',STORE_DESCRIPTION)}\n"
                    f"UPI: {get_setting('upi_id',UPI_ID)}\nCurrency: {CURRENCY}\nSupport: {SUPPORT_USERNAME}\n\n"
                    "Change with: /setstore store_name VALUE\n/setstore store_description VALUE\n/setstore upi_id VALUE",parse_mode="HTML")

@router.message(Command("setstore"))
async def setstore(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=2)
    if len(parts)<3:return await m.answer("Usage: /setstore FIELD VALUE")
    field=parts[1]
    if field not in {"store_name","store_description","upi_id"}:return await m.answer("Allowed: store_name, store_description, upi_id")
    set_setting(field,parts[2]);await m.answer("✅ Store setting updated.")

@router.message(Command("broadcast"))
async def broadcast_start(m,state):
    if not is_admin(m.from_user.id):return await deny(m)
    await state.set_state(Broadcast.message);await m.answer("Send the message to broadcast:")

@router.message(Broadcast.message)
async def broadcast_send(m,state):
    if not is_admin(m.from_user.id):return
    n=0
    for u in users.find({},{"telegram_id":1}):
        if u.get("blocked"):continue
        try:await m.bot.copy_message(u["telegram_id"],m.chat.id,m.message_id);n+=1
        except:pass
    await state.clear();await m.answer(f"📢 Broadcast sent to {n} users.")


# ---------- Reseller / plan / dashboard controls ----------

@router.callback_query(F.data.startswith("adm_action:"))
async def admin_action_buttons(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    action = c.data.split(":", 1)[1]
    await state.clear()
    if action == "product_add":
        await state.set_state(AddProduct.name)
        await c.message.answer("📦 Product name:")
    elif action == "product_list":
        await _show_admin_products(c, 0)
        await c.answer()
        return
    elif action == "category_list":
        cats = sorted({str(x).strip() for x in products.distinct("category") if str(x).strip()})
        await c.message.edit_text("🗂️ <b>CATEGORIES</b>\n\n" + ("\n".join(f"• {escape(x)}" for x in cats) or "No categories."), parse_mode="HTML", reply_markup=admin_section_menu("products"))
    elif action == "plan_list":
        await _show_admin_plans(c, 0)
        await c.answer()
        return
    elif action == "plan_add":
        rows = list(products.find({"active": {"$ne": False}, "deleted": {"$ne": True}}).sort("name", 1).limit(80))
        if not rows:
            await c.message.answer("Create a product first.", reply_markup=admin_section_menu("plans"))
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=str(x.get("name") or "Product")[:60], callback_data=f"adm_plan_product:{x['_id']}")]
                for x in rows
            ] + [[InlineKeyboardButton(text="⬅️ Back", callback_data="adm_plans")]])
            await c.message.answer("Select the product for the new plan:", reply_markup=kb)
    elif action == "order_list":
        rows = list(orders.find().sort("created_at", -1).limit(25))
        lines = [f"<code>{escape(str(o.get('order_id','-')))}</code> • {escape(str(o.get('product_name','-')))} • ₹{float(o.get('amount',0) or 0):.2f} • {escape(str(o.get('status','-')))}" for o in rows]
        await c.message.edit_text("🧾 <b>RECENT ORDERS</b>\n\n" + ("\n".join(lines) or "No orders."), parse_mode="HTML", reply_markup=admin_section_menu("orders"))
    elif action in ("order_find", "user_find", "user_block"):
        await state.set_state(AdminManage.value)
        await state.update_data(action=action)
        prompt = "Send the order ID:" if action == "order_find" else ("Send the Telegram user ID to view:" if action == "user_find" else "Send the Telegram user ID to block or unblock:")
        await c.message.answer(prompt)
    elif action == "user_list":
        rows = list(users.find().sort("updated_at", -1).limit(40))
        lines = [f"• <code>{u.get('telegram_id')}</code> @{escape(str(u.get('username') or '-'))} {'🚫' if u.get('blocked') else '🟢'}" for u in rows]
        await c.message.edit_text("👥 <b>RECENT USERS</b>\n\n" + ("\n".join(lines) or "No users."), parse_mode="HTML", reply_markup=admin_section_menu("users"))
    elif action == "coupon_add":
        await state.set_state(AddCoupon.code)
        await c.message.answer("🎟️ Enter coupon code (e.g. WELCOME20):")
    elif action == "coupon_list":
        rows = list(coupons.find().sort("created_at", -1).limit(50))
        lines = [f"• <code>{escape(str(x.get('code','-')))}</code> — {escape(str(x.get('discount_type','-')))} {x.get('discount',0)} — {'🟢' if x.get('active', True) else '🔴'}" for x in rows]
        await c.message.edit_text("🎟️ <b>COUPONS</b>\n\n" + ("\n".join(lines) or "No coupons."), parse_mode="HTML", reply_markup=admin_section_menu("coupons"))
    await c.answer()

@router.callback_query(F.data.startswith("adm_plan_product:"))
async def admin_plan_product_selected(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    try:
        oid = ObjectId(c.data.split(":", 1)[1])
    except Exception:
        return await c.answer("Invalid product.", show_alert=True)
    if not products.find_one({"_id": oid}):
        return await c.answer("Product not found.", show_alert=True)
    await state.clear()
    await state.update_data(product_id=oid)
    await state.set_state(AddPlan.duration)
    await c.message.answer("Plan duration (e.g. 1 Day, 3 Days, 7 Days):")
    await c.answer()

@router.callback_query(F.data=="adm_stats")
async def adm_stats(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    completed=orders.count_documents({"status":"completed"})
    revenue=sum(float(x.get("final_amount",x.get("amount",0))) for x in orders.find({"status":"completed"}))
    res=users.count_documents({"reseller":True})
    await c.message.edit_text(f"📊 <b>STATISTICS</b>\n\n👥 Users: {users.count_documents({})}\n💎 Active resellers: {res}\n📦 Completed orders: {completed}\n💰 Revenue: ₹{revenue:.2f}\n⏳ Pending payments: {payments.count_documents({'status':'pending_review'})}",reply_markup=admin_home(),parse_mode="HTML");await c.answer()

@router.callback_query(F.data=="adm_channels")
async def adm_channels(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text(
      "📢 <b>CHANNELS & LOGS</b>\n\n"
      f"Force channel: {'🟢 ON' if get_setting('force_channel_enabled',False) else '🔴 OFF'}\n"
      f"Force ID: <code>{get_setting('force_channel_id','Not set')}</code>\n"
      f"Force link: {get_setting('force_channel_link','Not set')}\n\n"
      f"Log channel ID: <code>{get_setting('log_channel_id','Not set')}</code>\n"
      f"Log channel link: {get_setting('log_channel_link',DEFAULT_LOG_CHANNEL_LINK)}\n\n"
      "<b>Setup commands</b>\n"
      "/setforcechannel CHAT_ID INVITE_LINK\n"
      "/disableforcechannel\n"
      "/setlogchannel CHAT_ID [LINK]\n\n"
      "For a private channel, forward one post from that channel to the bot and reply to it with the relevant command. The bot must be a member/admin of the channel.",
      reply_markup=admin_home(),parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="poweradmin")
async def power_admin_button(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Not allowed", show_alert=True)
    await power_admin(c.message, admin_id=c.from_user.id)
    await c.answer()

@router.callback_query(F.data=="adm_toggle_maintenance")
async def adm_toggle_maintenance(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    new_val = not bool(get_setting("maintenance_mode", False))
    set_setting("maintenance_mode", new_val)
    try:
        await c.message.edit_reply_markup(reply_markup=admin_home())
    except Exception:
        pass
    await c.answer(
        "🟢 Maintenance Mode is now ON" if new_val else "🔴 Maintenance Mode is now OFF",
        show_alert=True,
    )

@router.callback_query(F.data=="adm_settings")
async def adm_settings(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text(
      "⚙️ <b>STORE SETTINGS</b>\n\n"
      f"Maintenance mode: {'🟢 ON' if get_setting('maintenance_mode',False) else '🔴 OFF'}\n"
      f"Reseller registration: {'🟢 ON' if get_setting('reseller_enabled',True) else '🔴 OFF'}\n"
      f"Tutorial video: {get_setting('tutorial_url','Not set')}\n"
      f"UPI: {get_setting('upi_id',UPI_ID)}\n"
      f"Force channel: {'🟢 ON' if get_setting('force_channel_enabled',False) else '🔴 OFF'}\n"
      f"Log channel: <code>{get_setting('log_channel_id','Not set')}</code>\n\n"
      "Commands:\n/setreseller on|off\n/settutorial URL\n/setstore upi_id VALUE\n/setforcechannel CHAT_ID INVITE_LINK\n/disableforcechannel\n/setlogchannel CHAT_ID [LINK]",
      reply_markup=admin_home(),parse_mode="HTML");await c.answer()

@router.callback_query(F.data=="adm_api")
async def adm_api(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    ps_cust = float(get_setting("panelstore_customer_percent", 250) or 250)
    ps_res = float(get_setting("panelstore_reseller_percent", 75) or 75)
    ps_bal = get_setting("panelstore_balance", "-")
    banti_on = bool(get_setting("banti_enabled", False))
    banti_key_ok = bool(str(get_setting("banti_api_key", "")).strip())
    banti_master_ok = bool(str(get_setting("banti_master_key", "")).strip())
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔑 Set PanelStore API Key", callback_data="adm_api_btn:ps_key", style="primary"),
         InlineKeyboardButton(text="💰 PanelStore Balance", callback_data="adm_api_btn:ps_bal", style="primary")],
        [InlineKeyboardButton(text="🔄 Sync PanelStore Catalog", callback_data="adm_api_btn:ps_sync", style="success"),
         InlineKeyboardButton(text="💰 Set Pending PanelStore Prices", callback_data="adm_api_btn:ps_pending", style="primary")],
        [InlineKeyboardButton(text="📈 PanelStore Markup %", callback_data="adm_api_btn:ps_markup", style="primary")],
        [InlineKeyboardButton(text="🔑 Set Banti API Key", callback_data="adm_api_btn:bn_key", style="primary"),
         InlineKeyboardButton(text="🔐 Set Banti Master Key", callback_data="adm_api_btn:bn_master", style="primary")],
        [InlineKeyboardButton(text=("🟢 Banti ON/OFF (currently ON)" if banti_on else "🔴 Banti ON/OFF (currently OFF)"), callback_data="adm_api_btn:bn_toggle", style="success" if banti_on else "primary")],
        [InlineKeyboardButton(text="📦 Banti Catalog & Categories", callback_data="adm_bcat", style="success")],
        [InlineKeyboardButton(text="💱 Banti USD Rate / PID Mapping", callback_data="adm_api_btn:bn_help", style="primary")],
        [InlineKeyboardButton(text="⚡ FamGateway Settings", callback_data="adm_pay:fam_settings", style="success")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data="admin_home", style="danger")],
    ])
    await c.message.edit_text(
      "🔌 <b>API SETUP & PROVIDER CENTER</b>\n\n"
      "<b>1. PanelStore Provider</b>\n"
      f"• API Key: {'✅ Configured' if panelstore_configured() else '❌ Missing'}\n"
      f"• Balance: <b>{escape(str(ps_bal))}</b>\n"
      f"• Markup: Customer <b>{ps_cust:.0f}%</b> | Reseller <b>{ps_res:.0f}%</b>\n\n"
      "<b>2. Banti Bhaiya Provider</b>\n"
      f"• Status: {'🟢 ON' if banti_on else '🔴 OFF'}\n"
      f"• API Key: {'✅ Configured' if banti_key_ok else '❌ Missing'}\n"
      f"• Master Key: {'✅ Configured' if banti_master_ok else '❌ Missing'}\n"
      f"• USD conversion: ₹{banti_usd_rate():g} / USD\n\n"
      "Manage both providers below. Banti catalog import is manual until its catalog-list API is documented.",
      reply_markup=kb, parse_mode="HTML")
    await c.answer()

@router.message(Command("setreseller"))
async def setreseller(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2 or parts[1].lower() not in ("on","off"):return await m.answer("Usage: /setreseller on|off")
    set_setting("reseller_enabled",parts[1].lower()=="on")
    await m.answer("💎 Reseller registration "+("enabled." if parts[1].lower()=="on" else "disabled. Existing resellers are unchanged."))

@router.message(Command("setludoreward"))
async def set_ludo_reward(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)
    parts = m.text.split()
    if len(parts) != 3:
        return await m.answer("Usage: /setludoreward NUMBER AMOUNT\nExample: /setludoreward 6 50")
    try:
        number = int(parts[1]); reward = float(parts[2])
        if number not in range(1, 7) or reward < 0:
            raise ValueError
    except Exception:
        return await m.answer("NUMBER must be 1-6 and AMOUNT must be ₹0 or greater.")
    rewards = get_setting("ludo_prizes_inr", {str(i): 0 for i in range(1, 7)})
    if not isinstance(rewards, dict):
        rewards = {str(i): 0 for i in range(1, 7)}
    rewards[str(number)] = reward
    set_setting("ludo_prizes_inr", rewards)
    await m.answer(f"✅ Ludo prize for <b>{number}</b> set to <b>₹{reward:.2f}</b>.", parse_mode="HTML")

@router.message(Command("settutorial"))
async def settutorial(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /settutorial VIDEO_URL")
    set_setting("tutorial_url",parts[1].strip());await m.answer("🎬 Tutorial video updated.")

@router.message(Command("addplan"))
async def addplan_start(m,state:FSMContext):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /addplan SERVICE_OBJECT_ID")
    try:pid=ObjectId(parts[1])
    except:return await m.answer("Invalid service/product ID.")
    if not products.find_one({"_id":pid}):return await m.answer("Service not found.")
    await state.update_data(product_id=pid);await state.set_state(AddPlan.duration);await m.answer("Plan duration (e.g. 1 Day, 3 Days, 7 Days):")

@router.message(AddPlan.duration)
async def plan_duration(m,state):
    await state.update_data(duration=m.text.strip());await state.set_state(AddPlan.normal_price);await m.answer("Normal-user price in INR:")

@router.message(AddPlan.normal_price)
async def plan_normal(m,state):
    try:v=float(m.text.strip());assert v>=0
    except:return await m.answer("Enter a valid price.")
    await state.update_data(normal_price=v);await state.set_state(AddPlan.reseller_price);await m.answer("Reseller price in INR:")

@router.message(AddPlan.reseller_price)
async def plan_reseller(m,state):
    try:v=float(m.text.strip());assert v>=0
    except:return await m.answer("Enter a valid price.")
    await state.update_data(reseller_price=v);await state.set_state(None)
    d=await state.get_data()
    # Ask delivery content after price via a compact follow-up command.
    pid=d["product_id"]
    plans.insert_one({"product_id":pid,"duration":d["duration"],"normal_price":d["normal_price"],"reseller_price":v,
                      "active":True,"delivery_type":"text","delivery_value":"","created_at":now(),"updated_at":now()})
    await m.answer("✅ Plan created. Use /editplan PLAN_ID delivery_type to set delivery, or edit prices later.")

@router.message(Command("plans"))
async def list_plans(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)

    parts = (m.text or "").split(maxsplit=1)
    q = {}
    selected_product = None
    if len(parts) == 2:
        service_key = parts[1].strip()
        # Accept both the MongoDB service ObjectId shown by /products and the
        # external API service ID imported by /syncapi.
        try:
            oid = ObjectId(service_key)
            selected_product = products.find_one({"_id": oid})
        except Exception:
            selected_product = None
        if not selected_product:
            selected_product = products.find_one({"api_service_id": service_key})
        if not selected_product:
            selected_product = products.find_one({"api_product_slug": service_key})
        if not selected_product:
            return await m.answer(
                "Service not found. Run /products and copy either the Service Object ID "
                "or API Service ID shown there."
            )
        q["product_id"] = selected_product["_id"]

    rows = list(plans.find(q).sort([("product_id", 1), ("sort", 1), ("created_at", -1)]).limit(300))
    if not rows:
        return await m.answer("No plans found for this service.")

    lines = ["📋 <b>PLANS</b>", ""]
    if selected_product:
        lines.append(f"Service: <b>{escape(str(selected_product.get('name', 'Unnamed service')))}</b>")
        lines.append(f"Service Object ID: <code>{selected_product['_id']}</code>")
        if selected_product.get("api_service_id") not in (None, ""):
            lines.append(f"API Service ID: <code>{selected_product.get('api_service_id')}</code>")
        lines.append("")

    product_cache = {}
    for pl in rows:
        product_id = pl.get("product_id")
        if product_id not in product_cache:
            product_cache[product_id] = products.find_one({"_id": product_id}) or {}
        prod = product_cache[product_id]
        normal = float(pl.get("normal_price", pl.get("price", 0)) or 0)
        reseller = float(pl.get("reseller_price", normal) or normal)
        status = "🟢" if pl.get("active", True) else "🔴"
        lines.append(f"{status} <b>{escape(str(prod.get('name', 'Service')))}</b> • {escape(str(pl.get('duration', 'Plan')))}")
        lines.append(f"Plan ID: <code>{pl.get('_id')}</code>")
        lines.append(f"Normal: ₹{normal:.2f} • Reseller: ₹{reseller:.2f}")
        if pl.get("api_duration_id") is not None:
            lines.append(f"API Duration ID: <code>{pl.get('api_duration_id')}</code>")
        lines.append("")

    lines.append("Manual plan: <code>/editplan PLAN_ID normal_price 149</code>")
    lines.append("API plan: <code>/setapiprice PLAN_ID 149</code> (survives /syncapi)")
    await _answer_chunks(m, "\n".join(lines))

@router.message(Command("deleteplan"))
async def deleteplan(m):
    if not is_admin(m.from_user.id):return await deny(m)
    parts=m.text.split(maxsplit=1)
    if len(parts)!=2:return await m.answer("Usage: /deleteplan PLAN_ID")
    try:pid=ObjectId(parts[1])
    except:return await m.answer("Invalid plan ID.")
    r=plans.update_one({"_id":pid},{"$set":{"active":False,"updated_at":now()}})
    await m.answer("🗑️ Plan disabled." if r.modified_count else "Plan not found.")

@router.message(Command("editplan"))
async def editplan(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)
    parts = (m.text or "").split(maxsplit=3)
    if len(parts) != 4:
        return await m.answer(
            "Usage: /editplan PLAN_ID FIELD VALUE\n"
            "Fields: duration, normal_price, reseller_price, delivery_value\n\n"
            "Example: /editplan PLAN_ID duration 7 Days"
        )
    try:
        pid = ObjectId(parts[1])
    except Exception:
        return await m.answer("Invalid plan ID. Run /plans to copy the Plan ID.")
    field = parts[2].strip().lower()
    if field not in {"duration", "normal_price", "reseller_price", "delivery_value"}:
        return await m.answer("Invalid field.")
    value = parts[3].strip()
    if field in {"normal_price", "reseller_price"}:
        try:
            value = float(value)
            if value < 0:
                raise ValueError
        except Exception:
            return await m.answer("Invalid price.")
    pl = plans.find_one({"_id": pid})
    if not pl:
        return await m.answer("Plan not found.")
    upd_fields = {field: value, "updated_at": now()}
    if field == "normal_price":
        upd_fields["price"] = value
        upd_fields["manual_price_fixed"] = True
        if pl.get("global_price_enabled"):
            upd_fields["global_price"] = value
        if pl.get("custom_price_enabled"):
            upd_fields["custom_price"] = value
    elif field == "reseller_price":
        upd_fields["manual_price_fixed"] = True
        upd_fields["reseller_price_fixed"] = True
    r = plans.update_one({"_id": pid}, {"$set": upd_fields})
    note = "\n\n🔒 This price is now locked and will NOT be overwritten by /syncpanelstore or /syncapi." if field in {"normal_price", "reseller_price"} else ""
    await m.answer(("✅ Plan updated." if r.modified_count else "✅ Plan price locked.") + note)

@router.callback_query(F.data=="adm_plans")
async def adm_plans(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text("📋 <b>PLAN MANAGEMENT</b>\n\nChoose an action:", reply_markup=admin_section_menu("plans"), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="adm_products")
async def adm_products(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text("📦 <b>PRODUCT / SERVICE MANAGEMENT</b>\n\nChoose an action:", reply_markup=admin_section_menu("products"), parse_mode="HTML")
    await c.answer()

# Bounded, paginated admin catalogues. Keep Telegram messages short even for
# large inventories; never build a single message containing every product/plan.
ADMIN_CATALOG_PAGE_SIZE = 8

def _admin_plan_list_keyboard(rows, page_no=0, total=0):
    buttons = []
    for pl in rows:
        plan_id = str(pl.get("_id", ""))
        prod = products.find_one({"_id": pl.get("product_id")}, {"name": 1}) or {}
        product_name = str(prod.get("name") or "Product")
        duration = str(pl.get("duration") or "Plan")
        price = pl.get("normal_price", pl.get("price", 0)) or 0
        try:
            price_text = f"₹{float(price):.2f}"
        except (TypeError, ValueError):
            price_text = "Price N/A"
        label = f"{product_name} • {duration} • {price_text}"
        buttons.append([InlineKeyboardButton(text=label[:60], callback_data=f"adm_plan_item:{plan_id}")])
    nav = []
    if page_no > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Previous", callback_data=f"adm_plan_list_page:{page_no-1}"))
    if (page_no + 1) * ADMIN_CATALOG_PAGE_SIZE < total:
        nav.append(InlineKeyboardButton(text="Next ➡️", callback_data=f"adm_plan_list_page:{page_no+1}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="⬅️ Back to Plans", callback_data="adm_plans")])
    buttons.append([InlineKeyboardButton(text="🏠 Admin Home", callback_data="admin_home")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

async def _show_admin_plans(c, page_no=0):
    page_size = ADMIN_CATALOG_PAGE_SIZE
    total = plans.count_documents({})
    max_page = max(0, (total - 1) // page_size)
    page_no = min(max(0, int(page_no)), max_page)
    rows = list(plans.find({}).sort("_id", -1).skip(page_no * page_size).limit(page_size))
    if not rows:
        return await c.message.edit_text(
            "📋 <b>PLANS</b>\n\nNo plans found.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Back to Plans", callback_data="adm_plans")],
                [InlineKeyboardButton(text="🏠 Admin Home", callback_data="admin_home")]
            ])
        )
    start = page_no * page_size + 1
    end = start + len(rows) - 1
    body = (f"📋 <b>PLANS</b>\n"
            f"Showing {start}–{end} of {total}\n\n"
            "Select a plan to view its details:")
    await c.message.edit_text(body, parse_mode="HTML",
        reply_markup=_admin_plan_list_keyboard(rows, page_no, total))

@router.callback_query(F.data.startswith("adm_plan_list_page:"))
async def adm_plan_list_page(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    try:
        page_no = max(0, int(c.data.split(":", 1)[1]))
    except (TypeError, ValueError):
        return await c.answer("Invalid page.", show_alert=True)
    await _show_admin_plans(c, page_no)
    await c.answer()

@router.callback_query(F.data.startswith("adm_plan_item:"))
async def adm_plan_item(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    raw_id = c.data.split(":", 1)[1]
    try:
        plan_id = ObjectId(raw_id)
    except Exception:
        return await c.answer("Invalid plan ID.", show_alert=True)
    pl = plans.find_one({"_id": plan_id})
    if not pl:
        return await c.answer("Plan not found.", show_alert=True)
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    product_name = escape(str(prod.get("name") or "Product"))
    duration = escape(str(pl.get("duration") or "Plan"))
    price = pl.get("normal_price", pl.get("price", 0)) or 0
    reseller_price = pl.get("reseller_price", 0) or 0
    try:
        price_text = f"₹{float(price):.2f}"
    except (TypeError, ValueError):
        price_text = "N/A"
    try:
        reseller_text = f"₹{float(reseller_price):.2f}"
    except (TypeError, ValueError):
        reseller_text = "N/A"
    body = (f"📋 <b>PLAN DETAILS</b>\n\n"
            f"Product: <b>{product_name}</b>\n"
            f"Duration: <b>{duration}</b>\n"
            f"Customer price: <b>{price_text}</b>\n"
            f"Reseller price: <b>{reseller_text}</b>\n"
            f"Plan ID: <code>{raw_id}</code>")
    await c.message.edit_text(body, parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Back to Plans", callback_data="adm_action:plan_list")],
            [InlineKeyboardButton(text="🏠 Admin Home", callback_data="admin_home")]
        ]))
    await c.answer()

# Inline product catalogue: the dashboard's View Products button must have a
# callback handler (previously only the slash-command /products handler existed).
def _admin_product_list_keyboard(rows, page_no=0, page_size=8, total=0):
    buttons=[]
    for p in rows:
        pid=str(p.get("_id",""))
        name=str(p.get("name") or "Unnamed product")
        label=("🟢 " if p.get("active",True) else "🔴 ")+name
        buttons.append([InlineKeyboardButton(text=label[:60], callback_data=f"adm_product:{pid}")])
    nav=[]
    if page_no>0:
        nav.append(InlineKeyboardButton(text="⬅️ Previous", callback_data=f"adm_product_page:{page_no-1}"))
    if (page_no + 1) * page_size < total:
        nav.append(InlineKeyboardButton(text="Next ➡️", callback_data=f"adm_product_page:{page_no+1}"))
    if nav: buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="⬅️ Back to Products", callback_data="adm_products")])
    buttons.append([InlineKeyboardButton(text="🏠 Admin Home", callback_data="admin_home")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

async def _show_admin_products(c, page_no=0):
    page_size=ADMIN_CATALOG_PAGE_SIZE
    query={"deleted":{"$ne":True}}
    total=products.count_documents(query)
    max_page=max(0,(total-1)//page_size)
    page_no=min(max(0,int(page_no)),max_page)
    rows=list(products.find(query).sort("created_at",-1).skip(page_no*page_size).limit(page_size))
    if not rows:
        return await c.message.edit_text(
            "📦 <b>PRODUCTS / SERVICES</b>\n\nNo products found on this page.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Back to Products",callback_data="adm_products")],
                [InlineKeyboardButton(text="🏠 Admin Home",callback_data="admin_home")]
            ])
        )
    text=(f"📦 <b>PRODUCTS / SERVICES</b>\n"
          f"Showing {page_no*page_size+1}–{page_no*page_size+len(rows)} of {total}\n\n"
          "Select a product to view its details:")
    await c.message.edit_text(text,parse_mode="HTML",
        reply_markup=_admin_product_list_keyboard(rows,page_no,page_size,total))

@router.callback_query(F.data=="adm_action:product_list")
async def adm_action_product_list(c:CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    await _show_admin_products(c,0)
    await c.answer()

@router.callback_query(F.data.startswith("adm_product_page:"))
async def adm_product_page(c:CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    try: page_no=max(0,int(c.data.split(":",1)[1]))
    except Exception: return await c.answer("Invalid page.",show_alert=True)
    await _show_admin_products(c,page_no)
    await c.answer()

@router.callback_query(F.data.startswith("adm_product:"))
async def adm_product_detail(c:CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    raw_id=c.data.split(":",1)[1]
    try: oid=ObjectId(raw_id)
    except Exception: return await c.answer("Invalid product ID.",show_alert=True)
    p=products.find_one({"_id":oid})
    if not p: return await c.answer("Product not found.",show_alert=True)
    name=escape(str(p.get("name") or "Unnamed product"))
    category=escape(str(p.get("category") or "Not assigned"))
    active="Active" if p.get("active",True) else "Inactive"
    plan_count=plans.count_documents({"product_id":oid})
    api_id=p.get("api_service_id") or p.get("service_id") or "—"
    body=(f"📦 <b>{name}</b>\n\n"
          f"Status: <b>{active}</b>\n"
          f"Price: <b>₹{float(p.get('price',0) or 0):.2f}</b>\n"
          f"Category: <b>{category}</b>\n"
          f"Plans: <b>{plan_count}</b>\n"
          f"API Service ID: <code>{escape(str(api_id))}</code>\n"
          f"Product ID: <code>{raw_id}</code>")
    markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Edit Product",callback_data=f"adm_product_edit:{raw_id}")],
        [InlineKeyboardButton(text="🗃️ Archive Product",callback_data=f"adm_product_archive:{raw_id}")],
        [InlineKeyboardButton(text="⬅️ Back to Products",callback_data="adm_action:product_list")],
        [InlineKeyboardButton(text="🏠 Admin Home",callback_data="admin_home")],
    ])
    await c.message.edit_text(body,parse_mode="HTML",reply_markup=markup)
    await c.answer()

@router.callback_query(F.data.startswith("adm_product_edit:"))
async def adm_product_edit_start(c:CallbackQuery,state:FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    try: oid=ObjectId(c.data.split(":",1)[1])
    except Exception: return await c.answer("Invalid product ID.",show_alert=True)
    p=products.find_one({"_id":oid})
    if not p: return await c.answer("Product not found.",show_alert=True)
    await state.clear()
    await state.update_data(product_id=oid)
    await state.set_state(EditProduct.field)
    await c.message.answer(
        f"✏️ <b>Edit {escape(str(p.get('name','Product')))}</b>\n\n"
        "Send one field: <code>name</code>, <code>price</code>, <code>category</code>, or <code>delivery_value</code>.",
        parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data.startswith("adm_product_archive:"))
async def adm_product_archive_confirm(c:CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    raw_id=c.data.split(":",1)[1]
    try: oid=ObjectId(raw_id)
    except Exception: return await c.answer("Invalid product ID.",show_alert=True)
    p=products.find_one({"_id":oid})
    if not p: return await c.answer("Product not found.",show_alert=True)
    markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚠️ Confirm Archive",callback_data=f"adm_product_archive_yes:{raw_id}")],
        [InlineKeyboardButton(text="Cancel",callback_data=f"adm_product:{raw_id}")],
    ])
    await c.message.edit_text(
        f"Archive <b>{escape(str(p.get('name','this product')))}</b>?\n\nThe product will be hidden; existing plans and order history are preserved.",
        parse_mode="HTML",reply_markup=markup)
    await c.answer()

@router.callback_query(F.data.startswith("adm_product_archive_yes:"))
async def adm_product_archive_yes(c:CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    try: oid=ObjectId(c.data.split(":",1)[1])
    except Exception: return await c.answer("Invalid product ID.",show_alert=True)
    result=products.update_one({"_id":oid,"deleted":{"$ne":True}},
        {"$set":{"active":False,"deleted":True,"deleted_at":now(),
                 "deleted_by":int(c.from_user.id),"deleted_reason":"admin_inline_archive","updated_at":now()}})
    if result.modified_count:
        await c.answer("Product archived.")
        await _show_admin_products(c,0)
    else:
        await c.answer("Product not found or already archived.",show_alert=True)

@router.callback_query(F.data=="adm_orders")
async def adm_orders(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text("🧾 <b>ORDER MANAGEMENT</b>\n\nChoose an action:", reply_markup=admin_section_menu("orders"), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="adm_users")
async def adm_users(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text("👥 <b>USER MANAGEMENT</b>\n\nChoose an action:", reply_markup=admin_section_menu("users"), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="adm_coupons")
async def adm_coupons(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text("🎟️ <b>COUPON MANAGEMENT</b>\n\nChoose an action:", reply_markup=admin_section_menu("coupons"), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="adm_payments")
async def adm_payments(c, state: FSMContext):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    await state.clear()
    from app.famgateway import configured as fam_configured
    pending_manual = payments.count_documents({"status": "pending_review"}) + reseller_payments.count_documents({"status": "pending_review"})
    pending_fam = (
        payments.count_documents({"famgateway_order_id": {"$exists": True, "$ne": ""}, "status": {"$in": ["created", "pending", "awaiting_payment"]}})
        + reseller_payments.count_documents({"famgateway_order_id": {"$exists": True, "$ne": ""}, "status": {"$in": ["created", "pending", "awaiting_payment"]}})
    )
    text = (
        "💳 <b>PAYMENT MANAGEMENT</b>\n\n"
        f"⚡ FamGateway Auto-Verify: <b>{'🟢 ACTIVE' if fam_configured() else '🔴 NOT CONFIGURED'}</b>\n"
        f"⏳ Pending Manual Reviews: <b>{pending_manual}</b>\n"
        f"🔄 Active FamGateway Sessions: <b>{pending_fam}</b>\n\n"
        "Select an option below:"
    )
    await c.message.edit_text(text, reply_markup=admin_payment_menu(), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="adm_resellers")
async def adm_resellers(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    rows=list(users.find({"reseller":True}).sort("last_service_purchase",-1).limit(50))
    if not rows:return await c.message.answer("No active resellers.")
    text="\n".join(f"• <code>{u['telegram_id']}</code> • ₹{float(u.get('balance',0)):.2f}" for u in rows)
    await c.message.answer("💎 <b>ACTIVE RESELLERS</b>\n\n"+text,parse_mode="HTML");await c.answer()

# Wallet top-up and reseller approval
@router.message(Command("resellerpayments"))
async def resellerpayments_cmd(m):
    if not is_admin(m.from_user.id):return await deny(m)
    rows=list(reseller_payments.find({"status":"pending_review"}).sort("created_at",-1).limit(30))
    if not rows:return await m.answer("No pending reseller payments.")
    for r in rows:
        kind=r.get("kind","topup")
        cap=f"💎 {kind.upper()}\nUser: {r['telegram_id']}\nAmount: ₹{r['amount']:.2f}\nUTR: {r.get('utr','')}\nID: {r.get('upgrade_id') or r.get('topup_id')}"
        if r.get("photo_id"):
            await m.answer_photo(r["photo_id"],caption=cap,reply_markup=review(r.get("upgrade_id") or r.get("topup_id"),"reseller" if kind=="upgrade" else "wallet"))
        else: await m.answer(cap,reply_markup=review(r.get("upgrade_id") or r.get("topup_id"),"reseller" if kind=="upgrade" else "wallet"))

@router.callback_query(F.data.startswith("approve_reseller:"))
async def approve_reseller(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    oid=c.data.split(":",1)[1];r=reseller_payments.find_one({"upgrade_id":oid,"status":"pending_review"})
    if not r:return await c.answer("Payment not found.",show_alert=True)
    users.update_one({"telegram_id":r["telegram_id"]},{"$set":{"reseller":True,"account_type":"Reseller","last_service_purchase":now(),"reseller_since":now(),"updated_at":now()}},upsert=True)
    web_users.update_many({"telegram_id":r["telegram_id"]},{"$set":{"reseller":True,"account_type":"Reseller","updated_at":now()}})
    reseller_payments.update_one({"_id":r["_id"]},{"$set":{"status":"approved","reviewed_by":c.from_user.id,"updated_at":now()}})
    await c.bot.send_message(r["telegram_id"],"🎉 <b>Congratulations!</b>\n\nYour reseller upgrade has been approved. You are now an active reseller on both the bot and website.",parse_mode="HTML")
    await c.answer("Reseller approved.")

@router.callback_query(F.data.startswith("reject_reseller:"))
async def reject_reseller(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    oid=c.data.split(":",1)[1];r=reseller_payments.find_one({"upgrade_id":oid,"status":"pending_review"})
    if not r:return await c.answer("Payment not found.",show_alert=True)
    reseller_payments.update_one({"_id":r["_id"]},{"$set":{"status":"rejected","reviewed_by":c.from_user.id,"updated_at":now()}})
    await c.bot.send_message(r["telegram_id"],"❌ Your reseller upgrade payment was rejected. Please contact support if you believe this is an error.")
    await c.answer("Rejected.")

@router.callback_query(F.data.startswith("approve_wallet:"))
async def approve_wallet(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    oid=c.data.split(":",1)[1];r=reseller_payments.find_one({"topup_id":oid,"status":"pending_review"})
    if not r:return await c.answer("Payment not found.",show_alert=True)
    users.update_one({"telegram_id":r["telegram_id"]},{"$inc":{"balance":float(r["amount"])},"$set":{"updated_at":now()}},upsert=True)
    new_bal = sync_user_wallet(r["telegram_id"])
    wallet_transactions.insert_one({"telegram_id":r["telegram_id"],"type":"topup","amount":float(r["amount"]),"balance_after":new_bal,"topup_id":oid,"created_at":now()})
    reseller_payments.update_one({"_id":r["_id"]},{"$set":{"status":"approved","reviewed_by":c.from_user.id,"updated_at":now()}})
    await c.bot.send_message(r["telegram_id"],f"💰 <b>Wallet credited</b>\n\nAdded: ₹{float(r['amount']):.2f}\nNew balance: ₹{new_bal:.2f}",parse_mode="HTML")
    await log_event(c.bot,"Funds added",f"👤 User: <code>{r['telegram_id']}</code>\n💰 Added: ₹{float(r['amount']):.2f}\n💳 Top-up: <code>{oid}</code>\n👮 Approved by: <code>{c.from_user.id}</code>")
    await c.answer("Wallet credited.")

@router.callback_query(F.data.startswith("reject_wallet:"))
async def reject_wallet(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    oid=c.data.split(":",1)[1];r=reseller_payments.find_one({"topup_id":oid,"status":"pending_review"})
    if not r:return await c.answer("Payment not found.",show_alert=True)
    reseller_payments.update_one({"_id":r["_id"]},{"$set":{"status":"rejected","reviewed_by":c.from_user.id,"updated_at":now()}})
    await c.bot.send_message(r["telegram_id"],"❌ Your wallet top-up was rejected.")
    await c.answer("Rejected.")



# ================= SUPPORT TICKETS =================

@router.callback_query(F.data.startswith("ticket_reply:"))
async def ticket_reply_start(c, state:FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    ticket_id=c.data.split(":",1)[1]
    t=support_tickets.find_one({"ticket_id":ticket_id,"status":{"$in":["open","replied"]}})
    if not t: return await c.answer("Ticket not found or already closed.", show_alert=True)
    await state.set_state(TicketAdminReply.message)
    await state.update_data(ticket_id=ticket_id)
    await c.message.answer(f"💬 Send your reply for ticket <code>{ticket_id}</code>.",parse_mode="HTML")
    await c.answer()

@router.message(TicketAdminReply.message)
async def ticket_admin_reply(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id):
        await state.clear(); return
    data=await state.get_data(); ticket_id=data.get("ticket_id")
    t=support_tickets.find_one({"ticket_id":ticket_id})
    if not t: await state.clear(); return await m.answer("Ticket not found.")
    reply=(m.text or m.caption or "").strip()
    if not reply: return await m.answer("Please send a text reply.")
    support_tickets.update_one({"_id":t["_id"]},{"$set":{"status":"replied","admin_id":m.from_user.id,"admin_reply":reply,"updated_at":now()},
                                              "$push":{"messages":{"from":"admin","admin_id":m.from_user.id,"text":reply,"created_at":now()}}})
    await state.clear()
    try:
        await m.bot.send_message(t["telegram_id"],f"🎫 <b>Support Ticket {ticket_id}</b>\n\n💬 {escape(reply)}",parse_mode="HTML")
    except Exception: pass
    await m.answer("✅ Reply sent.")

@router.callback_query(F.data.startswith("ticket_close:"))
async def ticket_close(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    ticket_id=c.data.split(":",1)[1]
    t=support_tickets.find_one({"ticket_id":ticket_id,"status":{"$ne":"closed"}})
    if not t: return await c.answer("Ticket not found or already closed.",show_alert=True)
    support_tickets.update_one({"_id":t["_id"]},{"$set":{"status":"closed","closed_by":c.from_user.id,"updated_at":now()}})
    try:
        await c.bot.send_message(t["telegram_id"],f"🎫 <b>Ticket {ticket_id} closed.</b>\n\nIf you need further help, create a new ticket.",parse_mode="HTML")
    except Exception: pass
    try: await c.message.edit_reply_markup(reply_markup=None)
    except Exception: pass
    await c.answer("Ticket closed.")

@router.message(Command("tickets"))
async def tickets_cmd(m:Message):
    if not is_admin(m.from_user.id): return await deny(m)
    rows=list(support_tickets.find({"status":{"$ne":"closed"}}).sort("created_at",-1).limit(30))
    if not rows: return await m.answer("No open tickets.")
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    for t in rows:
        markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💬 Reply",callback_data=f"ticket_reply:{t['ticket_id']}",style="primary"),
             InlineKeyboardButton(text="🔴 Close",callback_data=f"ticket_close:{t['ticket_id']}",style="danger")]
        ])
        await m.answer(
            f"🎫 <b>{t['ticket_id']}</b>\nUser: <code>{t['telegram_id']}</code>\n"
            f"@{t.get('username') or '-'}\nStatus: {t.get('status','open')}\n\n{escape(t.get('message',''))}",
            parse_mode="HTML",reply_markup=markup)

# ================= POWER ADMIN =================
@router.message(Command("poweradmin", "power_admin", "poweradminpanel"))
async def power_admin(m: Message, state:FSMContext=None, admin_id=None):
    if not is_admin(admin_id if admin_id is not None else m.from_user.id):
        return await deny(m)
    if state:
        await state.clear()
    s=dashboard_snapshot(users,orders,payments,products,coupons,settings)
    kb=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Analytics",callback_data="pa:analytics"),
         InlineKeyboardButton(text="💳 Payments",callback_data="pa:payments")],
        [InlineKeyboardButton(text="🧾 Orders",callback_data="pa:orders"),
         InlineKeyboardButton(text="👥 Users",callback_data="pa:users")],
        [InlineKeyboardButton(text="💎 Resellers",callback_data="pa:resellers"),
         InlineKeyboardButton(text="🎟️ Coupons",callback_data="pa:coupons")],
        [InlineKeyboardButton(text="🛍️ Products",callback_data="pa:products"),
         InlineKeyboardButton(text="🎲 Ludo Spin",callback_data="pa:ludo")],
        [InlineKeyboardButton(text="⚙️ Settings",callback_data="pa:settings")],
        [InlineKeyboardButton(text="🔌 API Setup",callback_data="pa:api")],
        [InlineKeyboardButton(text="📢 Broadcast",callback_data="pa:broadcast"),
         InlineKeyboardButton(text="🔄 Refresh",callback_data="pa:refresh")]
    ])
    await m.answer(
        "🛡️ <b>HAPPY KEY BOT — POWER ADMIN</b>\n\n"
        f"👥 Users: <b>{s['users']}</b>\n"
        f"💎 Active Resellers: <b>{s['active_resellers']}</b>\n"
        f"🛍️ Products: <b>{s['products']}</b>\n"
        f"🧾 Orders: <b>{s['orders']}</b>\n"
        f"✅ Completed: <b>{s['completed']}</b>\n"
        f"⏳ Pending: <b>{s['pending']}</b>\n"
        f"💰 Revenue: <b>₹{s['revenue']:.2f}</b>\n"
        f"📅 Today: <b>₹{s['today_revenue']:.2f}</b>\n"
        f"🎟️ Coupons: <b>{s['coupons']}</b>\n\n"
        "Select a management section:",
        reply_markup=kb,parse_mode="HTML"
    )


@router.message(Command("admincommands"))
async def admin_commands_menu(m: Message):
    if not is_admin(m.from_user.id):
        return await deny(m)
    await m.answer(
        "🛠️ <b>ADMIN MANAGEMENT</b>\nChoose a section below. Each button opens its inline management menu.",
        reply_markup=admin_home(),
        parse_mode="HTML",
    )

@router.callback_query(F.data=="pa:refresh")
async def pa_refresh(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Not allowed",show_alert=True)
    await c.message.delete()
    await power_admin(c.message, admin_id=c.from_user.id)
    await c.answer("Dashboard refreshed")

@router.callback_query(F.data=="pa:analytics")
async def pa_analytics(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Not allowed",show_alert=True)
    s=dashboard_snapshot(users,orders,payments,products,coupons,settings)
    rows=top_products(orders,10)
    msg=["📊 <b>SALES ANALYTICS</b>","",f"💰 Revenue: ₹{s['revenue']:.2f}",
         f"📅 Today: ₹{s['today_revenue']:.2f}",f"✅ Completed: {s['completed']}","",
         "<b>TOP PRODUCTS</b>"]
    msg += [f"{i}. {r['name']} — {r['orders']} orders — ₹{r['revenue']:.2f}"
            for i,r in enumerate(rows,1)] or ["No completed sales yet."]
    await c.message.edit_text("\n".join(msg),reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Power Admin",callback_data="pa:refresh")]
    ]),parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data.startswith("ludo_set:"))
async def ludo_set_start(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Not allowed", show_alert=True)
    number = int(c.data.split(":", 1)[1])
    await state.update_data(ludo_number=number)
    await state.set_state(LudoReward.reward)
    await c.message.answer(f"🎲 Send the new prize amount (INR) for number <b>{number}</b>. Send 0 to disable the reward.", parse_mode="HTML")
    await c.answer()

@router.message(LudoReward.reward)
async def ludo_reward_save(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    try:
        reward = float((m.text or "").strip())
        if reward < 0:
            raise ValueError
    except Exception:
        return await m.answer("Enter a valid amount ₹0 or greater. Decimals are allowed.")
    data = await state.get_data()
    number = int(data.get("ludo_number", 0))
    if number not in range(1, 7):
        await state.clear()
        return await m.answer("Invalid Ludo number.")
    rewards = get_setting("ludo_prizes_inr", {str(i): 0 for i in range(1, 7)})
    if not isinstance(rewards, dict):
        rewards = {str(i): 0 for i in range(1, 7)}
    rewards[str(number)] = reward
    set_setting("ludo_prizes_inr", rewards)
    await state.clear()
    await m.answer(f"✅ Number {number} prize updated to ₹{reward:.2f}.\n\nOpen /poweradmin → 🎲 Ludo Spin to manage the other numbers.")

@router.callback_query(F.data.startswith("pa:"))
async def pa_sections(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Not allowed",show_alert=True)
    key=c.data.split(":",1)[1]
    if key == "payments":
        rows=list(payments.find({"status":"pending_review"}).sort("created_at",-1).limit(30))
        reseller_rows=list(reseller_payments.find({"status":"pending_review"}).sort("created_at",-1).limit(30))
        total=len(rows)+len(reseller_rows)
        try:
            await c.message.edit_text(
                f"💳 <b>PAYMENT CENTER</b>\n\nPending manual reviews: <b>{total}</b>\n\n"
                "Payment screenshots are shown below with Approve/Reject controls.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Power Admin",callback_data="pa:refresh")]]),
                parse_mode="HTML")
        except Exception:
            pass
        for p in rows:
            cap=(f"🟡 <b>BINANCE / MANUAL PAYMENT</b>\n\n"
                 f"Order: <code>{p.get('order_id','-')}</code>\n"
                 f"User: <code>{orders.find_one({'order_id':p.get('order_id')}) .get('telegram_id','-') if orders.find_one({'order_id':p.get('order_id')}) else '-'}</code>\n"
                 f"Amount: ₹{float(p.get('amount',0)):.2f}\n"
                 f"Method: {p.get('payment_method','manual')}\n"
                 f"Binance ID: <code>{p.get('binance_id','-')}</code>")
            markup=review(p['order_id'])
            if p.get('photo_id'):
                await c.bot.send_photo(c.from_user.id,p['photo_id'],caption=cap,parse_mode="HTML",reply_markup=markup)
            else:
                await c.bot.send_message(c.from_user.id,cap,parse_mode="HTML",reply_markup=markup)
        for r in reseller_rows:
            kind=r.get('kind','topup')
            identifier=r.get('upgrade_id') or r.get('topup_id')
            cap=(f"🟡 <b>BINANCE / WALLET PAYMENT</b>\n\n"
                 f"Type: {kind.upper()}\nUser: <code>{r.get('telegram_id','-')}</code>\n"
                 f"Amount: ₹{float(r.get('amount',0)):.2f}\n"
                 f"Method: {r.get('payment_method','manual')}\n"
                 f"Binance ID: <code>{r.get('binance_id','-')}</code>\n"
                 f"ID: <code>{identifier}</code>")
            markup=review(identifier,"reseller" if kind=="upgrade" else "wallet")
            if r.get('photo_id'):
                await c.bot.send_photo(c.from_user.id,r['photo_id'],caption=cap,parse_mode="HTML",reply_markup=markup)
            else:
                await c.bot.send_message(c.from_user.id,cap,parse_mode="HTML",reply_markup=markup)
        await c.answer("Payment center opened")
        return
    if key == "ludo":
        rewards = get_setting("ludo_prizes_inr", {str(i): 0 for i in range(1, 7)})
        if not isinstance(rewards, dict):
            rewards = {str(i): 0 for i in range(1, 7)}
        text = "🎲 <b>LUDO SPIN PRIZES</b>\n\n" + "\n".join(
            f"{i}️⃣ → <b>₹{float(rewards.get(str(i), 0) or 0):.2f}</b>" for i in range(1, 7)
        ) + "\n\nChoose a number to change its prize.\nThe prize is credited directly to the user's wallet balance."
        kb = [[InlineKeyboardButton(text=f"{i}️⃣ Set prize", callback_data=f"ludo_set:{i}")] for i in range(1, 7)]
        kb.append([InlineKeyboardButton(text="🔙 Power Admin", callback_data="pa:refresh")])
        await c.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
        await c.answer()
        return

    names={"payments":"💳 PAYMENT CENTER","orders":"🧾 ORDER CENTER","users":"👥 USER CENTER",
           "resellers":"💎 RESELLER CENTER","coupons":"🎟️ COUPON CENTER",
           "products":"🛍️ PRODUCT CENTER","settings":"⚙️ STORE SETTINGS",
           "api":"🔌 RESELLER API CENTER","broadcast":"📢 BROADCAST CENTER"}
    if key in names:
        body = (
            "API controls:\n"
            "/setadityakey\n/setadityabase URL\n/setapi on|off\n/syncapi\n"
            "/adityabalance\n/setprofit 20\n/apiprices\n/setapiprice PLAN_ID PRICE\n"
            "/clearapiprice PLAN_ID\n\n"
            "/fam_setup\n/setfamkey API_KEY\n/setfambase URL\n/setfamwebhook URL\n/setfamapi on|off\n/fampaystatus"
            if key == "api" else
            "Management controls are available from the existing admin commands. "
            "This panel provides a central navigation point."
        )
        await c.message.edit_text(
            f"<b>{names[key]}</b>\n\n{body}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Power Admin",callback_data="pa:refresh")]
            ]),parse_mode="HTML")
    await c.answer()


# ---------- Power UI/content and runtime admin management ----------

def _content_home_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu Buttons", callback_data="ui_buttons")],
        [InlineKeyboardButton(text="📄 Page Descriptions", callback_data="ui_pages")],
        [InlineKeyboardButton(text="📦 Product Content", callback_data="ui_products")],
        [InlineKeyboardButton(text="🗑️ Deleted Products", callback_data="ui_deleted_products")],
        [InlineKeyboardButton(text="📂 Category Emojis", callback_data="ui_categories")],
        [InlineKeyboardButton(text="📋 Plan Content", callback_data="ui_plans")],
        [InlineKeyboardButton(text="⬅️ Admin Home", callback_data="admin_home")],
    ])

@router.callback_query(F.data=="ui_categories")
async def ui_categories(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    explicit=get_setting("categories",[])
    used=[x for x in products.distinct("category") if x]
    names=sorted(set((explicit if isinstance(explicit,list) else [])+used))
    kb=[[InlineKeyboardButton(text=str(name), callback_data=f"ui_category:{name}")] for name in names]
    kb.append([InlineKeyboardButton(text="⬅️ Content Center",callback_data="adm_content")])
    await c.message.edit_text("📂 <b>CATEGORY EMOJIS</b>\n\nSelect a category to add or change its emoji.", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data.startswith("ui_category:"))
async def ui_category(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    name=c.data.split(":",1)[1]
    icons=get_setting("category_icons",{})
    icon=icons.get(name,{}) if isinstance(icons,dict) else {}
    kb=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="😀 Unicode Emoji",callback_data=f"category_edit:emoji:{name}")],
        [InlineKeyboardButton(text="✨ Custom Emoji ID",callback_data=f"category_edit:custom:{name}")],
        [InlineKeyboardButton(text="♻️ Reset Emoji",callback_data=f"category_edit:reset:{name}")],
        [InlineKeyboardButton(text="⬅️ Categories",callback_data="ui_categories")],
    ])
    await c.message.edit_text(f"📂 <b>{escape(name)}</b>\n\nEmoji: {escape(str(icon.get('emoji') or 'None'))}\nCustom Emoji ID: <code>{escape(str(icon.get('custom_emoji_id') or 'None'))}</code>", reply_markup=kb, parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data.startswith("category_edit:"))
async def category_edit_start(c,state:FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    _,field,name=c.data.split(":",2)
    icons=get_setting("category_icons",{})
    if not isinstance(icons,dict): icons={}
    if field=="reset":
        icons.pop(name,None)
        settings.update_one({"key":"category_icons"},{"$set":{"value":icons,"updated_at":now()}},upsert=True)
        return await c.answer("Category emoji reset.",show_alert=True)
    await state.update_data(category_name=name,category_icon_field=field)
    await state.set_state(CategoryEdit.value)
    await c.message.answer("Send one Unicode emoji, or 0 for none." if field=="emoji" else "Send the Telegram custom emoji ID, or 0 for none.")
    await c.answer()

@router.message(CategoryEdit.value)
async def category_edit_save(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    data=await state.get_data(); name=data.get("category_name"); field=data.get("category_icon_field")
    value=(m.text or "").strip()
    if not name or field not in {"emoji","custom"}: await state.clear(); return await m.answer("Invalid category edit session.")
    icons=get_setting("category_icons",{})
    if not isinstance(icons,dict): icons={}
    icon=icons.get(name,{}) if isinstance(icons.get(name,{}),dict) else {}
    icon["emoji" if field=="emoji" else "custom_emoji_id"]="" if value=="0" else value
    icons[name]=icon
    settings.update_one({"key":"category_icons"},{"$set":{"value":icons,"updated_at":now()}},upsert=True)
    await state.clear(); await m.answer(f"✅ Category emoji updated for <b>{escape(name)}</b>.",parse_mode="HTML")

def _ui_edit_kb(kind, key):
    rows=[
        [InlineKeyboardButton(text="✏️ Change Label/Title", callback_data=f"ui_edit:{kind}:{key}:label")],
        [InlineKeyboardButton(text="😀 Change Emoji", callback_data=f"ui_edit:{kind}:{key}:emoji")],
        [InlineKeyboardButton(text="✨ Custom Emoji ID", callback_data=f"ui_edit:{kind}:{key}:custom")],
        [InlineKeyboardButton(text="📝 Change Description", callback_data=f"ui_edit:{kind}:{key}:desc")],
        [InlineKeyboardButton(text="🎞 Description Animated Emoji", callback_data=f"ui_edit:{kind}:{key}:desc_custom")],
    ]
    if kind == "page":
        rows.insert(1,[InlineKeyboardButton(text="🎞 Paste Formatted Animated Title", callback_data=f"ui_edit:{kind}:{key}:rich_title")])
        rows.insert(5,[InlineKeyboardButton(text="🎨 Paste Formatted Description", callback_data=f"ui_edit:{kind}:{key}:rich_desc")])
    rows.extend([
        [InlineKeyboardButton(text="♻️ Reset", callback_data=f"ui_reset:{kind}:{key}")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data=f"ui_back:{kind}")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.callback_query(F.data=="adm_feature_content")
async def adm_feature_content(c):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only", show_alert=True)
    rows = [
        [InlineKeyboardButton(text="💰 Add Fund Page", callback_data="ui_item:page:addfund")],
        [InlineKeyboardButton(text="🟡 Pay With Binance Page", callback_data="ui_item:page:binance")],
        [InlineKeyboardButton(text="📸 Binance Screenshot Page", callback_data="ui_item:page:binance_upload")],
        [InlineKeyboardButton(text="🎲 Ludo Spin Page", callback_data="ui_item:page:ludo_spin")],
        [InlineKeyboardButton(text="⏳ Ludo Cooldown Page", callback_data="ui_item:page:ludo_denied")],
        [InlineKeyboardButton(text="🎁 Ludo Result Page", callback_data="ui_item:page:ludo_result")],
        [InlineKeyboardButton(text="🎫 Support Ticket Page", callback_data="ui_item:page:support_ticket")],
        [InlineKeyboardButton(text="💳 Pay With UPI Button", callback_data="ui_item:button:addfund_upi")],
        [InlineKeyboardButton(text="🟡 Pay With Binance Button", callback_data="ui_item:button:addfund_binance")],
        [InlineKeyboardButton(text="📸 Payment Screenshot Button", callback_data="ui_item:button:binance_upload")],
        [InlineKeyboardButton(text="🎲 Ludo Spin Button", callback_data="ui_item:button:ludo_spin")],
        [InlineKeyboardButton(text="🎫 Create Ticket Button", callback_data="ui_item:button:create_ticket")],
        [InlineKeyboardButton(text="⚙️ Binance Payment Settings", callback_data="adm_binance_settings")],
        [InlineKeyboardButton(text="⬅️ Admin Home", callback_data="admin_home")],
    ]
    await c.message.edit_text(
        "✨ <b>NEW FEATURE CONTENT</b>\n\n"
        "These are the V8/V9 features that can now be customized directly from the admin panel.\n\n"
        "Edit the title, description, Unicode emoji, or Telegram custom emoji ID for pages. "
        "Edit the label and emoji/custom emoji for buttons.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="adm_binance_settings")
async def adm_binance_settings(c):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only", show_alert=True)
    binance_id = str(get_setting("binance_id", "997428786") or "")
    rate = float(get_setting("binance_rate_inr", 90) or 90)
    text = (
        "⚙️ <b>BINANCE PAYMENT SETTINGS</b>\n\n"
        f"Binance ID: <code>{escape(binance_id) or 'Not set'}</code>\n"
        f"Exchange rate: <b>₹{rate:.2f} / USDT</b>\n\n"
        "These values are used by both Binance order payments and Add Fund → Binance.\n"
        "You can change them here without editing the source code."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🆔 Change Binance ID", callback_data="binset:id")],
        [InlineKeyboardButton(text="💱 Change USDT Rate", callback_data="binset:rate")],
        [InlineKeyboardButton(text="⬅️ New Feature Content", callback_data="adm_feature_content")],
    ])
    await c.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data.startswith("binset:"))
async def binset_start(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only", show_alert=True)
    field = c.data.split(":", 1)[1]
    await state.update_data(binance_setting_field=field)
    await state.set_state(BinanceSettings.value)
    prompt = (
        "🆔 Send the new Binance ID." if field == "id"
        else "💱 Send the new INR value for 1 USDT. Example: 90"
    )
    await c.message.answer("✏️ " + prompt)
    await c.answer()

@router.message(BinanceSettings.value)
async def binset_save(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    data = await state.get_data()
    field = data.get("binance_setting_field")
    value = (m.text or "").strip()
    if field == "id":
        if not value or len(value) > 100:
            return await m.answer("Enter a valid Binance ID.")
        set_setting("binance_id", value)
        msg = "✅ Binance ID updated."
    elif field == "rate":
        try:
            rate = float(value)
            if rate <= 0 or rate > 100000:
                raise ValueError
        except ValueError:
            return await m.answer("Enter a valid positive INR rate, for example 90.")
        set_setting("binance_rate_inr", rate)
        msg = f"✅ Binance rate updated to ₹{rate:.2f} per USDT."
    else:
        await state.clear()
        return await m.answer("❌ Invalid Binance setting.")
    await state.clear()
    await m.answer(msg + "\n\nOpen /admin → ✨ New Feature Content → ⚙️ Binance Payment Settings to verify.")

@router.callback_query(F.data=="adm_content")
async def adm_content(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    await c.message.edit_text(
        "🎨 <b>BOT CONTENT & UI CENTER</b>\n\n"
        "Everything below is stored in MongoDB and can be changed without editing Python.\n\n"
        "• Main menu and feature button labels + emoji + custom emoji IDs\n"
        "• All page titles and descriptions, including newer V8 pages\n"
        "• Add Fund / UPI / Binance / screenshot / Back controls\n"
        "• Ludo Spin, cooldown, result and support-ticket content\n"
        "• Product descriptions + emoji + custom emoji IDs\n"
        "• Plan emoji + custom emoji IDs + descriptions\n\n"
        "Choose what you want to manage:",
        reply_markup=_content_home_kb(), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="ui_buttons")
async def ui_buttons(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    keys=["shop","orders","profile","addfund","ludo_spin","referral","reseller","howto","support",
          "wallet","addbalance","wallethistory","allfiles","back_home","back_shop","back_services",
          "back_payment","pay_upi","pay_binance","coupon","pay_balance","open_payment","check_payment",
          "cancel_payment","watch_tutorial","contact_admin","share_referral","join_channel","verify_channel",
          "reseller_upgrade_pay","addfund_upi","addfund_binance","addfund_other","binance_upload","telegram_support",
          "whatsapp_support","create_ticket"]
    rows=[]
    for key in keys:
        rows.append([InlineKeyboardButton(text=button_text(key), callback_data=f"ui_item:button:{key}")])
    rows.append([InlineKeyboardButton(text="⬅️ Content Center", callback_data="adm_content")])
    await c.message.edit_text("🎛️ <b>BUTTONS</b>\n\nSelect any button to customize it.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data=="ui_pages")
async def ui_pages(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    keys=["home","shop","categories","orders","profile","addfund","payment","binance","binance_upload",
          "ludo_spin","ludo_denied","ludo_result","support","support_ticket","referral","wallet","wallethistory",
          "reseller","howto"]
    rows=[[InlineKeyboardButton(text=page(k).get("title",k), callback_data=f"ui_item:page:{k}")] for k in keys]
    rows.append([InlineKeyboardButton(text="⬅️ Content Center", callback_data="adm_content")])
    await c.message.edit_text("📄 <b>PAGE CONTENT</b>\n\nSelect a page to edit its title and description.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data.startswith("ui_item:"))
async def ui_item(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    _,kind,key=c.data.split(":",2)
    if kind=="button":
        b=button(key)
        text=(f"🎛️ <b>{button_text(key)}</b>\n\n"
              f"Label: <code>{b.get('label','')}</code>\n"
              f"Emoji: <code>{b.get('emoji','')}</code>\n"
              f"Custom Emoji ID: <code>{b.get('custom_emoji_id') or 'Not set'}</code>")
    else:
        p=page(key)
        text=(f"📄 <b>{p.get('title',key)}</b>\n\n"
              f"<b>Description:</b>\n{p.get('description','')[:2500]}")
    await c.message.edit_text(text,reply_markup=_ui_edit_kb(kind,key),parse_mode="HTML"); await c.answer()

@router.callback_query(F.data.startswith("ui_edit:"))
async def ui_edit_start(c:CallbackQuery,state:FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    _,kind,key,field=c.data.split(":",3)
    await state.update_data(kind=kind,key=key,field=field)
    await state.set_state(UIEdit.value)
    prompts={
        "label":"Send the new button label/title. Do not include the emoji.",
        "emoji":"Send one Unicode emoji, or send 0 for none.",
        "custom":"Send the Telegram custom emoji ID, or 0 for none.",
        "desc":"Send the new description. HTML supported for normal formatting.",
        "desc_custom":"Send CUSTOM_EMOJI_ID|EMOJI\nExample: 5312361253610475399|🛒",
        "rich_title":"Send or paste the complete formatted title exactly as it should appear. Animated emojis and Telegram formatting will be preserved.",
        "rich_desc":"Send or paste the complete formatted description exactly as it should appear. Line breaks, formatting, links and animated emojis will be preserved.",
    }
    await c.message.answer("✏️ "+prompts[field])
    await c.answer()

@router.message(UIEdit.value)
async def ui_edit_save(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    d=await state.get_data()
    value=(m.text or "").strip()
    field=d["field"]
    if d.get("product_id"):
        val="" if value=="0" and field in ("emoji","custom") else value
        dbfield={"desc":"description","emoji":"emoji","custom":"custom_emoji_id"}[field]
        products.update_one({"_id":ObjectId(d["product_id"])},{"$set":{dbfield:val,"updated_at":now()}})
        await state.clear(); return await m.answer("✅ Product updated.")
    if d.get("plan_id"):
        val="" if value=="0" and field in ("emoji","custom") else value
        dbfield={"desc":"description","emoji":"emoji","custom":"custom_emoji_id"}[field]
        plans.update_one({"_id":ObjectId(d["plan_id"])},{"$set":{dbfield:val,"updated_at":now()}})
        await state.clear(); return await m.answer("✅ Plan updated.")
    kind=d["kind"]; key=d["key"]
    if field in ("rich_title","rich_desc"):
        if kind != "page":
            await state.clear()
            return await m.answer("❌ Formatted paste is available only for pages.")
        rich_value=(m.html_text or m.text or "").strip()
        if not rich_value:
            return await m.answer("Send a non-empty formatted message.")
        if len(rich_value)>12000:
            return await m.answer("The formatted content is too long. Please shorten it.")
        if field=="rich_title":
            set_page(key,title=rich_value,raw_title_html=True,emoji="",custom_emoji_id="")
        else:
            set_page(key,description=rich_value)
        await state.clear()
        return await m.answer("✅ Saved exactly with Telegram formatting and animated emojis.",parse_mode="HTML")
    if field in ("emoji","custom") and value=="0": value=""
    if field=="label":
        target={"title":value,"raw_title_html":False} if kind=="page" else {"label":value}
    elif field=="emoji":
        target={"emoji":value[:20]}
    elif field=="custom":
        # Admin can paste a Telegram custom emoji directly; aiogram exposes its
        # numeric ID through the message entity. Numeric IDs are still accepted.
        custom_id = value
        if value and value != "0":
            for entity in (m.entities or []):
                if getattr(entity, "type", None) == "custom_emoji" and getattr(entity, "custom_emoji_id", None):
                    custom_id = str(entity.custom_emoji_id)
                    break
        target={"custom_emoji_id":("" if value=="0" else custom_id)}
    elif field=="desc_custom":
        if kind != "page":
            await state.clear()
            return await m.answer("❌ Animated description emoji is only for pages.")

        parts = [x.strip() for x in value.split("|", 2)]
        if len(parts) != 3:
            await state.clear()
            return await m.answer("❌ Send: OLD_EMOJI|CUSTOM_EMOJI_ID|CUSTOM_EMOJI")

        old_emoji, emoji_id, custom_fallback = parts

        import re
        match = re.search(r"\d{10,}", emoji_id)
        if not old_emoji or not match or not custom_fallback:
            await state.clear()
            return await m.answer("❌ Invalid format. Example: 💎|5312361253610475399|🛒")

        emoji_id = match.group(0)
        current_page = page(key)
        desc = current_page.get("description", "")

        new_emoji = f"<tg-emoji emoji-id='{emoji_id}'>{custom_fallback}</tg-emoji>"

        existing_tag = re.compile(
            r"<tg-emoji\s+emoji-id=['\"]\d+['\"]>"
            + re.escape(old_emoji)
            + r"</tg-emoji>"
        )

        if existing_tag.search(desc):
            desc = existing_tag.sub(new_emoji, desc, count=1)
        elif old_emoji in desc:
            desc = desc.replace(old_emoji, new_emoji, 1)
        else:
            await state.clear()
            return await m.answer(f"❌ Emoji {old_emoji} not found in this description.")

        target={"description":desc}
    else:
        target={"description":value}
    if kind=="button": set_button(key,**target)
    else: set_page(key,**target)
    await state.clear()
    await m.answer("✅ Saved. Open the Content Center again to verify the change.")

@router.callback_query(F.data.startswith("ui_reset:"))
async def ui_reset(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    _,kind,key=c.data.split(":",2)
    if kind=="button": reset_button(key)
    else: reset_page(key)
    await c.answer("♻️ Reset to default.",show_alert=True)

@router.callback_query(F.data=="ui_products")
async def ui_products(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    rows=list(products.find({"deleted": {"$ne": True}},{"name":1,"emoji":1,"custom_emoji_id":1,"active":1}).sort("created_at",-1).limit(100))
    kb=[[InlineKeyboardButton(text=f"{'🟢' if p.get('active') else '🔴'} {str(p.get('name','Product'))[:48]}", callback_data=f"ui_product:{p['_id']}")] for p in rows]
    deleted_count = products.count_documents({"deleted": True})
    kb.append([InlineKeyboardButton(text=f"🗑️ Deleted Products ({deleted_count})",callback_data="ui_deleted_products")])
    kb.append([InlineKeyboardButton(text="⬅️ Content Center",callback_data="adm_content")])
    await c.message.edit_text("📦 <b>PRODUCT CONTENT</b>\n\nSelect a product to edit its icon or category.",reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),parse_mode="HTML")
    await c.answer()

@router.callback_query(F.data == "ui_deleted_products")
async def ui_deleted_products(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    rows = list(products.find({"deleted": True}, {"name": 1, "category": 1}).sort("deleted_at", -1).limit(80))
    kb = [
        [InlineKeyboardButton(
            text=f"♻️ {str(p.get('name') or 'Product')[:48]}",
            callback_data=f"ui_restore_product:{p['_id']}",
        )]
        for p in rows
    ]
    kb.append([InlineKeyboardButton(text="⬅️ Product Content", callback_data="ui_products")])
    await c.message.edit_text(
        "🗑️ <b>DELETED PRODUCTS</b>\n\n"
        f"Archived products: <b>{products.count_documents({'deleted': True})}</b>\n"
        "Tap a product to restore it to the customer shop.\n"
        "Orders and plans are retained.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),
        parse_mode="HTML",
    )
    await c.answer()

@router.callback_query(F.data.startswith("ui_restore_product:"))
async def ui_restore_product(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    try:
        oid = ObjectId(c.data.split(":", 1)[1])
    except Exception:
        return await c.answer("Invalid product.", show_alert=True)
    result = products.update_one(
        {"_id": oid, "deleted": True},
        {"$set": {"active": True, "updated_at": now()},
         "$unset": {"deleted": "", "deleted_at": "", "deleted_by": "", "deleted_reason": ""}},
    )
    if not result.modified_count:
        return await c.answer("Archived product not found.", show_alert=True)
    await c.answer("Product restored.", show_alert=True)
    # Refresh the archive list after restoring.
    rows = list(products.find({"deleted": True}, {"name": 1}).sort("deleted_at", -1).limit(80))
    kb = [[InlineKeyboardButton(text=f"♻️ {str(p.get('name') or 'Product')[:48]}", callback_data=f"ui_restore_product:{p['_id']}")] for p in rows]
    kb.append([InlineKeyboardButton(text="⬅️ Product Content", callback_data="ui_products")])
    await c.message.edit_text(
        "🗑️ <b>DELETED PRODUCTS</b>\n\n"
        f"Archived products: <b>{products.count_documents({'deleted': True})}</b>\n"
        "Tap a product to restore it to the customer shop.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),
        parse_mode="HTML",
    )

@router.callback_query(F.data.startswith("ui_product:"))
async def ui_product(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    pid=c.data.split(":",1)[1]
    try:p=products.find_one({"_id":ObjectId(pid)})
    except:p=None
    if not p:return await c.answer("Product not found.",show_alert=True)
    kb=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="😀 Unicode Emoji",callback_data=f"prod_edit:{pid}:emoji")],
        [InlineKeyboardButton(text="✨ Custom Emoji ID",callback_data=f"prod_edit:{pid}:custom")],
        [InlineKeyboardButton(text="📂 Category",callback_data=f"prod_category:{pid}")],
        [InlineKeyboardButton(text="♻️ Reset Icon",callback_data=f"prod_reset:{pid}")],
        [InlineKeyboardButton(text="⬅️ Products",callback_data="ui_products")],
    ])
    await c.message.edit_text(
        f"📦 <b>{p.get('name','Product')}</b>\n\n"
        f"Category: {p.get('category') or 'Not set'}\n"
        f"Emoji: {p.get('emoji') or 'None'}\n"
        f"Custom Emoji ID: {p.get('custom_emoji_id') or 'None'}",
        reply_markup=kb,parse_mode="HTML"); await c.answer()

@router.callback_query(F.data.startswith("prod_category:"))
async def prod_category_start(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    pid = c.data.split(":", 1)[1]
    try:
        product = products.find_one({"_id": ObjectId(pid)})
    except Exception:
        product = None
    if not product:
        return await c.answer("Product not found.", show_alert=True)
    cats = get_setting("categories", [])
    listing = "\n".join(f"• {x}" for x in cats) if isinstance(cats, list) and cats else "No categories yet."
    await state.update_data(product_id=pid, field="category")
    await state.set_state(EditProduct.value)
    await c.message.answer(
        f"📂 <b>Category for {escape(str(product.get('name','Product')))}</b>\n\n"
        f"Existing categories:\n{listing}\n\nSend an existing category or a new category name.",
        parse_mode="HTML"
    )
    await c.answer()

@router.callback_query(F.data.startswith("prod_edit:"))
async def prod_edit_start(c,state:FSMContext):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    _,pid,field=c.data.split(":")
    await state.update_data(product_id=pid,field=field); await state.set_state(UIEdit.value)
    prompt={"desc":"Send the new product description.","emoji":"Send one Unicode emoji, or 0 for none.","custom":"Send the custom emoji ID, or 0 for none."}[field]
    await c.message.answer("✏️ "+prompt); await c.answer()

@router.callback_query(F.data.startswith("prod_reset:"))
async def prod_reset(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    try: products.update_one({"_id":ObjectId(c.data.split(":",1)[1])},{"$unset":{"emoji":"","custom_emoji_id":""},"$set":{"updated_at":now()}})
    except Exception: pass
    await c.answer("♻️ Product icon reset.",show_alert=True)

@router.callback_query(F.data=="ui_plans")
async def ui_plans(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    rows=list(plans.find({},{"duration":1,"product_id":1,"emoji":1,"custom_emoji_id":1}).sort("created_at",-1).limit(150))
    kb=[]
    for p in rows:
        prod=products.find_one({"_id":p.get("product_id")},{"name":1}) or {}
        kb.append([InlineKeyboardButton(text=f"{p.get('emoji','')} {prod.get('name','Plan')} • {p.get('duration','-')}".strip(),callback_data=f"ui_plan:{p['_id']}")])
    kb.append([InlineKeyboardButton(text="⬅️ Content Center",callback_data="adm_content")])
    await c.message.edit_text("📋 <b>PLAN CONTENT</b>\n\nSelect a plan to customize its emoji, custom emoji ID or description.",reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),parse_mode="HTML"); await c.answer()

@router.callback_query(F.data.startswith("ui_plan:"))
async def ui_plan(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    try:p=plans.find_one({"_id":ObjectId(c.data.split(":",1)[1])})
    except:p=None
    if not p:return await c.answer("Plan not found.",show_alert=True)
    pid=str(p["_id"])
    kb=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="😀 Unicode Emoji",callback_data=f"plan_edit:{pid}:emoji")],
        [InlineKeyboardButton(text="✨ Custom Emoji ID",callback_data=f"plan_edit:{pid}:custom")],
        [InlineKeyboardButton(text="♻️ Reset Icon",callback_data=f"plan_reset:{pid}")],
        [InlineKeyboardButton(text="⬅️ Plans",callback_data="ui_plans")],
    ])
    await c.message.edit_text(
        f"📋 <b>{p.get('duration','Plan')}</b>\n\n"
        f"Emoji: {p.get('emoji') or 'None'}\n"
        f"Custom Emoji ID: {p.get('custom_emoji_id') or 'None'}",
        reply_markup=kb,parse_mode="HTML"); await c.answer()

@router.callback_query(F.data.startswith("plan_edit:"))
async def plan_edit_start(c,state:FSMContext):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    _,pid,field=c.data.split(":")
    await state.update_data(plan_id=pid,field=field); await state.set_state(UIEdit.value)
    prompt={"desc":"Send the new plan description.","emoji":"Send one Unicode emoji, or 0 for none.","custom":"Send the custom emoji ID, or 0 for none."}[field]
    await c.message.answer("✏️ "+prompt); await c.answer()


@router.callback_query(F.data=="adm_admins")
async def adm_admins(c):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.",show_alert=True)
    static=sorted(ADMIN_IDS); runtime=sorted(dynamic_admin_ids())
    text=("👑 <b>ADMIN MANAGEMENT</b>\n\n"
          f"Permanent admins: {', '.join(map(str,static)) or 'None'}\n"
          f"Added from panel: {', '.join(map(str,runtime)) or 'None'}\n\n"
          "Permanent admins cannot be removed here.")
    kb=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Admin",callback_data="admin_add")],
        [InlineKeyboardButton(text="➖ Remove Admin",callback_data="admin_remove")],
        [InlineKeyboardButton(text="⬅️ Admin Home",callback_data="admin_home")],
    ])
    await c.message.edit_text(text,reply_markup=kb,parse_mode="HTML"); await c.answer()

@router.callback_query(F.data=="admin_add")
async def admin_add_start(c,state:FSMContext):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    await state.set_state(AdminManage.value); await state.update_data(action="add")
    await c.message.answer("👤 Send the Telegram numeric user ID to add as admin."); await c.answer()

@router.callback_query(F.data=="admin_remove")
async def admin_remove_start(c,state:FSMContext):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    await state.set_state(AdminManage.value); await state.update_data(action="remove")
    await c.message.answer("👤 Send the Telegram numeric user ID to remove."); await c.answer()

@router.message(AdminManage.value)
async def admin_manage_save(m:Message,state:FSMContext):
    if not is_admin(m.from_user.id):return await deny(m)
    d=await state.get_data()
    action = d.get("action")
    if action == "order_find":
        order = orders.find_one({"order_id": (m.text or "").strip()})
        if not order:
            await state.clear()
            return await m.answer("Order not found.", reply_markup=admin_section_menu("orders"))
        payment = payments.find_one({"order_id": order.get("order_id")})
        await state.clear()
        return await m.answer(receipt(order, payment), parse_mode="HTML", reply_markup=admin_section_menu("orders"))
    if action in ("user_find", "user_block"):
        try: uid = int((m.text or "").strip())
        except: return await m.answer("Enter a numeric Telegram user ID.")
        user = users.find_one({"telegram_id": uid})
        if not user:
            await state.clear()
            return await m.answer("User not found.", reply_markup=admin_section_menu("users"))
        if action == "user_block":
            new_value = not bool(user.get("blocked", False))
            users.update_one({"telegram_id": uid}, {"$set": {"blocked": new_value, "updated_at": now()}})
            status = "blocked" if new_value else "unblocked"
            await state.clear()
            return await m.answer(f"✅ User <code>{uid}</code> {status}.", parse_mode="HTML", reply_markup=admin_section_menu("users"))
        order_count = orders.count_documents({"telegram_id": uid})
        await state.clear()
        return await m.answer(f"👤 <b>USER DETAILS</b>\nID: <code>{uid}</code>\nUsername: @{escape(str(user.get('username') or '-'))}\nBlocked: {'Yes' if user.get('blocked') else 'No'}\nBalance: ₹{float(user.get('balance',0) or 0):.2f}\nOrders: {order_count}", parse_mode="HTML", reply_markup=admin_section_menu("users"))
    try: uid = int((m.text or "").strip())
    except: return await m.answer("Enter a numeric Telegram user ID.")
    if action=="add":
        add_admin(uid); msg=f"✅ Admin <code>{uid}</code> added."
    else:
        if uid in ADMIN_IDS: return await m.answer("Permanent CONFIG.py admins cannot be removed from the panel.")
        remove_admin(uid); msg=f"✅ Admin <code>{uid}</code> removed."
    await state.clear(); await m.answer(msg,parse_mode="HTML")

@router.callback_query(F.data=="admin_home")
async def admin_home_callback(c):
    if not is_admin(c.from_user.id):return await c.answer("Admin only.",show_alert=True)
    await c.message.edit_text("🛠️ <b>ADMIN PANEL</b>\n\nChoose an option below.",reply_markup=admin_home(),parse_mode="HTML"); await c.answer()



# ================= API SETUP INLINE BUTTONS =================

@router.callback_query(F.data.startswith("adm_api_btn:"))
async def adm_api_btn_handler(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    action = c.data.split(":", 1)[1]
    if action == "ps_key":
        await state.set_state(AdminApiSetup.api_key)
        await state.update_data(panelstore_key_entry=True)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Cancel / Back", callback_data="adm_api", style="danger")]])
        await c.message.edit_text(
            "🔑 <b>SET PANELSTORE API KEY</b>\n\nSend the new PanelStore API key in your next message.\nYour message will be deleted automatically after saving.",
            reply_markup=kb, parse_mode="HTML"
        )
        return await c.answer()
    if action == "ad_key":
        await state.set_state(AdminApiSetup.api_key)
        await state.update_data(panelstore_key_entry=False)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Cancel / Back", callback_data="adm_api", style="danger")]])
        await c.message.edit_text(
            "🔑 <b>SET ADITYA API KEY</b>\n\nSend the new Aditya API key in your next message.\nYour message will be deleted automatically after saving.",
            reply_markup=kb, parse_mode="HTML"
        )
        return await c.answer()
    if action == "bn_key":
        await state.set_state(AdminApiSetup.api_key)
        await state.update_data(banti_api_key_entry=True, banti_master_key_entry=False, panelstore_key_entry=False)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Cancel / Back", callback_data="adm_api", style="danger")]])
        await c.message.edit_text("🔑 <b>SET BANTI API KEY</b>\n\nSend the Banti API key in your next message. Your message will be deleted after saving.", reply_markup=kb, parse_mode="HTML")
        return await c.answer()
    if action == "bn_master":
        await state.set_state(AdminApiSetup.api_key)
        await state.update_data(banti_master_key_entry=True, banti_api_key_entry=False, panelstore_key_entry=False)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Cancel / Back", callback_data="adm_api", style="danger")]])
        await c.message.edit_text("🔐 <b>SET BANTI MASTER KEY</b>\n\nSend the x-master-key value in your next message. Your message will be deleted after saving.", reply_markup=kb, parse_mode="HTML")
        return await c.answer()
    if action == "bn_toggle":
        enabled = not bool(get_setting("banti_enabled", False))
        if enabled and not banti_configured():
            return await c.answer("Set both Banti keys first.", show_alert=True)
        set_setting("banti_enabled", enabled)
        if not enabled:
            for pl in plans.find({"api_provider":"banti", "active":True, "provider_options":{"$exists":False}}):
                plans.update_one({"_id":pl["_id"]},{"$set":{"active":False,"banti_plan_disabled":True}})
            for prod in products.find({"active":True}):
                other = plans.count_documents({"product_id":prod["_id"],"active":True,"api_provider":{"$ne":"banti"}})
                hidden = plans.count_documents({"product_id":prod["_id"],"banti_plan_disabled":True})
                if hidden and not other:
                    products.update_one({"_id":prod["_id"]},{"$set":{"active":False,"banti_product_disabled":True}})
        else:
            plans.update_many({"api_provider":"banti","banti_plan_disabled":True},{"$set":{"active":True},"$unset":{"banti_plan_disabled":""}})
            products.update_many({"banti_product_disabled":True},{"$set":{"active":True},"$unset":{"banti_product_disabled":""}})
        return await adm_api(c)
    if action == "bn_help":
        await c.message.edit_text(
            "💱 <b>BANTI RATE & PLAN MAPPING</b>\n\n"
            "Set INR conversion rate: <code>/bantirate 28</code>\n"
            "Map an existing plan: <code>/bantimap PLAN_OBJECT_ID PRODUCT_ID DURATION USD_COST</code>\n"
            "For device-bound/V1 plans add <code>device</code> at the end.\n\n"
            "Catalog auto-sync is not available from the supplied API documentation; do not use a sync button for Banti until the provider supplies a catalog endpoint.\n\n"
            "Use /banti to view the current provider status.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="adm_api", style="danger")]]),
            parse_mode="HTML")
        return await c.answer()
    if action == "ps_bal":
        await c.answer("Checking PanelStore balance...")
        await panelstore_balance(c.message)
        return
    if action == "ad_bal":
        await c.answer("Checking Aditya balance...")
        await aditya_balance(c.message)
        return
    if action == "ps_sync":
        await c.answer("Syncing PanelStore catalog...")
        await sync_panelstore(c.message, state=state, admin_id=c.from_user.id)
        return
    if action == "ps_pending":
        pending_all = [str(x["_id"]) for x in plans.find({"api_provider": "panelstore", "price_pending": True}, {"_id": 1}).sort("sort", 1)]
        if not pending_all:
            return await c.answer("No pending PanelStore plans!", show_alert=True)
        await c.answer()
        await state.update_data(ps_pending_plan_ids=pending_all, ps_pending_total=len(pending_all))
        await _prompt_next_panelstore_price(c.message, state)
        return
    if action == "ad_sync":
        await c.answer("Syncing Aditya catalog...")
        await syncapi(c.message, state)
        return
    if action == "ps_markup":
        await state.set_state(AdminPanelStoreMarkup.customer_pct)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Cancel / Back", callback_data="adm_api", style="danger")]])
        await c.message.edit_text(
            "📈 <b>PANELSTORE MARKUP %</b>\n\nStep 1/2: Send the <b>Customer Markup Percentage</b> (e.g. <code>250</code> for 250%):",
            reply_markup=kb, parse_mode="HTML"
        )
        return await c.answer()


@router.message(AdminPanelStoreMarkup.customer_pct)
async def ps_markup_customer(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    try:
        pct = float((m.text or "").strip())
        if not (0 <= pct <= 10000):
            raise ValueError
    except ValueError:
        return await m.answer("Please enter a valid percentage between 0 and 10000.")
    await state.update_data(ps_customer_pct=pct)
    await state.set_state(AdminPanelStoreMarkup.reseller_pct)
    await m.answer("📈 Step 2/2: Send the <b>Reseller Markup Percentage</b> (e.g. <code>75</code> for 75%):", parse_mode="HTML")


@router.message(AdminPanelStoreMarkup.reseller_pct)
async def ps_markup_reseller(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    try:
        reseller_pct = float((m.text or "").strip())
        if not (0 <= reseller_pct <= 10000):
            raise ValueError
    except ValueError:
        return await m.answer("Please enter a valid percentage between 0 and 10000.")
    data = await state.get_data()
    customer_pct = float(data.get("ps_customer_pct", 250))
    set_setting("panelstore_customer_percent", customer_pct)
    set_setting("panelstore_reseller_percent", reseller_pct)
    changed = 0
    for pl in plans.find({"api_provider": "panelstore", "api_cost": {"$exists": True}}):
        try:
            cost = float(pl.get("api_cost", 0) or 0)
            if cost < 0:
                continue
        except (TypeError, ValueError):
            continue
        c_price = round(cost * (1 + customer_pct / 100), 2)
        r_price = round(cost * (1 + reseller_pct / 100), 2)
        upd_fields = {
            "original_normal_price": c_price,
            "original_reseller_price": r_price,
            "reseller_price": r_price,
            "updated_at": now(),
        }
        is_fixed = bool(pl.get("manual_price_fixed") or pl.get("global_price_enabled") or pl.get("custom_price_enabled"))
        if not is_fixed:
            upd_fields["normal_price"] = c_price
            upd_fields["price"] = c_price
        if not is_fixed and not pl.get("reseller_price_fixed"):
            upd_fields["reseller_price"] = r_price
        else:
            upd_fields.pop("reseller_price", None)
        plans.update_one({"_id": pl["_id"]}, {"$set": upd_fields})
        changed += 1
    await state.clear()
    await m.answer(
        f"✅ <b>PanelStore Markup Updated</b>\n\nCustomer Markup: <b>{customer_pct:.1f}%</b>\nReseller Markup: <b>{reseller_pct:.1f}%</b>\nPlans refreshed: <b>{changed}</b>",
        reply_markup=admin_home(), parse_mode="HTML"
    )


# ================= PAYMENT MANAGEMENT SUBMENU =================

@router.callback_query(F.data.startswith("adm_pay:"))
async def adm_pay_submenu(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    sub = c.data.split(":", 1)[1]
    from app.famgateway import get_base_url, get_webhook_url, get_api_key, configured as fam_configured

    if sub == "fam_settings":
        key = get_api_key()
        masked = (key[:4] + "••••" + key[-4:]) if len(key) >= 8 else ("Configured" if key else "❌ Missing")
        enabled = bool(get_setting("famgateway_enabled", True))
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔑 Set/Change API Key", callback_data="adm_pay_set:api_key", style="primary")],
            [InlineKeyboardButton(text="🌐 Set Base URL", callback_data="adm_pay_set:base_url", style="primary")],
            [InlineKeyboardButton(text="🔗 Set Webhook URL", callback_data="adm_pay_set:webhook_url", style="primary")],
            [InlineKeyboardButton(
                text="🔴 Turn OFF FamGateway" if enabled else "🟢 Turn ON FamGateway",
                callback_data="adm_pay_set:toggle",
                style="danger" if enabled else "success"
            )],
            [InlineKeyboardButton(text="⬅️ Back to Payments", callback_data="adm_payments", style="danger")],
        ])
        text = (
            "⚡ <b>FAMGATEWAY SETTINGS</b>\n\n"
            f"Status: <b>{'🟢 ON' if enabled else '🔴 OFF'}</b>\n"
            f"API Key: <code>{escape(masked)}</code>\n"
            f"Base URL: <code>{escape(get_base_url())}</code>\n"
            f"Webhook URL: <code>{escape(get_webhook_url() or 'Not set')}</code>\n\n"
            "Select a setting to update:"
        )
        await c.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        return await c.answer()

    if sub == "pending":
        rows = list(payments.find({"status": "pending_review"}).sort("created_at", -1).limit(20))
        reseller_rows = list(reseller_payments.find({"status": "pending_review"}).sort("created_at", -1).limit(20))
        fam_orders = list(payments.find({"famgateway_order_id": {"$exists": True, "$ne": ""}, "status": {"$in": ["created", "pending", "awaiting_payment"]}}).sort("created_at", -1).limit(15))
        fam_reseller = list(reseller_payments.find({"famgateway_order_id": {"$exists": True, "$ne": ""}, "status": {"$in": ["created", "pending", "awaiting_payment"]}}).sort("created_at", -1).limit(15))

        lines = [
            "⏳ <b>PENDING PAYMENTS</b>",
            "",
            f"Manual / Binance Reviews: <b>{len(rows) + len(reseller_rows)}</b>",
            f"Awaiting FamGateway Verification: <b>{len(fam_orders) + len(fam_reseller)}</b>",
        ]
        if fam_orders or fam_reseller:
            lines.append("")
            lines.append("<b>Active FamGateway Sessions:</b>")
            for fo in fam_orders[:8]:
                lines.append(f"• Order <code>{fo.get('order_id','-')}</code> — ₹{float(fo.get('famgateway_payable_amount',0) or 0):.2f} (<code>{fo.get('famgateway_order_id')}</code>)")
            for fr in fam_reseller[:8]:
                kind = "Upgrade" if (fr.get("upgrade_id") or fr.get("kind") == "upgrade") else "Top-up"
                ident = fr.get("upgrade_id") or fr.get("topup_id") or "-"
                lines.append(f"• {kind} <code>{ident}</code> — User <code>{fr.get('telegram_id','-')}</code> — ₹{float(fr.get('famgateway_payable_amount', fr.get('amount',0)) or 0):.2f}")

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Verify All Pending FamGateway Now", callback_data="adm_pay:verify_all", style="success")],
            [InlineKeyboardButton(text="⬅️ Back to Payments", callback_data="adm_payments", style="danger")],
        ])
        await c.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")

        for p in rows:
            cap = f"🧾 Order: <code>{p.get('order_id','-')}</code>\nAmount: ₹{float(p.get('amount',0) or 0):.2f}\nUTR: {escape(str(p.get('utr','-')))}"
            if p.get("photo_id"):
                await c.message.answer_photo(p["photo_id"], caption=cap, reply_markup=review(p["order_id"]), parse_mode="HTML")
            else:
                await c.message.answer(cap, reply_markup=review(p["order_id"]), parse_mode="HTML")
        for r in reseller_rows:
            kind = r.get("kind", "topup")
            identifier = r.get("upgrade_id") or r.get("topup_id")
            cap = f"💎 {kind.upper()}\nUser: <code>{r.get('telegram_id','-')}</code>\nAmount: ₹{float(r.get('amount',0) or 0):.2f}\nID: <code>{identifier}</code>"
            markup = review(identifier, "reseller" if kind == "upgrade" else "wallet")
            if r.get("photo_id"):
                await c.message.answer_photo(r["photo_id"], caption=cap, reply_markup=markup, parse_mode="HTML")
            else:
                await c.message.answer(cap, reply_markup=markup, parse_mode="HTML")
        return await c.answer()

    if sub == "transactions":
        p_rows = list(payments.find().sort("updated_at", -1).limit(15))
        r_rows = list(reseller_payments.find().sort("updated_at", -1).limit(15))
        lines = ["🧾 <b>RECENT PAYMENT TRANSACTIONS</b>", ""]
        if not p_rows and not r_rows:
            lines.append("No payment transactions recorded yet.")
        else:
            if p_rows:
                lines.append("<b>Service Order Payments:</b>")
                for p in p_rows[:12]:
                    amt = float(p.get("famgateway_payable_amount", p.get("amount", 0)) or 0)
                    utr = p.get("utr") or p.get("transaction_id") or "-"
                    lines.append(f"• <code>{p.get('order_id','-')}</code> • ₹{amt:.2f} • <b>{p.get('status','-')}</b> • UTR: <code>{escape(str(utr))}</code>")
                lines.append("")
            if r_rows:
                lines.append("<b>Wallet Top-ups & Reseller Upgrades:</b>")
                for r in r_rows[:12]:
                    ident = r.get("upgrade_id") or r.get("topup_id") or "-"
                    kind = "Upgrade" if (r.get("upgrade_id") or r.get("kind") == "upgrade") else "Top-up"
                    amt = float(r.get("amount", 0) or 0)
                    lines.append(f"• {kind} <code>{ident}</code> • User <code>{r.get('telegram_id','-')}</code> • ₹{amt:.2f} • <b>{r.get('status','-')}</b>")
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Back to Payments", callback_data="adm_payments", style="danger")],
        ])
        await c.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")
        return await c.answer()

    if sub in ("status", "verify_all"):
        verify_note = ""
        if sub == "verify_all":
            await c.answer("Checking pending payments with FamGateway...")
            stats = await verify_pending_famgateway_payments(c.bot, lookback_hours=168)
            verify_note = (
                f"\n\n✅ <b>Verification Check Complete:</b>\n"
                f"• Checked: <b>{stats['checked']}</b>\n"
                f"• Newly Confirmed & Credited: <b>{stats['confirmed']}</b>\n"
                f"• Expired: <b>{stats['expired']}</b>"
            )
        paid_orders = payments.count_documents({"status": {"$in": ["paid", "completed", "approved"]}})
        paid_topups = reseller_payments.count_documents({"topup_id": {"$exists": True}, "status": {"$in": ["paid", "completed", "approved"]}})
        paid_upgrades = reseller_payments.count_documents({"$or": [{"upgrade_id": {"$exists": True}}, {"kind": "upgrade"}], "status": {"$in": ["paid", "completed", "approved"]}})
        pending_count = (
            payments.count_documents({"famgateway_order_id": {"$exists": True, "$ne": ""}, "status": {"$in": ["created", "pending", "awaiting_payment"]}})
            + reseller_payments.count_documents({"famgateway_order_id": {"$exists": True, "$ne": ""}, "status": {"$in": ["created", "pending", "awaiting_payment"]}})
        )
        text = (
            "✅ <b>PAYMENT VERIFICATION STATUS</b>\n\n"
            f"⚡ FamGateway Configured: <b>{'Yes (🟢 Active)' if fam_configured() else 'No (🔴 Missing API Key)'}</b>\n"
            f"🔁 Background Auto-Verifier: <b>🟢 Running (Every 15s + Startup 7d Catch-up)</b>\n"
            f"🌐 Base URL: <code>{escape(get_base_url())}</code>\n"
            f"🔗 Webhook URL: <code>{escape(get_webhook_url() or 'Polling Mode Active')}</code>\n\n"
            f"📦 Verified Order Payments: <b>{paid_orders}</b>\n"
            f"💰 Verified Wallet Top-ups: <b>{paid_topups}</b>\n"
            f"💎 Verified Reseller Upgrades: <b>{paid_upgrades}</b>\n"
            f"⏳ Currently Awaiting Payment: <b>{pending_count}</b>"
            f"{verify_note}"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Run Verification Check Now", callback_data="adm_pay:verify_all", style="success")],
            [InlineKeyboardButton(text="⚡ FamGateway Settings", callback_data="adm_pay:fam_settings", style="primary")],
            [InlineKeyboardButton(text="⬅️ Back to Payments", callback_data="adm_payments", style="danger")],
        ])
        await c.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        if sub != "verify_all":
            await c.answer()
        return


@router.callback_query(F.data.startswith("adm_pay_set:"))
async def adm_pay_set_start(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    field = c.data.split(":", 1)[1]
    if field == "toggle":
        curr = bool(get_setting("famgateway_enabled", True))
        set_setting("famgateway_enabled", not curr)
        await c.answer(f"FamGateway is now {'OFF' if curr else 'ON'}.", show_alert=True)
        c.data = "adm_pay:fam_settings"
        return await adm_pay_submenu(c, state)

    await state.set_state(AdminFamSetup.value)
    await state.update_data(fam_field=field)
    prompts = {
        "api_key": "🔑 Send your <b>FamGateway API Key</b> in the next message.\nYour message will be deleted automatically after saving.",
        "base_url": "🌐 Send the <b>FamGateway Base URL</b> (e.g. <code>https://famgateway.in</code>):",
        "webhook_url": "🔗 Send the <b>FamGateway Webhook URL</b> (e.g. <code>https://happykeys.shop/webhooks/famgateway</code>):",
    }
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pay:fam_settings", style="danger")],
    ])
    await c.message.edit_text(prompts.get(field, "Send the new value:"), reply_markup=kb, parse_mode="HTML")
    await c.answer()


@router.message(AdminFamSetup.value)
async def adm_pay_set_save(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    data = await state.get_data()
    field = data.get("fam_field")
    val = (m.text or "").strip()
    if field == "api_key":
        if len(val) < 8:
            return await m.answer("Please enter a valid FamGateway API key (at least 8 characters).")
        set_setting("famgateway_api_key", val)
        set_setting("famgateway_enabled", True)
        try:
            await m.delete()
        except Exception:
            pass
        msg = "✅ FamGateway API key saved and automatic verification enabled."
    elif field == "base_url":
        if not val.startswith(("http://", "https://")):
            return await m.answer("Please send a valid URL starting with https://")
        set_setting("famgateway_base_url", val.rstrip("/"))
        msg = "✅ FamGateway Base URL updated."
    elif field == "webhook_url":
        if not val.startswith("https://") or "/webhooks/famgateway" not in val:
            return await m.answer("Webhook URL must start with https:// and end with /webhooks/famgateway")
        set_setting("famgateway_webhook_url", val)
        msg = "✅ FamGateway Webhook URL updated."
    else:
        await state.clear()
        return await m.answer("Invalid setting session.")

    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚡ Back to FamGateway Settings", callback_data="adm_pay:fam_settings", style="primary")],
        [InlineKeyboardButton(text="⬅️ Admin Home", callback_data="admin_home", style="danger")],
    ])
    await m.answer(msg, reply_markup=kb, parse_mode="HTML")


# ================= WALLET MANAGEMENT SUBMENU =================

def _resolve_user_input(raw_text: str):
    """Find a user in `users` (or linked `web_users`) by numeric Telegram ID or @username."""
    raw = (raw_text or "").strip()
    if not raw:
        return None
    if raw.lstrip("-").isdigit():
        tid = int(raw)
        u = users.find_one({"telegram_id": tid})
        if not u:
            wu = web_users.find_one({"telegram_id": tid})
            if wu:
                users.update_one(
                    {"telegram_id": tid},
                    {"$setOnInsert": {"telegram_id": tid, "username": wu.get("username", ""), "balance": float(wu.get("balance", 0) or 0), "reseller": bool(wu.get("reseller", False)), "created_at": now()}, "$set": {"updated_at": now()}},
                    upsert=True,
                )
                u = users.find_one({"telegram_id": tid})
        return u
    uname = raw.lstrip("@").strip()
    rx = {"$regex": f"^{__import__('re').escape(uname)}$", "$options": "i"}
    u = users.find_one({"username": rx})
    if not u:
        wu = web_users.find_one({"username": rx, "telegram_id": {"$exists": True, "$ne": None}})
        if wu:
            u = users.find_one({"telegram_id": wu["telegram_id"]})
    return u


def _user_selection_kb(action_prefix: str, back_cb: str = "adm_wallet", only_positive_balance: bool = False):
    query = {"balance": {"$gt": 0}} if only_positive_balance else {}
    rows = list(users.find(query).sort([("balance", -1), ("updated_at", -1)]).limit(16))
    if not rows and only_positive_balance:
        rows = list(users.find({}).sort("updated_at", -1).limit(16))
    kb = []
    for i in range(0, len(rows), 2):
        batch = rows[i:i + 2]
        row = []
        for u in batch:
            tid = u.get("telegram_id")
            uname = f"@{u['username']}" if u.get("username") else (u.get("first_name") or str(tid))
            bal = float(u.get("balance", 0) or 0)
            label = f"{uname[:14]} (₹{bal:.0f})"
            row.append(InlineKeyboardButton(text=label, callback_data=f"{action_prefix}:{tid}", style="primary"))
        kb.append(row)
    kb.append([InlineKeyboardButton(text="⬅️ Back", callback_data=back_cb, style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=kb)


@router.callback_query(F.data == "adm_wallet")
async def adm_wallet_home(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    funded_users = users.count_documents({"balance": {"$gt": 0}})
    total_balance = sum(float(x.get("balance", 0) or 0) for x in users.find({"balance": {"$gt": 0}}, {"balance": 1}))
    tx_count = wallet_transactions.count_documents({})
    text = (
        "💰 <b>WALLET MANAGEMENT</b>\n\n"
        f"👥 Users with Balance > ₹0: <b>{funded_users}</b>\n"
        f"💳 Total User Wallet Balance: <b>₹{total_balance:.2f}</b>\n"
        f"📜 Total Wallet Transactions: <b>{tx_count}</b>\n\n"
        "Select an action below:"
    )
    await c.message.edit_text(text, reply_markup=admin_wallet_menu(), parse_mode="HTML")
    await c.answer()


@router.callback_query(F.data.startswith("adm_wallet:"))
async def adm_wallet_action(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    action = c.data.split(":", 1)[1]

    if action in ("add", "deduct", "view"):
        titles = {
            "add": "➕ <b>ADD BALANCE — SELECT USER</b>",
            "deduct": "➖ <b>DEDUCT BALANCE — SELECT USER</b>",
            "view": "👁️ <b>VIEW USER BALANCE — SELECT USER</b>",
        }
        await state.set_state(AdminWalletManage.user_select)
        await state.update_data(wallet_action=action)
        kb = _user_selection_kb(f"adm_w_user:{action}", back_cb="adm_wallet", only_positive_balance=(action == "deduct"))
        await c.message.edit_text(
            f"{titles[action]}\n\n"
            "Tap a user button below, or send the user's <b>Telegram ID</b> or <b>@username</b>:",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return await c.answer()

    if action.startswith("tx"):
        flt = action.split("_", 1)[1] if "_" in action else "all"
        q = {}
        if flt == "admin":
            q["type"] = {"$in": ["admin_add", "admin_deduct", "admin_credit", "admin_debit"]}
        elif flt == "topup":
            q["type"] = "topup"
        elif flt == "purchase":
            q["type"] = {"$in": ["purchase", "api_purchase", "purchase_refund"]}

        tx_rows = list(wallet_transactions.find(q).sort("created_at", -1).limit(20))
        lines = ["📜 <b>WALLET TRANSACTIONS</b>", ""]
        if not tx_rows:
            lines.append("No matching wallet transactions found.")
        else:
            for tx in tx_rows:
                amt = float(tx.get("amount", 0) or 0)
                sign = "+" if amt >= 0 else "-"
                tid = tx.get("telegram_id", "-")
                ttype = str(tx.get("type", "tx")).replace("_", " ").title()
                adm = f" • Admin <code>{tx['admin_id']}</code>" if tx.get("admin_id") else ""
                dt = tx.get("created_at")
                stamp = dt.strftime("%d/%m %H:%M") if hasattr(dt, "strftime") else "-"
                lines.append(f"• <b>{sign}₹{abs(amt):.2f}</b> • {escape(ttype)} • User <code>{tid}</code>{adm} ({stamp})")

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="All", callback_data="adm_wallet:tx", style="primary"),
             InlineKeyboardButton(text="Admin Ops", callback_data="adm_wallet:tx_admin", style="primary"),
             InlineKeyboardButton(text="Top-ups", callback_data="adm_wallet:tx_topup", style="primary"),
             InlineKeyboardButton(text="Orders", callback_data="adm_wallet:tx_purchase", style="primary")],
            [InlineKeyboardButton(text="⬅️ Back to Wallet Management", callback_data="adm_wallet", style="danger")],
        ])
        await c.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")
        return await c.answer()


async def _render_wallet_user_action(target_msg, state: FSMContext, action: str, user_doc: dict, is_callback: bool = False):
    tid = int(user_doc["telegram_id"])
    bal = sync_user_wallet(tid)
    uname = f"@{user_doc.get('username')}" if user_doc.get("username") else "-"
    fname = escape(str(user_doc.get("first_name") or "User"))
    res_status = "🟢 Active Reseller" if user_doc.get("reseller") else "⚪ Customer"

    if action == "view":
        await state.clear()
        txs = list(wallet_transactions.find({"telegram_id": tid}).sort("created_at", -1).limit(10))
        tx_lines = []
        for tx in txs:
            amt = float(tx.get("amount", 0) or 0)
            sign = "+" if amt >= 0 else "-"
            ttype = str(tx.get("type", "tx")).replace("_", " ").title()
            dt = tx.get("created_at")
            stamp = dt.strftime("%d/%m/%Y %H:%M") if hasattr(dt, "strftime") else "-"
            tx_lines.append(f"• {sign}₹{abs(amt):.2f} — {escape(ttype)} ({stamp})")

        text = (
            "👁️ <b>USER WALLET DETAILS</b>\n\n"
            f"👤 Name: <b>{fname}</b> ({escape(uname)})\n"
            f"🆔 Telegram ID: <code>{tid}</code>\n"
            f"🏷️ Role: <b>{res_status}</b>\n"
            f"💰 Current Balance: <b>₹{bal:.2f}</b>\n\n"
            "<b>Recent Wallet Transactions:</b>\n"
            + ("\n".join(tx_lines) if tx_lines else "No wallet transactions yet.")
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➕ Add Balance", callback_data=f"adm_w_user:add:{tid}", style="success"),
             InlineKeyboardButton(text="➖ Deduct Balance", callback_data=f"adm_w_user:deduct:{tid}", style="danger")],
            [InlineKeyboardButton(text="🔍 Select Another User", callback_data="adm_wallet:view", style="primary")],
            [InlineKeyboardButton(text="⬅️ Back to Wallet Management", callback_data="adm_wallet", style="danger")],
        ])
        if is_callback:
            await target_msg.edit_text(text, reply_markup=kb, parse_mode="HTML")
        else:
            await target_msg.answer(text, reply_markup=kb, parse_mode="HTML")
        return

    if action == "deduct" and bal <= 0:
        await state.clear()
        text = (
            "⚠️ <b>CANNOT DEDUCT BALANCE</b>\n\n"
            f"👤 User: <b>{fname}</b> (<code>{tid}</code>)\n"
            f"💰 Current Balance: <b>₹{bal:.2f}</b>\n\n"
            "This user already has ₹0.00 balance. Negative wallet balances are not allowed."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➕ Add Balance Instead", callback_data=f"adm_w_user:add:{tid}", style="success")],
            [InlineKeyboardButton(text="⬅️ Back to Wallet Management", callback_data="adm_wallet", style="danger")],
        ])
        if is_callback:
            await target_msg.edit_text(text, reply_markup=kb, parse_mode="HTML")
        else:
            await target_msg.answer(text, reply_markup=kb, parse_mode="HTML")
        return

    await state.set_state(AdminWalletManage.amount)
    await state.update_data(wallet_action=action, target_telegram_id=tid)
    preset_vals = [100, 200, 500, 1000]
    if action == "deduct":
        preset_vals = [v for v in preset_vals if v <= bal]
        if bal > 0 and int(bal) not in preset_vals:
            preset_vals.append(round(bal, 2))
    preset_row = [
        InlineKeyboardButton(text=f"₹{v:g}", callback_data=f"adm_w_amt:{v}")
        for v in preset_vals[:4]
    ]
    rows = []
    if preset_row:
        rows.append(preset_row)
    rows.append([
        InlineKeyboardButton(text="⬅️ Back", callback_data=f"adm_wallet:{action}", style="primary"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="adm_wallet", style="danger"),
    ])
    title = "➕ <b>ADD BALANCE</b>" if action == "add" else "➖ <b>DEDUCT BALANCE</b>"
    text = (
        f"{title}\n\n"
        f"👤 User: <b>{fname}</b> ({escape(uname)})\n"
        f"🆔 Telegram ID: <code>{tid}</code>\n"
        f"💰 Current Balance: <b>₹{bal:.2f}</b>\n\n"
        f"Enter the amount in INR to <b>{'add to' if action == 'add' else 'deduct from'}</b> this user's wallet (or tap a quick amount below):"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    if is_callback:
        await target_msg.edit_text(text, reply_markup=kb, parse_mode="HTML")
    else:
        await target_msg.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("adm_w_user:"))
async def adm_wallet_user_cb(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    _, action, tid_str = c.data.split(":", 2)
    u = _resolve_user_input(tid_str)
    if not u:
        return await c.answer("User not found.", show_alert=True)
    await _render_wallet_user_action(c.message, state, action, u, is_callback=True)
    await c.answer()


@router.message(AdminWalletManage.user_select)
async def adm_wallet_user_msg(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    data = await state.get_data()
    action = data.get("wallet_action", "view")
    raw = (m.text or "").strip()
    u = _resolve_user_input(raw)
    if not u and raw.isdigit():
        tid = int(raw)
        users.update_one(
            {"telegram_id": tid},
            {"$setOnInsert": {"telegram_id": tid, "username": "", "first_name": f"User {tid}", "balance": 0.0, "reseller": False, "created_at": now()}, "$set": {"updated_at": now()}},
            upsert=True,
        )
        u = users.find_one({"telegram_id": tid})
    if not u:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="adm_wallet", style="danger")]])
        return await m.answer("❌ User not found. Send a valid numeric Telegram ID or @username.", reply_markup=kb)
    await _render_wallet_user_action(m, state, action, u, is_callback=False)


async def _prompt_wallet_confirmation(target_msg, state: FSMContext, amount: float, is_callback: bool = False):
    data = await state.get_data()
    action = data.get("wallet_action")
    tid = data.get("target_telegram_id")
    if action not in ("add", "deduct") or not tid:
        await state.clear()
        return
    u = users.find_one({"telegram_id": int(tid)}) or {"telegram_id": int(tid), "balance": 0.0}
    curr_bal = round(float(u.get("balance", 0) or 0), 2)
    amount = round(float(amount), 2)
    if amount <= 0 or amount > 1000000:
        err = "❌ Invalid amount. Please enter a positive amount between ₹0.01 and ₹1,000,000."
        if is_callback:
            return
        return await target_msg.answer(err)
    if action == "deduct" and amount > curr_bal:
        err = (
            f"❌ <b>Insufficient User Balance</b>\n\n"
            f"User <code>{tid}</code> currently has <b>₹{curr_bal:.2f}</b>.\n"
            f"Cannot deduct <b>₹{amount:.2f}</b> because negative wallet balances are not allowed.\n\n"
            f"Please enter an amount up to <b>₹{curr_bal:.2f}</b>:"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Cancel", callback_data="adm_wallet", style="danger")]])
        if is_callback:
            await target_msg.edit_text(err, reply_markup=kb, parse_mode="HTML")
        else:
            await target_msg.answer(err, reply_markup=kb, parse_mode="HTML")
        return

    new_bal = round(curr_bal + amount if action == "add" else curr_bal - amount, 2)
    op_token = uuid.uuid4().hex[:10]
    await state.set_state(AdminWalletManage.confirm)
    await state.update_data(wallet_amount=amount, wallet_op_token=op_token)

    fname = escape(str(u.get("first_name") or "User"))
    uname = f"@{u.get('username')}" if u.get("username") else "-"
    verb = "ADD BALANCE" if action == "add" else "DEDUCT BALANCE"
    sign = "+" if action == "add" else "-"
    btn_style = "success" if action == "add" else "danger"

    text = (
        f"⚠️ <b>CONFIRM {verb}</b>\n\n"
        f"👤 User: <b>{fname}</b> ({escape(uname)})\n"
        f"🆔 Telegram ID: <code>{tid}</code>\n"
        f"💰 Current Balance: <b>₹{curr_bal:.2f}</b>\n"
        f"🔄 Change: <b>{sign}₹{amount:.2f}</b>\n"
        f"💳 New Balance After Confirm: <b>₹{new_bal:.2f}</b>\n\n"
        "Please confirm this wallet operation:"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Confirm ({sign}₹{amount:.2f})", callback_data=f"adm_w_confirm:{op_token}", style=btn_style)],
        [InlineKeyboardButton(text="⬅️ Change User / Back", callback_data=f"adm_wallet:{action}", style="primary"),
         InlineKeyboardButton(text="❌ Cancel", callback_data="adm_wallet", style="danger")],
    ])
    if is_callback:
        await target_msg.edit_text(text, reply_markup=kb, parse_mode="HTML")
    else:
        await target_msg.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("adm_w_amt:"))
async def adm_wallet_preset_amount(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    try:
        amt = float(c.data.split(":", 1)[1])
    except ValueError:
        return await c.answer("Invalid amount.", show_alert=True)
    await _prompt_wallet_confirmation(c.message, state, amt, is_callback=True)
    await c.answer()


@router.message(AdminWalletManage.amount)
async def adm_wallet_amount_msg(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    try:
        amt = float((m.text or "").strip())
    except ValueError:
        return await m.answer("❌ Please send a valid numeric amount in INR (e.g. 250).")
    await _prompt_wallet_confirmation(m, state, amt, is_callback=False)


@router.callback_query(F.data.startswith("adm_w_confirm:"))
async def adm_wallet_confirm_exec(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    token = c.data.split(":", 1)[1]
    data = await state.get_data()
    if not data or data.get("wallet_op_token") != token:
        return await c.answer("This operation was already processed or expired.", show_alert=True)

    # Clear state immediately to prevent duplicate execution on double-tap
    await state.clear()

    action = data.get("wallet_action")
    tid = int(data.get("target_telegram_id"))
    amount = round(float(data.get("wallet_amount", 0) or 0), 2)
    u_before = users.find_one({"telegram_id": tid}) or {}
    bal_before = round(float(u_before.get("balance", 0) or 0), 2)

    if action == "add":
        users.update_one(
            {"telegram_id": tid},
            {"$inc": {"balance": amount}, "$set": {"updated_at": now()}, "$setOnInsert": {"created_at": now(), "reseller": False}},
            upsert=True,
        )
        tx_type = "admin_add"
        delta = amount
    elif action == "deduct":
        r = users.update_one(
            {"telegram_id": tid, "balance": {"$gte": amount}},
            {"$inc": {"balance": -amount}, "$set": {"updated_at": now()}},
        )
        if not r.modified_count:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back to Wallet Management", callback_data="adm_wallet", style="danger")]])
            await c.message.edit_text(
                f"❌ <b>Deduction Failed</b>\n\nUser <code>{tid}</code> no longer has sufficient balance (current: ₹{bal_before:.2f}). Negative balance prevented.",
                reply_markup=kb, parse_mode="HTML"
            )
            return await c.answer("Insufficient user balance.", show_alert=True)
        tx_type = "admin_deduct"
        delta = -amount
    else:
        return await c.answer("Invalid wallet operation.", show_alert=True)

    bal_after = sync_user_wallet(tid)
    stamp = now()
    wu = web_users.find_one({"telegram_id": tid})
    wallet_transactions.insert_one({
        "telegram_id": tid,
        "web_user_id": wu["_id"] if wu else None,
        "admin_id": c.from_user.id,
        "type": tx_type,
        "amount": delta,
        "balance_before": bal_before,
        "balance_after": bal_after,
        "source": "bot_admin",
        "created_at": stamp,
    })
    admin_logs.insert_one({
        "action": tx_type,
        "admin_id": c.from_user.id,
        "telegram_id": tid,
        "amount": amount,
        "balance_before": bal_before,
        "balance_after": bal_after,
        "created_at": stamp,
    })
    admin_audit_logs.insert_one({
        "action": tx_type,
        "admin_id": c.from_user.id,
        "telegram_id": tid,
        "user_id": wu["_id"] if wu else None,
        "amount": amount,
        "balance_before": bal_before,
        "balance_after": bal_after,
        "created_at": stamp,
    })

    # Notify user on Telegram and website
    user_notice = (
        f"💰 <b>Wallet Credited by Admin</b>\n\nAdded: <b>+₹{amount:.2f}</b>\nNew Balance: <b>₹{bal_after:.2f}</b>"
        if action == "add" else
        f"💳 <b>Wallet Balance Updated by Admin</b>\n\nDeducted: <b>-₹{amount:.2f}</b>\nNew Balance: <b>₹{bal_after:.2f}</b>"
    )
    try:
        await c.bot.send_message(tid, user_notice, parse_mode="HTML")
    except Exception:
        pass
    notify_website(
        tid,
        "Wallet credited by admin" if action == "add" else "Wallet balance deducted",
        f"{'+' if action == 'add' else '-'}₹{amount:.2f} adjusted by admin. New balance: ₹{bal_after:.2f}.",
        "payment",
        f"admin_wallet:{token}",
    )
    await log_event(
        c.bot,
        "Admin wallet credit" if action == "add" else "Admin wallet deduction",
        f"👮 Admin: <code>{c.from_user.id}</code>\n👤 User: <code>{tid}</code>\n💰 Amount: {'+' if action == 'add' else '-'}₹{amount:.2f}\n💳 New Balance: ₹{bal_after:.2f}",
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👁️ View User Balance", callback_data=f"adm_w_user:view:{tid}", style="primary")],
        [InlineKeyboardButton(text="💰 Wallet Management", callback_data="adm_wallet", style="success")],
        [InlineKeyboardButton(text="⬅️ Admin Home", callback_data="admin_home", style="danger")],
    ])
    await c.message.edit_text(
        f"✅ <b>WALLET UPDATED SUCCESSFULLY</b>\n\n"
        f"👤 User: <code>{tid}</code>\n"
        f"🔄 Operation: <b>{'Add Balance' if action == 'add' else 'Deduct Balance'}</b>\n"
        f"💵 Amount: <b>{'+' if action == 'add' else '-'}₹{amount:.2f}</b>\n"
        f"💰 Previous Balance: ₹{bal_before:.2f}\n"
        f"💳 Updated Balance: <b>₹{bal_after:.2f}</b>",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await c.answer("Wallet balance updated!")


# ================= PRICING MANAGEMENT SUBMENU =================

@router.callback_query(F.data == "adm_pricing")
async def adm_pricing_home(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    global_count = plans.count_documents({"$or": [{"global_price_enabled": True}, {"custom_price_enabled": True}]})
    personal_count = plan_price_overrides.count_documents({"active": {"$ne": False}})
    text = (
        "🏷️ <b>PRICING MANAGEMENT</b>\n\n"
        f"🌐 Active Global Price Plans: <b>{global_count}</b>\n"
        f"👤 Active Personal User Prices: <b>{personal_count}</b>\n\n"
        "<b>Pricing Priority Order:</b>\n"
        "1️⃣ User-specific Personal Custom Price\n"
        "2️⃣ Global Price\n"
        "3️⃣ Original / Default Product Price\n\n"
        "<i>Global price updates never overwrite any user's personal custom price.</i>"
    )
    await c.message.edit_text(text, reply_markup=admin_pricing_menu(), parse_mode="HTML")
    await c.answer()


@router.callback_query(F.data.startswith("adm_pricing:"))
async def adm_pricing_action(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    sub = c.data.split(":", 1)[1]

    if sub == "global":
        prods = list(products.find({"active": True}).sort("name", 1).limit(50))
        if not prods:
            prods = list(products.find({}).sort("created_at", -1).limit(50))
        kb = []
        for i in range(0, len(prods), 2):
            batch = prods[i:i + 2]
            kb.append([
                InlineKeyboardButton(
                    text=f"{p.get('emoji','📦')} {str(p.get('name','Product'))[:20]}".strip(),
                    callback_data=f"adm_p_gprod:{p['_id']}",
                    style="primary",
                )
                for p in batch
            ])
        kb.append([InlineKeyboardButton(text="⬅️ Back to Pricing Management", callback_data="adm_pricing", style="danger")])
        await c.message.edit_text(
            "🌐 <b>GLOBAL PRICING — SELECT PRODUCT</b>\n\n"
            "Choose a product below to view or set its Global Price for all users without a personal custom price:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),
            parse_mode="HTML",
        )
        return await c.answer()

    if sub == "personal":
        await state.set_state(AdminPricingManage.user_select)
        await state.update_data(pricing_mode="personal")
        kb = _user_selection_kb("adm_p_u", back_cb="adm_pricing", only_positive_balance=False)
        await c.message.edit_text(
            "👤 <b>PERSONAL CUSTOM PRICING — SELECT USER</b>\n\n"
            "Tap a user below, or send the user's <b>Telegram ID</b> or <b>@username</b>:",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return await c.answer()

    if sub == "reset":
        overrides = list(plan_price_overrides.find({"active": {"$ne": False}}).sort("updated_at", -1).limit(30))
        kb = []
        for ov in overrides:
            tid = ov.get("telegram_id")
            pl = plans.find_one({"_id": ov.get("plan_id")}) or {}
            prod = products.find_one({"_id": ov.get("product_id") or pl.get("product_id")}) or {}
            p_name = str(prod.get("name") or "Product")[:14]
            dur = str(pl.get("duration") or "Plan")[:10]
            price_val = float(ov.get("price", ov.get("custom_price", 0)) or 0)
            kb.append([InlineKeyboardButton(
                text=f"🗑️ User {tid} • {p_name} ({dur}) ₹{price_val:.0f}",
                callback_data=f"adm_p_rask:{ov['_id']}",
                style="danger",
            )])
        kb.append([InlineKeyboardButton(text="⬅️ Back to Pricing Management", callback_data="adm_pricing", style="primary")])
        text = (
            "♻️ <b>RESET PERSONAL CUSTOM PRICE</b>\n\n"
            + ("Select a user's personal custom price override below to reset it back to the Global Pricing system:"
               if overrides else "No active personal custom prices exist right now.")
        )
        await c.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
        return await c.answer()

    if sub == "view":
        g_plans = list(plans.find({"$or": [{"global_price_enabled": True}, {"custom_price_enabled": True}]}).limit(25))
        p_overrides = list(plan_price_overrides.find({"active": {"$ne": False}}).sort("updated_at", -1).limit(25))
        lines = ["📊 <b>PRICING OVERVIEW</b>", ""]
        lines.append(f"<b>1. Active Global Prices ({len(g_plans)}):</b>")
        if not g_plans:
            lines.append("• None set (using original/default plan prices)")
        else:
            for pl in g_plans:
                prod = products.find_one({"_id": pl.get("product_id")}) or {}
                gp = float(pl.get("global_price", pl.get("custom_price", pl.get("normal_price", 0))) or 0)
                orig = float(pl.get("original_normal_price", pl.get("normal_price", gp)) or 0)
                lines.append(f"• <b>{escape(str(prod.get('name','Product')))}</b> ({escape(str(pl.get('duration','Plan')))}) — Global: <b>₹{gp:.2f}</b> (Orig: ₹{orig:.2f})")

        lines.append("")
        lines.append(f"<b>2. Personal Custom Prices ({len(p_overrides)}):</b>")
        if not p_overrides:
            lines.append("• None set")
        else:
            for ov in p_overrides:
                tid = ov.get("telegram_id")
                pl = plans.find_one({"_id": ov.get("plan_id")}) or {}
                prod = products.find_one({"_id": ov.get("product_id") or pl.get("product_id")}) or {}
                up = float(ov.get("price", ov.get("custom_price", 0)) or 0)
                gp = resolve_plan_price(pl, telegram_id=None, reseller=False)
                lines.append(
                    f"• User <code>{tid}</code> — <b>{escape(str(prod.get('name','Product')))}</b> ({escape(str(pl.get('duration','Plan')))}) "
                    f"→ Personal: <b>₹{up:.2f}</b> (Global/Default: ₹{gp:.2f})"
                )

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🌐 Set Global Price", callback_data="adm_pricing:global", style="primary"),
             InlineKeyboardButton(text="👤 Set Personal Price", callback_data="adm_pricing:personal", style="success")],
            [InlineKeyboardButton(text="♻️ Reset Personal Price", callback_data="adm_pricing:reset", style="danger")],
            [InlineKeyboardButton(text="⬅️ Back to Pricing Management", callback_data="adm_pricing", style="danger")],
        ])
        await c.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")
        return await c.answer()


@router.callback_query(F.data.startswith("adm_p_gprod:"))
async def adm_pricing_global_product(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    pid_str = c.data.split(":", 1)[1]
    try:
        prod = products.find_one({"_id": ObjectId(pid_str)})
    except Exception:
        prod = None
    if not prod:
        return await c.answer("Product not found.", show_alert=True)
    pl_rows = list(plans.find({"product_id": prod["_id"], "active": True}).sort("sort", 1))
    if not pl_rows:
        pl_rows = list(plans.find({"product_id": prod["_id"]}).sort("sort", 1))
    kb = []
    for pl in pl_rows:
        orig = float(pl.get("original_normal_price", pl.get("normal_price", pl.get("price", 0))) or 0)
        if pl.get("global_price_enabled") and pl.get("global_price") is not None:
            g_label = f"🌐 ₹{float(pl['global_price']):.2f} (Orig ₹{orig:.0f})"
        elif pl.get("custom_price_enabled") and pl.get("custom_price") is not None:
            g_label = f"🌐 ₹{float(pl['custom_price']):.2f} (Orig ₹{orig:.0f})"
        else:
            g_label = f"Default ₹{orig:.2f}"
        kb.append([InlineKeyboardButton(
            text=f"{pl.get('duration','Plan')} — {g_label}",
            callback_data=f"adm_p_gplan:{pl['_id']}",
            style="primary",
        )])
    kb.append([InlineKeyboardButton(text="⬅️ Back to Products", callback_data="adm_pricing:global", style="danger")])
    await c.message.edit_text(
        f"🌐 <b>GLOBAL PRICING — {escape(str(prod.get('name','Product')))}</b>\n\n"
        "Select a plan below to set or reset its Global Price:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),
        parse_mode="HTML",
    )
    await c.answer()


@router.callback_query(F.data.startswith("adm_p_gplan:"))
async def adm_pricing_global_plan(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    pl_id_str = c.data.split(":", 1)[1]
    try:
        pl = plans.find_one({"_id": ObjectId(pl_id_str)})
    except Exception:
        pl = None
    if not pl:
        return await c.answer("Plan not found.", show_alert=True)
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    orig_norm = float(pl.get("original_normal_price", pl.get("normal_price", pl.get("price", 0))) or 0)
    orig_res = float(pl.get("original_reseller_price", pl.get("reseller_price", orig_norm)) or 0)
    has_global = bool(pl.get("global_price_enabled") or pl.get("custom_price_enabled"))
    curr_global = float(pl.get("global_price", pl.get("custom_price", orig_norm)) or 0) if has_global else None

    await state.set_state(AdminPricingManage.global_price)
    await state.update_data(target_plan_id=str(pl["_id"]), target_product_id=str(prod.get("_id", "")))

    rows = [
        [InlineKeyboardButton(text="💎 Set Fixed Reseller Price", callback_data=f"adm_p_gres:{pl['_id']}", style="success")]
    ]
    if has_global or pl.get("manual_price_fixed"):
        rows.append([InlineKeyboardButton(text="♻️ Reset Plan Price to Default Markup", callback_data=f"adm_p_greset:{pl['_id']}", style="danger")])
    rows.append([
        InlineKeyboardButton(text="⬅️ Back to Plans", callback_data=f"adm_p_gprod:{prod.get('_id','')}", style="primary"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing", style="danger"),
    ])
    await c.message.edit_text(
        f"🌐 <b>SET GLOBAL PRICE</b>\n\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"💵 Original Default Price: <b>₹{orig_norm:.2f}</b> (Reseller: ₹{orig_res:.2f})\n"
        f"🌐 Current Global Price: <b>{'₹' + f'{curr_global:.2f}' if curr_global is not None else 'Not set (using original)'}</b>\n\n"
        "Send the new <b>Global Price in INR</b> for this plan.\n"
        "<i>Note: Users with a Personal Custom Price will keep their personal custom price.</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
    )
    await c.answer()


@router.callback_query(F.data.startswith("adm_p_greset:"))
async def adm_pricing_global_reset(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    pl_id_str = c.data.split(":", 1)[1]
    try:
        pl = plans.find_one({"_id": ObjectId(pl_id_str)})
    except Exception:
        pl = None
    if not pl:
        return await c.answer("Plan not found.", show_alert=True)
    orig_norm = round(float(pl.get("original_normal_price", pl.get("normal_price", pl.get("price", 0))) or 0), 2)
    orig_res = round(float(pl.get("original_reseller_price", pl.get("reseller_price", orig_norm)) or 0), 2)
    plans.update_one(
        {"_id": pl["_id"]},
        {
            "$set": {
                "global_price_enabled": False,
                "custom_price_enabled": False,
                "manual_price_fixed": False,
                "reseller_price_fixed": False,
                "normal_price": orig_norm,
                "price": orig_norm,
                "reseller_price": orig_res,
                "updated_at": now(),
            },
            "$unset": {"global_price": "", "custom_price": ""},
        },
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Back to Product Plans", callback_data=f"adm_p_gprod:{pl.get('product_id')}", style="primary")],
        [InlineKeyboardButton(text="🏷️ Pricing Management", callback_data="adm_pricing", style="success")],
    ])
    await c.message.edit_text(
        f"✅ <b>Global Price Reset</b>\n\nPlan restored to original price: <b>₹{orig_norm:.2f}</b> (Reseller: ₹{orig_res:.2f}).\n"
        "Personal user custom prices remain untouched.",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await c.answer("Global price reset!")


@router.message(AdminPricingManage.global_price)
async def adm_pricing_global_price_msg(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    try:
        price = round(float((m.text or "").strip()), 2)
        if price < 0 or price > 1000000:
            raise ValueError
    except ValueError:
        return await m.answer("❌ Please enter a valid price in INR (0 or greater).")
    data = await state.get_data()
    pl_id_str = data.get("target_plan_id")
    try:
        pl = plans.find_one({"_id": ObjectId(pl_id_str)})
    except Exception:
        pl = None
    if not pl:
        await state.clear()
        return await m.answer("Plan not found.")
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    token = uuid.uuid4().hex[:10]
    await state.set_state(AdminPricingManage.confirm)
    await state.update_data(new_global_price=price, pricing_op_token=token, pricing_mode="global")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Confirm Global Price ₹{price:.2f}", callback_data=f"adm_p_gconfirm:{token}", style="success")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data=f"adm_p_gplan:{pl['_id']}", style="primary"),
         InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing", style="danger")],
    ])
    await m.answer(
        f"⚠️ <b>CONFIRM GLOBAL PRICE UPDATE</b>\n\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"🌐 New Global Price: <b>₹{price:.2f}</b>\n\n"
        "All users without a personal custom price will see and pay this price.\n"
        "Individual users' personal custom prices will NOT be overwritten.",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm_p_gconfirm:"))
async def adm_pricing_global_confirm(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    token = c.data.split(":", 1)[1]
    data = await state.get_data()
    if not data or data.get("pricing_op_token") != token or data.get("pricing_mode") != "global":
        return await c.answer("Session expired or already processed.", show_alert=True)
    await state.clear()

    pl_id = ObjectId(data["target_plan_id"])
    price = round(float(data["new_global_price"]), 2)
    pl = plans.find_one({"_id": pl_id})
    if not pl:
        return await c.answer("Plan not found.", show_alert=True)
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    orig_norm = round(float(pl.get("original_normal_price", pl.get("normal_price", pl.get("price", price))) or price), 2)
    orig_res = round(float(pl.get("original_reseller_price", pl.get("reseller_price", orig_norm)) or orig_norm), 2)

    target_field = data.get("global_target_field", "normal")
    if target_field == "reseller":
        plans.update_one(
            {"_id": pl_id},
            {"$set": {
                "original_normal_price": orig_norm,
                "original_reseller_price": orig_res,
                "reseller_price": price,
                "reseller_price_fixed": True,
                "manual_price_fixed": True,
                "updated_at": now(),
            }},
        )
    else:
        plans.update_one(
            {"_id": pl_id},
            {"$set": {
                "original_normal_price": orig_norm,
                "original_reseller_price": orig_res,
                "global_price": price,
                "global_price_enabled": True,
                "custom_price": price,
                "custom_price_enabled": True,
                "manual_price_fixed": True,
                "normal_price": price,
                "price": price,
                "updated_at": now(),
            }},
        )
    admin_logs.insert_one({
        "action": "set_global_price",
        "admin_id": c.from_user.id,
        "plan_id": pl_id,
        "product_id": pl.get("product_id"),
        "global_price": price,
        "created_at": now(),
    })

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Back to Product Plans", callback_data=f"adm_p_gprod:{pl.get('product_id')}", style="primary")],
        [InlineKeyboardButton(text="🏷️ Pricing Management", callback_data="adm_pricing", style="success")],
        [InlineKeyboardButton(text="⬅️ Admin Home", callback_data="admin_home", style="danger")],
    ])
    await c.message.edit_text(
        f"✅ <b>GLOBAL PRICE SAVED</b>\n\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"🌐 Global Price: <b>₹{price:.2f}</b>\n"
        f"💵 Original Price Preserved: ₹{orig_norm:.2f}\n\n"
        "Personal custom prices for individual users were preserved unchanged.",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await c.answer("Global price updated!")


async def _render_personal_pricing_products(target_msg, state: FSMContext, user_doc: dict, is_callback: bool = False):
    await state.clear()
    tid = int(user_doc["telegram_id"])
    fname = escape(str(user_doc.get("first_name") or "User"))
    uname = f"@{user_doc.get('username')}" if user_doc.get("username") else "-"
    prods = list(products.find({"active": True}).sort("name", 1).limit(50))
    if not prods:
        prods = list(products.find({}).sort("created_at", -1).limit(50))
    kb = []
    for i in range(0, len(prods), 2):
        batch = prods[i:i + 2]
        kb.append([
            InlineKeyboardButton(
                text=f"{p.get('emoji','📦')} {str(p.get('name','Product'))[:20]}".strip(),
                callback_data=f"adm_p_uprod:{tid}:{p['_id']}",
                style="primary",
            )
            for p in batch
        ])
    kb.append([
        InlineKeyboardButton(text="⬅️ Change User", callback_data="adm_pricing:personal", style="primary"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing", style="danger"),
    ])
    text = (
        f"👤 <b>PERSONAL CUSTOM PRICING</b>\n\n"
        f"User: <b>{fname}</b> ({escape(uname)}) • <code>{tid}</code>\n\n"
        "Select a product to configure a personal custom price for this user:"
    )
    if is_callback:
        await target_msg.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
    else:
        await target_msg.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")


@router.callback_query(F.data.startswith("adm_p_u:"))
async def adm_pricing_personal_user_cb(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    tid_str = c.data.split(":", 1)[1]
    u = _resolve_user_input(tid_str)
    if not u:
        return await c.answer("User not found.", show_alert=True)
    await _render_personal_pricing_products(c.message, state, u, is_callback=True)
    await c.answer()


@router.message(AdminPricingManage.user_select)
async def adm_pricing_personal_user_msg(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    raw = (m.text or "").strip()
    u = _resolve_user_input(raw)
    if not u and raw.isdigit():
        tid = int(raw)
        users.update_one(
            {"telegram_id": tid},
            {"$setOnInsert": {"telegram_id": tid, "username": "", "first_name": f"User {tid}", "balance": 0.0, "reseller": False, "created_at": now()}, "$set": {"updated_at": now()}},
            upsert=True,
        )
        u = users.find_one({"telegram_id": tid})
    if not u:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="adm_pricing", style="danger")]])
        return await m.answer("❌ User not found. Send a valid numeric Telegram ID or @username.", reply_markup=kb)
    await _render_personal_pricing_products(m, state, u, is_callback=False)


@router.callback_query(F.data.startswith("adm_p_uprod:"))
async def adm_pricing_personal_product(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    _, tid_str, pid_str = c.data.split(":", 2)
    tid = int(tid_str)
    try:
        prod = products.find_one({"_id": ObjectId(pid_str)})
    except Exception:
        prod = None
    if not prod:
        return await c.answer("Product not found.", show_alert=True)
    pl_rows = list(plans.find({"product_id": prod["_id"], "active": True}).sort("sort", 1))
    if not pl_rows:
        pl_rows = list(plans.find({"product_id": prod["_id"]}).sort("sort", 1))

    kb = []
    for pl in pl_rows:
        ov = get_personal_price_override(pl["_id"], telegram_id=tid)
        eff = resolve_plan_price(pl, telegram_id=tid)
        tag = f"👤 Custom ₹{eff:.2f}" if ov else f"Effective ₹{eff:.2f}"
        kb.append([InlineKeyboardButton(
            text=f"{pl.get('duration','Plan')} — {tag}",
            callback_data=f"adm_p_uplan:{tid}:{pl['_id']}",
            style="success" if ov else "primary",
        )])
    kb.append([
        InlineKeyboardButton(text="⬅️ Back to Products", callback_data=f"adm_p_u:{tid}", style="primary"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing", style="danger"),
    ])
    await c.message.edit_text(
        f"👤 <b>PERSONAL CUSTOM PRICING</b>\n\n"
        f"User ID: <code>{tid}</code>\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n\n"
        "Select a plan to set or reset this user's personal custom price:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),
        parse_mode="HTML",
    )
    await c.answer()


@router.callback_query(F.data.startswith("adm_p_uplan:"))
async def adm_pricing_personal_plan(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    _, tid_str, pl_id_str = c.data.split(":", 2)
    tid = int(tid_str)
    try:
        pl = plans.find_one({"_id": ObjectId(pl_id_str)})
    except Exception:
        pl = None
    if not pl:
        return await c.answer("Plan not found.", show_alert=True)
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    ov = get_personal_price_override(pl["_id"], telegram_id=tid)
    global_or_def = resolve_plan_price(pl, telegram_id=None, reseller=False)
    orig = float(pl.get("original_normal_price", pl.get("normal_price", pl.get("price", 0))) or 0)
    curr_personal = float(ov.get("price", ov.get("custom_price", 0))) if ov else None

    await state.set_state(AdminPricingManage.personal_price)
    await state.update_data(target_telegram_id=tid, target_plan_id=str(pl["_id"]), target_product_id=str(prod.get("_id", "")))

    rows = []
    if ov:
        rows.append([InlineKeyboardButton(text="♻️ Reset Personal Price to Global", callback_data=f"adm_p_rask:{ov['_id']}", style="danger")])
    rows.append([
        InlineKeyboardButton(text="⬅️ Back to Plans", callback_data=f"adm_p_uprod:{tid}:{prod.get('_id','')}", style="primary"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing", style="danger"),
    ])
    await c.message.edit_text(
        f"👤 <b>SET PERSONAL CUSTOM PRICE</b>\n\n"
        f"👤 User ID: <code>{tid}</code>\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"💵 Original Price: ₹{orig:.2f}\n"
        f"🌐 Global / Default Price: <b>₹{global_or_def:.2f}</b>\n"
        f"👤 Current Personal Price: <b>{'₹' + f'{curr_personal:.2f}' if curr_personal is not None else 'Not set (uses Global Price)'}</b>\n\n"
        "Send the new <b>Personal Custom Price in INR</b> for this user and plan:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
    )
    await c.answer()


@router.message(AdminPricingManage.personal_price)
async def adm_pricing_personal_price_msg(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return await deny(m)
    try:
        price = round(float((m.text or "").strip()), 2)
        if price < 0 or price > 1000000:
            raise ValueError
    except ValueError:
        return await m.answer("❌ Please enter a valid price in INR (0 or greater).")
    data = await state.get_data()
    tid = int(data.get("target_telegram_id"))
    pl_id_str = data.get("target_plan_id")
    try:
        pl = plans.find_one({"_id": ObjectId(pl_id_str)})
    except Exception:
        pl = None
    if not pl:
        await state.clear()
        return await m.answer("Plan not found.")
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    token = uuid.uuid4().hex[:10]
    await state.set_state(AdminPricingManage.confirm)
    await state.update_data(new_personal_price=price, pricing_op_token=token, pricing_mode="personal")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Confirm Personal Price ₹{price:.2f}", callback_data=f"adm_p_uconfirm:{token}", style="success")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data=f"adm_p_uplan:{tid}:{pl['_id']}", style="primary"),
         InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing", style="danger")],
    ])
    await m.answer(
        f"⚠️ <b>CONFIRM PERSONAL CUSTOM PRICE</b>\n\n"
        f"👤 User ID: <code>{tid}</code>\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"👤 Personal Custom Price: <b>₹{price:.2f}</b>\n\n"
        "Only this user will see and pay this price (on both the bot and website).",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm_p_uconfirm:"))
async def adm_pricing_personal_confirm(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    token = c.data.split(":", 1)[1]
    data = await state.get_data()
    if not data or data.get("pricing_op_token") != token or data.get("pricing_mode") != "personal":
        return await c.answer("Session expired or already processed.", show_alert=True)
    await state.clear()

    tid = int(data["target_telegram_id"])
    pl_id = ObjectId(data["target_plan_id"])
    price = round(float(data["new_personal_price"]), 2)
    pl = plans.find_one({"_id": pl_id})
    if not pl:
        return await c.answer("Plan not found.", show_alert=True)
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    wu = web_users.find_one({"telegram_id": tid})

    plan_price_overrides.update_one(
        {"plan_id": pl_id, "telegram_id": tid},
        {
            "$set": {
                "plan_id": pl_id,
                "product_id": pl.get("product_id"),
                "telegram_id": tid,
                "web_user_id": wu["_id"] if wu else None,
                "price": price,
                "custom_price": price,
                "active": True,
                "admin_id": c.from_user.id,
                "updated_at": now(),
            },
            "$setOnInsert": {"created_at": now()},
        },
        upsert=True,
    )
    admin_logs.insert_one({
        "action": "set_personal_price",
        "admin_id": c.from_user.id,
        "telegram_id": tid,
        "plan_id": pl_id,
        "product_id": pl.get("product_id"),
        "price": price,
        "created_at": now(),
    })

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Back to User Plans", callback_data=f"adm_p_uprod:{tid}:{pl.get('product_id')}", style="primary")],
        [InlineKeyboardButton(text="🏷️ Pricing Management", callback_data="adm_pricing", style="success")],
        [InlineKeyboardButton(text="⬅️ Admin Home", callback_data="admin_home", style="danger")],
    ])
    await c.message.edit_text(
        f"✅ <b>PERSONAL CUSTOM PRICE SAVED</b>\n\n"
        f"👤 User ID: <code>{tid}</code>\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"👤 Personal Price: <b>₹{price:.2f}</b>\n\n"
        "This price is active immediately on both the bot and website.",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await c.answer("Personal custom price saved!")


@router.callback_query(F.data.startswith("adm_p_rask:"))
async def adm_pricing_reset_ask(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    ov_id_str = c.data.split(":", 1)[1]
    try:
        ov = plan_price_overrides.find_one({"_id": ObjectId(ov_id_str)})
    except Exception:
        ov = None
    if not ov:
        return await c.answer("Personal price override not found.", show_alert=True)
    tid = ov.get("telegram_id")
    pl = plans.find_one({"_id": ov.get("plan_id")}) or {}
    prod = products.find_one({"_id": ov.get("product_id") or pl.get("product_id")}) or {}
    fallback_price = resolve_plan_price(pl, telegram_id=None, reseller=False)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑️ Confirm Reset to Global Price", callback_data=f"adm_p_rconfirm:{ov['_id']}", style="danger")],
        [InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing:reset", style="primary")],
    ])
    await c.message.edit_text(
        f"⚠️ <b>CONFIRM RESET PERSONAL PRICE</b>\n\n"
        f"👤 User ID: <code>{tid}</code>\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"👤 Current Personal Price: <b>₹{float(ov.get('price', ov.get('custom_price', 0)) or 0):.2f}</b>\n"
        f"🌐 Price After Reset (Global/Default): <b>₹{fallback_price:.2f}</b>\n\n"
        "Confirm resetting this user's custom price?",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await c.answer()


@router.callback_query(F.data.startswith("adm_p_rconfirm:"))
async def adm_pricing_reset_confirm(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    ov_id_str = c.data.split(":", 1)[1]
    try:
        ov = plan_price_overrides.find_one({"_id": ObjectId(ov_id_str)})
    except Exception:
        ov = None
    if not ov:
        return await c.answer("Override already removed.", show_alert=True)
    tid = ov.get("telegram_id")
    pl = plans.find_one({"_id": ov.get("plan_id")}) or {}
    prod = products.find_one({"_id": ov.get("product_id") or pl.get("product_id")}) or {}
    plan_price_overrides.delete_one({"_id": ov["_id"]})
    new_eff = resolve_plan_price(pl, telegram_id=tid)
    admin_logs.insert_one({
        "action": "reset_personal_price",
        "admin_id": c.from_user.id,
        "telegram_id": tid,
        "plan_id": ov.get("plan_id"),
        "created_at": now(),
    })

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="♻️ Reset Another Personal Price", callback_data="adm_pricing:reset", style="primary")],
        [InlineKeyboardButton(text="🏷️ Pricing Management", callback_data="adm_pricing", style="success")],
        [InlineKeyboardButton(text="⬅️ Admin Home", callback_data="admin_home", style="danger")],
    ])
    await c.message.edit_text(
        f"✅ <b>PERSONAL PRICE RESET</b>\n\n"
        f"👤 User <code>{tid}</code> has been returned to the Global Pricing system for "
        f"<b>{escape(str(prod.get('name','Product')))} ({escape(str(pl.get('duration','Plan')))})</b>.\n"
        f"🌐 Effective Price Now: <b>₹{new_eff:.2f}</b>",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await c.answer("Personal custom price reset!")


@router.callback_query(F.data.startswith("adm_p_gres:"))
async def adm_pricing_global_reseller_start(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Admin only.", show_alert=True)
    pl_id_str = c.data.split(":", 1)[1]
    try:
        pl = plans.find_one({"_id": ObjectId(pl_id_str)})
    except Exception:
        pl = None
    if not pl:
        return await c.answer("Plan not found.", show_alert=True)
    prod = products.find_one({"_id": pl.get("product_id")}) or {}
    curr_res = float(pl.get("reseller_price", pl.get("normal_price", 0)) or 0)
    await state.set_state(AdminPricingManage.global_price)
    await state.update_data(target_plan_id=str(pl["_id"]), target_product_id=str(prod.get("_id", "")), global_target_field="reseller")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Back to Plan", callback_data=f"adm_p_gplan:{pl['_id']}", style="primary"),
         InlineKeyboardButton(text="❌ Cancel", callback_data="adm_pricing", style="danger")],
    ])
    await c.message.edit_text(
        f"💎 <b>SET FIXED RESELLER PRICE</b>\n\n"
        f"📦 Product: <b>{escape(str(prod.get('name','Product')))}</b>\n"
        f"⏱️ Plan: <b>{escape(str(pl.get('duration','Plan')))}</b>\n"
        f"💎 Current Reseller Price: <b>₹{curr_res:.2f}</b>\n\n"
        "Send the new <b>Reseller Price in INR</b> for this plan.\n"
        "<i>🔒 Once set, this price is locked and will NOT be overwritten by /syncpanelstore or /syncapi.</i>",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await c.answer()


# ---------------------------------------------------------------------------
# Provider Center (PanelStore + Banti Bhaiya). Aditya is hidden, never deleted.
# ---------------------------------------------------------------------------
from app import providers as _providers
from app import provider_router as _router


def _provider_center_text():
    en = _providers.enabled_map()
    rate = banti_usd_rate()
    def line(name, key, extra=""):
        return f"{name}: {'🟢 ON' if en.get(key) else '🔴 OFF'}{extra}"
    ps_key = "✅" if panelstore_configured() else "❌"
    bk = "✅" if str(get_setting("banti_api_key", "")).strip() and str(get_setting("banti_master_key", "")).strip() else "❌"
    return (
        "🧭 <b>PROVIDER CENTER</b>\n\n"
        + line("🛍️ PanelStore", "panelstore", f"  (API key {ps_key})") + "\n"
        + line("🟣 Banti Bhaiya", "banti", f"  (keys {bk}, ₹{rate:g}/USD)") + "\n"
        + "⚪ Aditya: hidden (legacy history kept)\n\n"
        "/providers panelstore on|off\n/providers banti on|off\n/providers hide_aditya\n"
        "/bantirate 28 — USD→INR for Banti cost\n"
        "/provideradd PLAN_ID panelstore PID COST_INR\n"
        "/provideradd PLAN_ID banti PID DURATION USD_COST [device]\n"
        "/providerreport — plans with no eligible provider\n"
        "/panelstorebalance • /syncpanelstore\n\n"
        "Banti balance/catalog/status are not in the supplied Banti API docs, so they are not available."
    )


@router.message(Command("providers"))
async def provider_center(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts = (m.text or "").split()
    if len(parts) == 2 and parts[1].lower() == "hide_aditya":
        _providers.hide_aditya()
        return await m.answer("✅ Aditya hidden. Historical orders and records are untouched.")
    if len(parts) == 3 and parts[1].lower() in ("panelstore", "banti") and parts[2].lower() in ("on", "off"):
        prov, on = parts[1].lower(), parts[2].lower() == "on"
        if on and prov == "banti" and not (settings.find_one({"key": "banti_api_key"}) and settings.find_one({"key": "banti_master_key"})):
            return await m.answer("Set both credentials first: /setbantiapikey and /setbantimasterkey")
        _providers.set_provider_enabled(prov, on)
        return await m.answer(f"{prov} turned {'ON' if on else 'OFF'}. Products are not deleted; plans with another eligible provider stay orderable.")
    await m.answer(_provider_center_text(), parse_mode="HTML")


@router.message(Command("provideradd"))
async def provider_add(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    raw = (m.text or "").split()
    usage = "Usage:\n/provideradd PLAN_ID panelstore PID COST_INR\n/provideradd PLAN_ID banti PID DURATION USD_COST [device]\nUse underscores in multi-word durations (30_Days)."
    if len(raw) < 5: return await m.answer(usage)
    try:
        pl = plans.find_one({"_id": ObjectId(raw[1])})
    except Exception:
        pl = None
    if not pl: return await m.answer("Plan not found.\n\n" + usage)
    prov = raw[2].lower()
    try:
        if prov == "panelstore" and len(raw) == 5:
            opt = {"provider": "panelstore", "pid": int(raw[3]), "duration": pl.get("duration"), "cost_inr": float(raw[4]),
                   "stock": None, "maintenance": False, "requires_android_id": False}
        elif prov == "banti" and len(raw) in (6, 7):
            usd = float(raw[5])
            if usd <= 0: raise ValueError
            opt = {"provider": "banti", "pid": raw[3], "duration": raw[4].replace("_", " "), "cost_usd": usd,
                   "stock": None, "maintenance": False,
                   "requires_android_id": len(raw) == 7 and raw[6].lower() in ("device", "true", "yes")}
        else:
            return await m.answer(usage)
    except ValueError:
        return await m.answer("Invalid PID or cost.\n\n" + usage)
    existing = _router.options_for_plan(pl, banti_usd_rate()) if not pl.get("provider_options") else list(pl["provider_options"])
    existing = [o for o in existing if not (o.get("provider") == opt["provider"] and str(o.get("pid")) == str(opt["pid"]) and str(o.get("duration")) == str(opt["duration"]))]
    existing = [{k: v for k, v in o.items() if k != "cost_inr" or o.get("provider") != "banti"} for o in existing]
    existing.append(opt)
    plans.update_one({"_id": pl["_id"]}, {"$set": {"provider_options": existing, "delivery_type": "api", "updated_at": now()}})
    best = _providers.select_for_plan({**pl, "provider_options": existing})
    await m.answer(f"✅ Option saved. Plan now has {len(existing)} provider option(s).\nCurrently cheapest: {best['provider'] + ' ₹' + format(best['cost_inr'], '.2f') if best else 'none eligible'}")


@router.message(Command("providerreport"))
async def provider_report(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    en = _providers.enabled_map(); rate = banti_usd_rate()
    bad = []
    for pl in plans.find({"active": True}):
        opts = _router.options_for_plan(pl, rate)
        if not opts: continue
        if not _router.select_provider(pl, en, rate):
            why = ",".join(sorted({_router.reject_reason(o, en) or "?" for o in opts}))
            bad.append(f"• {escape(str(pl.get('name') or pl.get('duration')))} — {escape(why)}")
    await m.answer("📋 <b>Plans with no eligible provider</b>\n\n" + ("\n".join(bad[:40]) if bad else "None ✅"), parse_mode="HTML")


# ---------------------------------------------------------------------------
# Banti catalog: import, permanent categories, link to existing products
# ---------------------------------------------------------------------------
from pathlib import Path as _Path
from app import banti_catalog as _bcat

_BUILTIN_BANTI = _Path(__file__).resolve().parent.parent / "data" / "banti_catalog.txt"


def _banti_markup():
    """Banti markup %, defaulting to the PanelStore markup so both providers price the same way."""
    cust = get_setting("banti_customer_percent", None)
    res = get_setting("banti_reseller_percent", None)
    if cust is None: cust = get_setting("panelstore_customer_percent", 250)
    if res is None: res = get_setting("panelstore_reseller_percent", 75)
    return float(cust), float(res)


async def _banti_do_import(m: Message, text: str, state=None):
    parsed, problems = _bcat.parse_catalog(text)
    if not parsed:
        return await m.answer("❌ No products could be read. Nothing was changed.")
    cust_pct, res_pct = _banti_markup()
    rep = _bcat.import_catalog(parsed, banti_usd_rate(), products, plans, cust_pct, res_pct)
    msg = (
        "✅ <b>Banti catalog imported</b>\n\n"
        f"Products: {rep['products_seen']} ({rep['products_new']} new)\n"
        f"Plans: {rep['plans_new']} new, {rep['plans_updated']} updated\n"
        f"Under maintenance: {rep['maintenance_plans']} plans\n"
        f"Rate: ₹{banti_usd_rate():g}/USD • Markup: customer {cust_pct:g}% / reseller {res_pct:g}%\n\n"
        "New products are hidden until you set a category: /bantipending\n"
        "Existing categories, names, prices and active flags were not changed."
    )
    if problems:
        msg += "\n\n⚠️ <b>Skipped (review):</b>\n" + "\n".join("• " + escape(x[:160]) for x in problems[:10])
    await m.answer(msg, parse_mode="HTML")
    if state is not None:
        await _bcat_start(m.bot, m.chat.id, state)


@router.message(Command("bantiimport"))
async def banti_import_cmd(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    arg = (m.text or "").split(maxsplit=1)
    if len(arg) > 1 and arg[1].strip().lower() == "builtin":
        return await _banti_do_import(m, _BUILTIN_BANTI.read_text(encoding="utf-8"), state)
    await m.answer("Send the Banti product table as a .txt file with caption /bantiimport\n"
                   "or run /bantiimport builtin to import the catalog bundled with this bot.")


@router.message(F.document & F.caption.startswith("/bantiimport"))
async def banti_import_file(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    if (m.document.file_size or 0) > 2_000_000:
        return await m.answer("File too large.")
    buf = await m.bot.download(m.document)
    await _banti_do_import(m, buf.read().decode("utf-8", errors="replace"), state)


@router.message(Command("bantipending"))
async def banti_pending(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    rows = list(products.find({"banti_catalog_pid": {"$exists": True}, "category_locked": {"$ne": True}}).sort("banti_catalog_pid", 1))
    if not rows:
        return await m.answer("✅ All Banti products have a category.")
    sugg = _bcat.suggestions(products)
    lines = []
    for p in rows:
        pid = p["banti_catalog_pid"]
        n = plans.count_documents({"product_id": p["_id"]})
        s = f"\n    ↳ same name exists: {', '.join(sugg[pid][:2])} → /bantilink {pid} ID" if pid in sugg else ""
        lines.append(f"<code>{pid}</code> • {escape(str(p['name']))} ({n} plans){s}")
    head = f"📂 <b>Banti products without category: {len(rows)}</b>\n/bantisetcat 166,142,150 FREE FIRE\n\n"
    chunk = head
    for ln in lines:
        if len(chunk) + len(ln) > 3600:
            await m.answer(chunk, parse_mode="HTML"); chunk = ""
        chunk += ln + "\n"
    if chunk: await m.answer(chunk, parse_mode="HTML")


@router.message(Command("bantisetcat"))
async def banti_set_cat(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    parts = (m.text or "").split(maxsplit=2)
    if len(parts) < 3:
        return await m.answer("Usage: /bantisetcat PID[,PID,...] CATEGORY NAME\nExample: /bantisetcat 166,142,150 FREE FIRE")
    pids = [x.strip() for x in parts[1].split(",") if x.strip()]
    try:
        cat, done, missing = _bcat.set_category(pids, parts[2], products, settings)
    except ValueError as e:
        return await m.answer(str(e))
    await m.answer(f"✅ Category <b>{escape(cat)}</b> set and locked for: {', '.join(done) or 'none'}\n"
                   + (f"Not found: {', '.join(missing)}\n" if missing else "")
                   + "Products are now visible to customers. The category stays permanent across imports/syncs.", parse_mode="HTML")


@router.message(Command("bantilink"))
async def banti_link(m: Message):
    if not is_admin(m.from_user.id): return await deny(m)
    raw = (m.text or "").split()
    if len(raw) != 3:
        return await m.answer("Usage: /bantilink BANTI_PID EXISTING_PRODUCT_ID\nAdds Banti as an extra provider on matching plans (same duration and variant). The cheapest provider is used automatically.")
    try:
        rep = _bcat.link_product(raw[1], ObjectId(raw[2]), products, plans)
    except Exception as e:
        return await m.answer(f"❌ {escape(str(e)[:200])}", parse_mode="HTML")
    await m.answer("🔗 <b>Linked</b>: " + (", ".join(map(escape, rep["linked"])) or "none")
                   + "\n⚠️ Not matched (kept as separate Banti plans): " + (", ".join(map(escape, rep["unmatched"])) or "none")
                   + ("\n⚠️ Ambiguous (skipped): " + ", ".join(map(escape, rep["ambiguous"])) if rep["ambiguous"] else ""),
                   parse_mode="HTML")


# ---------------------------------------------------------------------------
# Banti Catalog menu (buttons) + per-product category questions
# A new Banti product stays HIDDEN until the admin answers its category.
# ---------------------------------------------------------------------------
def _bcat_pending_pids():
    rows = products.find({"banti_catalog_pid": {"$exists": True}, "category_locked": {"$ne": True}})
    return sorted((p["banti_catalog_pid"] for p in rows), key=lambda x: int(x) if str(x).isdigit() else 0)


def _known_categories():
    cats = {str(x).strip() for x in (get_setting("categories", []) or []) if str(x).strip()}
    cats |= {str(x).strip() for x in products.distinct("category") if str(x).strip()}
    return sorted(cats, key=str.casefold)


def _bcat_menu_kb():
    pend = len(_bcat_pending_pids())
    ps_on = _providers.panelstore_enabled()
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📥 Import / Update Banti Catalog", callback_data="bcat_import")],
        [InlineKeyboardButton(text=f"📂 Set Categories ({pend} waiting)", callback_data="bcat_start")],
        [InlineKeyboardButton(text="🔗 Link Banti to Existing Product", callback_data="bcatl:p:0")],
        [InlineKeyboardButton(text="💱 Change USD Rate (₹ per $)", callback_data="bcat_rate")],
        [InlineKeyboardButton(text="📈 Banti Markup % (like PanelStore)", callback_data="bcat_markup")],
        [InlineKeyboardButton(text="📊 Download Price List (all products)", callback_data="bcat_export")],
        [InlineKeyboardButton(text=("🟢 PanelStore: ON (tap to turn OFF)" if ps_on else "🔴 PanelStore: OFF (tap to turn ON)"), callback_data="bcat_ps")],
        [InlineKeyboardButton(text="🙈 Hide Aditya (keeps history)", callback_data="bcat_hide_adi")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data="adm_api")],
    ])


def _bcat_menu_text():
    total = products.count_documents({"banti_catalog_pid": {"$exists": True}})
    live = products.count_documents({"banti_catalog_pid": {"$exists": True}, "category_locked": True})
    return ("📦 <b>BANTI CATALOG</b>\n\n"
            f"Imported products: {total}\nLive (category set): {live}\nWaiting for category: {total - live}\n"
            f"USD rate: ₹{banti_usd_rate():g}\n"
            f"Markup: customer {_banti_markup()[0]:g}% • reseller {_banti_markup()[1]:g}%\n\n"
            "New products stay hidden until you give them a category.")


@router.callback_query(F.data == "adm_bcat")
async def adm_bcat(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    await state.clear()
    await c.message.edit_text(_bcat_menu_text(), reply_markup=_bcat_menu_kb(), parse_mode="HTML")
    await c.answer()


@router.callback_query(F.data == "bcat_import")
async def bcat_import_btn(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    await c.answer("Importing…")
    await _banti_do_import(c.message, _BUILTIN_BANTI.read_text(encoding="utf-8"), state)
    await c.message.answer("To update from a newer Banti table: send the .txt file with caption <code>/bantiimport</code>", parse_mode="HTML")


async def _bcat_prompt(bot, chat_id, state, note=""):
    data = await state.get_data()
    queue, idx = list(data.get("bcat_queue", [])), int(data.get("bcat_idx", 0))
    while idx < len(queue):
        prod = products.find_one({"banti_catalog_pid": queue[idx], "category_locked": {"$ne": True}})
        if prod: break
        idx += 1
    if idx >= len(queue):
        await state.clear()
        return await bot.send_message(chat_id, (note + "\n\n" if note else "") + "✅ Category questions finished.\n\n" + _bcat_menu_text(),
                                      reply_markup=_bcat_menu_kb(), parse_mode="HTML")
    pls = list(plans.find({"product_id": prod["_id"], "banti_product_id": prod["banti_catalog_pid"]}))
    prices = [float(x.get("normal_price") or 0) for x in pls if x.get("normal_price")]
    maint = sum(1 for x in pls if x.get("maintenance"))
    cats = _known_categories()[:20]
    rows = [[InlineKeyboardButton(text=c_[:28], callback_data=f"bcat:c:{i}") for i, c_ in list(enumerate(cats))[j:j + 2]] for j in range(0, len(cats), 2)]
    rows.append([InlineKeyboardButton(text="⏭ Skip (stay hidden)", callback_data="bcat:skip"), InlineKeyboardButton(text="⏹ Stop", callback_data="bcat:stop")])
    await state.set_state(BantiFlow.category)
    await state.update_data(bcat_queue=queue, bcat_idx=idx, bcat_cats=cats, bcat_cur=prod["banti_catalog_pid"])
    text = ((note + "\n\n") if note else "") + (
        f"📂 <b>Category needed</b> ({idx + 1} of {len(queue)})\n\n"
        f"<b>{escape(str(prod['name']))}</b>\nPID {prod['banti_catalog_pid']} • {len(pls)} plans"
        + (f" • from ₹{min(prices):g}" if prices else "")
        + (f"\n⚠️ {maint} plan(s) under maintenance (orders blocked until Banti lists them)" if maint else "")
        + "\n\nTap a category or <b>type a new category name</b>.\nThe product goes live only after you choose.")
    await bot.send_message(chat_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")


async def _bcat_start(bot, chat_id, state):
    queue = _bcat_pending_pids()
    if not queue:
        await state.clear()
        return await bot.send_message(chat_id, "✅ Every Banti product already has a category.", reply_markup=_bcat_menu_kb())
    await state.update_data(bcat_queue=queue, bcat_idx=0)
    await _bcat_prompt(bot, chat_id, state)


@router.callback_query(F.data == "bcat_start")
async def bcat_start_btn(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    await c.answer()
    await _bcat_start(c.bot, c.message.chat.id, state)


async def _bcat_assign(bot, chat_id, state, category):
    data = await state.get_data()
    pid = data.get("bcat_cur")
    cat, done, _ = _bcat.set_category([pid], category, products, settings)
    prod = products.find_one({"banti_catalog_pid": pid}) or {}
    await state.update_data(bcat_idx=int(data.get("bcat_idx", 0)) + 1)
    await _bcat_prompt(bot, chat_id, state, note=f"✅ <b>{escape(str(prod.get('name', pid)))}</b> → <b>{escape(cat)}</b> (live)")


@router.callback_query(F.data.startswith("bcat:"), BantiFlow.category)
async def bcat_choice(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    parts = c.data.split(":")
    data = await state.get_data()
    await c.answer()
    try: await c.message.edit_reply_markup(reply_markup=None)
    except Exception: pass
    if parts[1] == "stop":
        await state.clear()
        return await c.message.answer("⏹ Stopped. Remaining products stay hidden.\n\n" + _bcat_menu_text(), reply_markup=_bcat_menu_kb(), parse_mode="HTML")
    if parts[1] == "skip":
        await state.update_data(bcat_idx=int(data.get("bcat_idx", 0)) + 1)
        return await _bcat_prompt(c.bot, c.message.chat.id, state)
    cats = data.get("bcat_cats", [])
    try: category = cats[int(parts[2])]
    except Exception: return await c.message.answer("That button expired. Send the category name.")
    await _bcat_assign(c.bot, c.message.chat.id, state, category)


@router.message(BantiFlow.category)
async def bcat_text(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    text = (m.text or "").strip()
    if not text or text.startswith("/"):
        return await m.answer("Send a category name (or tap a button). Use Stop to leave.")
    if len(text) > 40:
        return await m.answer("Category name is too long (max 40).")
    await _bcat_assign(m.bot, m.chat.id, state, text)


# --- Link Banti product to an existing product (buttons) ---
@router.callback_query(F.data.startswith("bcatl:"))
async def bcat_link_flow(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    parts = c.data.split(":")
    back = [InlineKeyboardButton(text="⬅️ Back", callback_data="adm_bcat")]
    if parts[1] == "p":
        page = int(parts[2]); per = 10
        rows_ = list(products.find({"banti_catalog_pid": {"$exists": True}, "category_locked": True}).sort("name", 1))
        chunk = rows_[page * per:(page + 1) * per]
        kb = [[InlineKeyboardButton(text=f"{p['name'][:30]} • {p.get('category','')[:12]}", callback_data=f"bcatl:b:{p['banti_catalog_pid']}")] for p in chunk]
        nav = []
        if page > 0: nav.append(InlineKeyboardButton(text="◀️", callback_data=f"bcatl:p:{page - 1}"))
        if (page + 1) * per < len(rows_): nav.append(InlineKeyboardButton(text="▶️", callback_data=f"bcatl:p:{page + 1}"))
        kb += ([nav] if nav else []) + [back]
        await c.message.edit_text("🔗 <b>Which Banti product do you want to merge into an existing product?</b>\n(Only products with a category are listed.)" if rows_ else "No Banti products with a category yet.",
                                  reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
        return await c.answer()
    if parts[1] == "b":
        b = products.find_one({"banti_catalog_pid": parts[2]})
        if not b: return await c.answer("Not found.", show_alert=True)
        targets = list(products.find({"banti_catalog_pid": {"$exists": False}, "category": b.get("category"), "active": True}).sort("name", 1))[:40]
        await state.update_data(bcatl_pid=parts[2], bcatl_targets=[str(t["_id"]) for t in targets])
        kb = [[InlineKeyboardButton(text=t["name"][:44], callback_data=f"bcatl:t:{i}")] for i, t in enumerate(targets)] + [back]
        await c.message.edit_text(f"Merge <b>{escape(str(b['name']))}</b> into which product of category <b>{escape(str(b.get('category')))}</b>?\n"
                                  "Only plans with the same duration and variant are linked; the cheapest provider is used automatically."
                                  if targets else "No other products in that category to link with.",
                                  reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
        return await c.answer()
    if parts[1] == "t":
        data = await state.get_data()
        try:
            target = ObjectId(data["bcatl_targets"][int(parts[2])]); pid = data["bcatl_pid"]
            rep = _bcat.link_product(pid, target, products, plans)
        except Exception as e:
            return await c.answer("Link failed: " + str(e)[:150], show_alert=True)
        await c.message.edit_text("🔗 <b>Done</b>\nLinked: " + (", ".join(map(escape, rep["linked"])) or "none")
                                  + "\nNot matched (stay as separate Banti plans): " + (", ".join(map(escape, rep["unmatched"])) or "none")
                                  + ("\nAmbiguous (skipped): " + ", ".join(map(escape, rep["ambiguous"])) if rep["ambiguous"] else ""),
                                  reply_markup=InlineKeyboardMarkup(inline_keyboard=[back]), parse_mode="HTML")
        return await c.answer()


# --- Rate, PanelStore toggle, hide Aditya ---
@router.callback_query(F.data == "bcat_rate")
async def bcat_rate_btn(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    await state.set_state(BantiFlow.rate)
    await c.message.edit_text(f"💱 Current rate: ₹{banti_usd_rate():g} per $1.\nSend the new number (example: 28).",
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Cancel", callback_data="adm_bcat")]]))
    await c.answer()


@router.message(BantiFlow.rate)
async def bcat_rate_save(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    try: rate = float((m.text or "").replace(",", "."))
    except ValueError: return await m.answer("Send a number like 28.")
    if not 0.01 <= rate <= 10000: return await m.answer("Rate must be between 0.01 and 10000.")
    set_setting("banti_usd_inr_rate", rate)
    cp, rp = _banti_markup()
    _bcat.reprice_plans(plans, rate, cp, rp)
    await state.clear()
    await m.answer(f"✅ Rate set to ₹{rate:g} per $1. Provider costs use it from now on.\n\n" + _bcat_menu_text(), reply_markup=_bcat_menu_kb(), parse_mode="HTML")


@router.callback_query(F.data == "bcat_ps")
async def bcat_ps_toggle(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    on = bool(get_setting("panelstore_enabled", True))
    _providers.set_provider_enabled("panelstore", not on)
    await c.message.edit_text(_bcat_menu_text(), reply_markup=_bcat_menu_kb(), parse_mode="HTML")
    await c.answer("PanelStore " + ("OFF" if on else "ON"))


@router.callback_query(F.data == "bcat_hide_adi")
async def bcat_hide_adi(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    _providers.hide_aditya()
    await c.answer("Aditya hidden. History kept.", show_alert=True)


# --- Banti markup (same formula as PanelStore: price = cost x (1 + %/100)) ---
@router.callback_query(F.data == "bcat_markup")
async def bcat_markup_btn(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    cp, rp = _banti_markup()
    pc = float(get_setting("panelstore_customer_percent", 250) or 250); pr = float(get_setting("panelstore_reseller_percent", 75) or 75)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Same as PanelStore ({pc:g}% / {pr:g}%)", callback_data="bcat_markup_same")],
        [InlineKeyboardButton(text="✏️ Enter custom %", callback_data="bcat_markup_custom")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data="adm_bcat")]])
    await c.message.edit_text(f"📈 <b>BANTI MARKUP</b>\n\nCurrent: customer <b>{cp:g}%</b> • reseller <b>{rp:g}%</b>\n"
                              "Price = cost × (1 + %/100). Prices you set by hand are never overwritten.",
                              reply_markup=kb, parse_mode="HTML")
    await c.answer()


def _apply_banti_markup(cp, rp):
    set_setting("banti_customer_percent", cp); set_setting("banti_reseller_percent", rp)
    return _bcat.reprice_plans(plans, banti_usd_rate(), cp, rp)


@router.callback_query(F.data == "bcat_markup_same")
async def bcat_markup_same(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    pc = float(get_setting("panelstore_customer_percent", 250) or 250); pr = float(get_setting("panelstore_reseller_percent", 75) or 75)
    n = _apply_banti_markup(pc, pr)
    await c.message.edit_text(f"✅ Banti markup = PanelStore markup ({pc:g}% / {pr:g}%). {n} plans repriced.\n\n" + _bcat_menu_text(),
                              reply_markup=_bcat_menu_kb(), parse_mode="HTML")
    await c.answer()


@router.callback_query(F.data == "bcat_markup_custom")
async def bcat_markup_custom(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    await state.set_state(BantiFlow.mk_customer)
    await c.message.edit_text("Step 1/2: send the <b>Customer markup %</b> (example: 250)", parse_mode="HTML",
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Cancel", callback_data="adm_bcat")]]))
    await c.answer()


def _pct(text):
    try: v = float((text or "").replace(",", ".").strip())
    except ValueError: return None
    return v if 0 <= v <= 10000 else None


@router.message(BantiFlow.mk_customer)
async def bcat_mk_customer(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    v = _pct(m.text)
    if v is None: return await m.answer("Send a number between 0 and 10000.")
    await state.update_data(mk_c=v); await state.set_state(BantiFlow.mk_reseller)
    await m.answer("Step 2/2: send the <b>Reseller markup %</b> (example: 75)", parse_mode="HTML")


@router.message(BantiFlow.mk_reseller)
async def bcat_mk_reseller(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return await deny(m)
    v = _pct(m.text)
    if v is None: return await m.answer("Send a number between 0 and 10000.")
    cp = float((await state.get_data()).get("mk_c", 250))
    n = _apply_banti_markup(cp, v); await state.clear()
    await m.answer(f"✅ Banti markup set: customer {cp:g}% / reseller {v:g}%. {n} plans repriced.\n\n" + _bcat_menu_text(),
                   reply_markup=_bcat_menu_kb(), parse_mode="HTML")


# --- Price list download (all products, live DB) ---
@router.callback_query(F.data == "bcat_export")
async def bcat_export(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer("Admin only.", show_alert=True)
    from app import price_export as _px
    await c.answer("Preparing…")
    rows = _px.build_rows(list(products.find({})), list(plans.find({})), _providers.enabled_map(), banti_usd_rate())
    data = _px.to_csv_bytes(rows)
    await c.message.answer_document(BufferedInputFile(data, filename="happy_keys_price_list.csv"),
                                    caption=f"📊 {len(rows)} plans • Open in Excel / Google Sheets.\nCost uses the current USD rate ₹{banti_usd_rate():g}.")
