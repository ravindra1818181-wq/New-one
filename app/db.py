from datetime import datetime, timezone
from html import escape
from pymongo import MongoClient, ASCENDING, DESCENDING
from app.config import MONGODB_URI, MONGODB_DB

if not MONGODB_URI or MONGODB_URI.startswith("PASTE_"):
    raise RuntimeError("Open CONFIG.py and add your MongoDB connection string.")

client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=10000)
db = client[MONGODB_DB]

users = db.users
products = db.products
plans = db.plans
wallet_transactions = db.wallet_transactions
reseller_payments = db.reseller_payments
referral_rewards = db.referral_rewards
orders = db.orders
coupons = db.coupons
payments = db.payments
settings = db.settings
admin_logs = db.admin_logs
admin_audit_logs = db.admin_audit_logs
web_users = db.web_users
web_notifications = db.web_notifications
support_tickets = db.support_tickets
binance_payments = db.binance_payments
plan_price_overrides = db.plan_price_overrides

users.create_index("telegram_id", unique=True)
orders.create_index("order_id", unique=True)
products.create_index([("active", ASCENDING), ("created_at", DESCENDING)])
plans.create_index([("product_id", ASCENDING), ("active", ASCENDING)])
wallet_transactions.create_index([("telegram_id", ASCENDING), ("created_at", DESCENDING)])
reseller_payments.create_index([("telegram_id", ASCENDING), ("status", ASCENDING)])
referral_rewards.create_index("order_id", unique=True)
payments.create_index([("order_id", ASCENDING), ("status", ASCENDING)])
orders.create_index([("api_provider", ASCENDING), ("api_remote_order_id", ASCENDING)])
products.create_index([("api_service_id", ASCENDING)], sparse=True)
web_notifications.create_index([("web_user_id", ASCENDING), ("read", ASCENDING), ("created_at", DESCENDING)])
web_notifications.create_index("event_key", unique=True, sparse=True)

# Helpful indexes for support, manual Binance payment review, and personal price overrides.
support_tickets.create_index([("telegram_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)])
support_tickets.create_index([("status", ASCENDING), ("created_at", DESCENDING)])
binance_payments.create_index([("telegram_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)])
plan_price_overrides.create_index([("plan_id", ASCENDING), ("telegram_id", ASCENDING)])
plan_price_overrides.create_index([("telegram_id", ASCENDING), ("active", ASCENDING)])


def now():
    return datetime.now(timezone.utc)


def ping():
    client.admin.command("ping")


def reset_catalog_once():
    """One-time deletion of all categories, products, plans, and price overrides."""
    try:
        if settings.find_one({"key": "catalog_reset_20261128"}):
            return
        products.delete_many({})
        plans.delete_many({})
        plan_price_overrides.delete_many({})
        settings.delete_many({"key": {"$in": ["categories", "category_icons"]}})
        settings.update_one(
            {"key": "catalog_reset_20261128"},
            {"$set": {"value": True, "updated_at": now()}},
            upsert=True,
        )
    except Exception as exc:
        print("Catalog reset warning:", exc)



def seed_selected_29_once():
    """One-time seed of the 29 selected API products after catalog reset."""
    try:
        if settings.find_one({"key": "catalog_seed_29_20261128"}):
            return
        import json
        from pathlib import Path
        seed_path = Path(__file__).resolve().parent / "data" / "selected_29_seed.json"
        if not seed_path.exists():
            return
        items = json.loads(seed_path.read_text(encoding="utf-8"))
        for item in items:
            pdoc = {
                "name": item["name"],
                "description": "",
                "category": "",
                "category_assigned": False,
                "api_provider": item.get("api_provider"),
                "delivery_type": item.get("delivery_type", "api"),
                "active": bool(item.get("active", True)),
                "price_pending": bool(item.get("price_pending", False)),
                "created_at": now(),
                "updated_at": now(),
            }
            if item.get("panelstore_family_key"):
                pdoc["panelstore_family_key"] = item["panelstore_family_key"]
            if item.get("banti_pid") is not None:
                pdoc["banti_pid"] = item["banti_pid"]
            prod_id = products.insert_one(pdoc).inserted_id
            for pl in item.get("plans", []):
                pldoc = dict(pl)
                pldoc["product_id"] = prod_id
                pldoc["description"] = ""
                pldoc["created_at"] = now()
                pldoc["updated_at"] = now()
                plans.insert_one(pldoc)
        settings.update_one(
            {"key": "catalog_seed_29_20261128"},
            {"$set": {"value": True, "updated_at": now()}},
            upsert=True,
        )
    except Exception as exc:
        print("Catalog 29 seed warning:", exc)


def clear_all_product_descriptions():
    """Permanently clear product and plan descriptions without deleting products or plans."""
    try:
        products.update_many(
            {"description": {"$exists": True, "$ne": ""}},
            {"$set": {"description": "", "updated_at": now()}},
        )
        plans.update_many(
            {"description": {"$exists": True, "$ne": ""}},
            {"$set": {"description": "", "updated_at": now()}},
        )
    except Exception as exc:
        print("Description cleanup warning:", exc)


def sync_user_wallet(telegram_id, new_balance=None):
    """Synchronize a user's wallet balance between bot `users` and website `web_users`."""
    if telegram_id is None:
        return 0.0
    try:
        tid = int(telegram_id)
    except (TypeError, ValueError):
        return 0.0
    if new_balance is None:
        u = users.find_one({"telegram_id": tid}, {"balance": 1}) or {}
        bal = round(float(u.get("balance", 0) or 0), 2)
    else:
        bal = round(float(new_balance or 0), 2)
        users.update_one(
            {"telegram_id": tid},
            {"$set": {"balance": bal, "updated_at": now()}},
        )
    try:
        web_users.update_many(
            {"telegram_id": tid},
            {"$set": {"balance": bal, "updated_at": now()}},
        )
    except Exception:
        pass
    return bal


def order_has_delivered_key(order_doc):
    """Return True only if the order reached completed status and has a delivered key or value."""
    if not order_doc or order_doc.get("status") != "completed":
        return False
    keys = order_doc.get("api_keys")
    if isinstance(keys, (list, tuple)):
        if any(str(x).strip() for x in keys):
            return True
    elif keys and str(keys).strip():
        return True
    if order_doc.get("manual_delivery_key") and str(order_doc.get("manual_delivery_key")).strip():
        return True
    if order_doc.get("delivery_value") and str(order_doc.get("delivery_value")).strip():
        return True
    return False


async def refund_undelivered_order_to_wallet(bot, order_id: str, payment_method: str = "upi"):
    """Idempotently cancel an undelivered/out-of-stock paid order (UPI, Binance, or Wallet)
    and credit the user's paid amount directly into their shared Wallet Balance."""
    o = orders.find_one({"order_id": order_id})
    if not o:
        return False, 0.0

    amount = round(float(o.get("final_amount", o.get("amount", 0)) or 0), 2)
    tid = o.get("telegram_id")

    # Atomic guard ensures the same order can NEVER be refunded twice.
    claim = orders.update_one(
        {"_id": o["_id"], "wallet_refunded": {"$ne": True}},
        {
            "$set": {
                "status": "cancelled",
                "payment_status": "refunded_to_wallet",
                "wallet_refunded": True,
                "refunded_amount": amount,
                "refunded_at": now(),
                "updated_at": now(),
            }
        },
    )
    if not claim.modified_count:
        u_curr = users.find_one({"telegram_id": tid}) if tid is not None else None
        return False, round(float((u_curr or {}).get("balance", 0) or 0), 2)

    # Restore any reserved referral credit as well.
    ref_disc = float(o.get("referral_discount", 0) or 0)
    if ref_disc > 0 and tid is not None:
        try:
            from app.referrals import release_credit
            release_credit(tid, ref_disc)
        except Exception:
            users.update_one({"telegram_id": tid}, {"$inc": {"referral_credit": ref_disc}})

    new_bal = 0.0
    if tid is not None and amount > 0:
        users.update_one(
            {"telegram_id": tid},
            {
                "$inc": {"balance": amount},
                "$set": {"updated_at": now()},
                "$setOnInsert": {"created_at": now(), "reseller": False},
            },
            upsert=True,
        )
        new_bal = sync_user_wallet(tid)
    elif o.get("web_user_id") and amount > 0:
        web_users.update_one(
            {"_id": o["web_user_id"]},
            {"$inc": {"balance": amount}, "$set": {"updated_at": now()}},
        )
        wu = web_users.find_one({"_id": o["web_user_id"]}) or {}
        new_bal = round(float(wu.get("balance", 0) or 0), 2)

    if o.get("web_user_id") and tid is not None:
        web_users.update_one(
            {"_id": o["web_user_id"]},
            {"$set": {"balance": new_bal, "updated_at": now()}},
        )

    wallet_transactions.insert_one({
        "telegram_id": tid,
        "web_user_id": o.get("web_user_id"),
        "type": "purchase_refund",
        "amount": amount,
        "balance_after": new_bal,
        "order_id": order_id,
        "payment_method": payment_method,
        "reason": "out_of_stock_or_delivery_failed",
        "created_at": now(),
    })

    if tid is not None and bot is not None:
        try:
            from app.keyboards import main as main_kb
            u_doc = users.find_one({"telegram_id": tid}) or {}
            res_enabled_doc = settings.find_one({"key": "reseller_enabled"})
            res_enabled = bool(res_enabled_doc.get("value", True)) if res_enabled_doc else True
            await bot.send_message(
                tid,
                f"⚠️ <b>Order Cancelled — Product Out of Stock</b>\n\n"
                f"🆔 Order ID: <code>{escape(str(order_id))}</code>\n"
                f"📦 Product: <b>{escape(str(o.get('product_name', 'Product')))}</b> ({escape(str(o.get('duration', 'Plan')))})\n\n"
                f"💰 Your paid amount of <b>₹{amount:.2f}</b> has been automatically credited to your <b>Wallet Balance</b>.\n"
                f"💳 Available Wallet Balance: <b>₹{new_bal:.2f}</b>\n\n"
                "You can use your wallet balance anytime to buy any available product.",
                reply_markup=main_kb(res_enabled, bool(u_doc.get("reseller"))),
                parse_mode="HTML",
            )
        except Exception as exc:
            print("Could not send wallet refund message:", exc)

    try:
        from app.web_notifications import notify_website
        notify_website(
            tid,
            "Order refunded to wallet",
            f"Order {order_id} could not be delivered (out of stock). ₹{amount:.2f} was credited to your wallet. New balance: ₹{new_bal:.2f}.",
            "warning",
            f"refund:{order_id}",
        )
    except Exception:
        pass

    try:
        from app.logging_utils import log_event
        await log_event(
            bot,
            "Order auto-refunded to wallet",
            f"🆔 Order: <code>{order_id}</code>\n👤 User: <code>{tid}</code>\n💳 Method: {payment_method}\n💰 Refunded to Wallet: ₹{amount:.2f}\n💳 New Balance: ₹{new_bal:.2f}",
        )
    except Exception:
        pass

    return True, new_bal


def get_personal_price_override(plan_id, telegram_id=None, web_user_id=None):
    """Return the active personal custom price override document for a user and plan, if any."""
    if plan_id is None:
        return None
    plan_candidates = [plan_id, str(plan_id)]
    or_clauses = []
    if telegram_id is not None:
        try:
            tid_int = int(telegram_id)
            or_clauses.append({"telegram_id": {"$in": [tid_int, str(tid_int)]}})
            or_clauses.append({"user_id": {"$in": [tid_int, str(tid_int)]}})
        except (TypeError, ValueError):
            or_clauses.append({"telegram_id": telegram_id})
    if web_user_id is not None:
        or_clauses.append({"web_user_id": {"$in": [web_user_id, str(web_user_id)]}})
    if not or_clauses:
        return None
    return plan_price_overrides.find_one({
        "plan_id": {"$in": plan_candidates},
        "active": {"$ne": False},
        "$or": or_clauses,
    })


def resolve_plan_price(plan_doc, telegram_id=None, reseller=None, web_user_id=None):
    """Calculate the effective plan price using strict 3-tier priority:
    1. User-specific custom price (`plan_price_overrides`)
    2. Global price / Manually fixed plan price (`global_price` / `custom_price` / fixed `normal_price` & `reseller_price`)
    3. Original/default product price (`reseller_price` for resellers, else `normal_price`/`price`)
    """
    if not plan_doc:
        return 0.0
    plan_id = plan_doc.get("_id")

    # 1. User-specific custom price
    ov = get_personal_price_override(plan_id, telegram_id=telegram_id, web_user_id=web_user_id)
    if ov:
        raw_ov = ov.get("price", ov.get("custom_price"))
        if raw_ov is not None:
            try:
                return round(max(0.0, float(raw_ov)), 2)
            except (TypeError, ValueError):
                pass

    if reseller is None and telegram_id is not None:
        try:
            u = users.find_one({"telegram_id": int(telegram_id)}, {"reseller": 1})
            reseller = bool(u and u.get("reseller"))
        except Exception:
            reseller = False

    # If the user is an active reseller and the plan has an explicitly fixed reseller_price,
    # or if no global override was set over reseller_price, respect reseller_price.
    if reseller and plan_doc.get("reseller_price") is not None:
        if plan_doc.get("reseller_price_fixed") or not (plan_doc.get("global_price_enabled") or plan_doc.get("custom_price_enabled")):
            try:
                return round(max(0.0, float(plan_doc.get("reseller_price") or 0)), 2)
            except (TypeError, ValueError):
                pass

    # 2. Global price
    if plan_doc.get("global_price_enabled") and plan_doc.get("global_price") is not None:
        try:
            return round(max(0.0, float(plan_doc.get("global_price"))), 2)
        except (TypeError, ValueError):
            pass

    if plan_doc.get("custom_price_enabled") and plan_doc.get("custom_price") is not None:
        try:
            return round(max(0.0, float(plan_doc.get("custom_price"))), 2)
        except (TypeError, ValueError):
            pass

    # 3. Original/default product price
    if reseller and plan_doc.get("reseller_price") is not None:
        try:
            return round(max(0.0, float(plan_doc.get("reseller_price") or 0)), 2)
        except (TypeError, ValueError):
            pass

    try:
        return round(max(0.0, float(plan_doc.get("normal_price", plan_doc.get("price", 0)) or 0)), 2)
    except (TypeError, ValueError):
        return 0.0
