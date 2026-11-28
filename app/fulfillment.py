from app.db import orders, products, plans, users, now
from pymongo import ReturnDocument
from app.referrals import reward_referrer
from app.integrations.aditya_api import AdityaResellerAPI
from app.integrations.aditya_api import configured as aditya_configured
from app.integrations.panelstore_api import PanelStoreAPI, configured as panelstore_configured
from app.integrations.banti_api import BantiAPI, configured as banti_configured
from app.logging_utils import log_event
from app.web_notifications import notify_website
import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

async def _deliver_api_order(bot, order):
    pl=plans.find_one({"_id":order.get("plan_id")}) or {}
    product=products.find_one({"_id":order.get("product_id")}) or {}
    provider = order.get("api_provider") or product.get("api_provider") or pl.get("api_provider")
    # Re-validate routing at delivery time: the provider chosen at order creation may
    # have been switched OFF since. Re-select among eligible providers; never guess.
    if pl.get("provider_options"):
        from app import providers as _prov
        if not _prov.enabled_map().get(provider):
            alt = _prov.select_for_plan(pl)
            if not alt:
                raise RuntimeError("No eligible provider is currently available for this plan.")
            fields = _prov.router.order_fields(alt)
            orders.update_one({"_id": order["_id"]}, {"$set": {**fields, "rerouted_from": provider, "updated_at": now()}})
            order = {**order, **fields}
            provider = alt["provider"]
    if provider == "banti":
        if not banti_configured(): raise RuntimeError("Banti provider is not configured/enabled. Use /banti in the admin bot.")
        pid = order.get("banti_product_id") or pl.get("banti_product_id") or product.get("banti_product_id")
        duration = order.get("banti_duration") or pl.get("banti_duration") or pl.get("duration")
        if not pid or not duration: raise RuntimeError("Banti product ID or exact duration mapping is missing.")
        requires = bool(order.get("api_requires_android_id") or pl.get("api_requires_android_id") or product.get("api_requires_android_id"))
        android_id = order.get("android_id")
        if requires and not android_id: raise RuntimeError("Android ID is required for this device-bound Banti product.")
        result, keys = await BantiAPI().buy(pid, duration, quantity=1 if requires else int(order.get("quantity",1) or 1), android_id=android_id if requires else None)
        return result, keys
    if provider == "panelstore":
        if not panelstore_configured(): raise RuntimeError("PanelStore API key is not configured.")
        pid = order.get("panelstore_pid", pl.get("panelstore_pid", product.get("panelstore_pid")))
        if pid is None: raise RuntimeError("PanelStore product ID mapping is missing.")
        result = await PanelStoreAPI().order(pid, quantity=int(order.get("quantity", 1) or 1), custom_notes=order.get("custom_notes"))
        if not isinstance(result, dict): result = {"response": result}
        def find_delivery(v):
            if isinstance(v, dict):
                for k in ("keys", "key", "license", "delivery", "codes", "license_key"):
                    if v.get(k) not in (None, "", []): return v.get(k)
                for k in ("data", "result", "order", "response"):
                    found = find_delivery(v.get(k))
                    if found not in (None, "", []): return found
            return None
        raw = find_delivery(result)
        if raw is None:
            # Do not report a paid order as fulfilled if the API only returned an order reference.
            raise RuntimeError("PanelStore accepted no delivery keys in its response. Check provider order status before retrying; do not resubmit blindly.")
        keys = raw if isinstance(raw, list) else [raw]
        return result, [str(x.get("key") or x.get("license") or x) if isinstance(x, dict) else str(x) for x in keys]
    if not aditya_configured():
        raise RuntimeError("Aditya reseller API is not configured. Use /api_setup in the admin bot.")
    if provider != "aditya": return None
    android_id=order.get("android_id")
    requires=bool(order.get("api_requires_android_id") or pl.get("api_requires_android_id") or product.get("api_requires_android_id"))
    if requires and not android_id:
        raise RuntimeError("Android ID is required for this product.")
    api=AdityaResellerAPI()
    kwargs={
        "product_slug": product.get("api_product_slug") or None,
        "product_id": product.get("api_product_id") or None,
        "duration_id": pl.get("api_duration_id") or None,
        "duration_days": pl.get("api_duration_days") or None,
        "quantity": 1 if requires else int(order.get("quantity",1) or 1),
        "android_id": android_id,
    }
    # Prefer IDs where the provider supplied them; otherwise slug/days are used.
    result=await api.generate(**kwargs)
    if not isinstance(result,dict) or not result.get("success"):
        raise RuntimeError(str(result.get("error") if isinstance(result,dict) else result))
    def _find_keys(value):
        """Accept the provider's old and new response envelopes."""
        if isinstance(value, dict):
            for field in ("keys", "key", "license_keys", "license_key", "licenses", "license", "codes", "code"):
                candidate=value.get(field)
                if candidate not in (None, "", []):
                    return candidate
            for field in ("data", "result", "response", "order"):
                candidate=_find_keys(value.get(field))
                if candidate not in (None, "", []):
                    return candidate
        return None

    raw_keys=_find_keys(result) or []
    if not isinstance(raw_keys, list):
        raw_keys=[raw_keys]
    keys=[]
    for item in raw_keys:
        if isinstance(item, dict):
            item=(item.get("key") or item.get("license_key") or
                  item.get("license") or item.get("code"))
        if item is not None and str(item).strip():
            keys.append(str(item).strip())
    if not keys:
        raise RuntimeError("Provider returned success without a license key.")
    return result, keys


async def _post_order_proof(bot, order, delivered_key, product_doc=None):
    channel_id = -1004305854330
    oid = str(order.get("order_id") or "")
    if not oid or not delivered_key:
        return
    claimed = orders.update_one(
        {"order_id": oid, "proof_posted": {"$ne": True}, "proof_posting": {"$ne": True}},
        {"$set": {"proof_posting": True, "proof_post_started_at": now()}}
    )
    if not claimed.modified_count:
        return
    try:
        uid = order.get("telegram_id")
        user = users.find_one({"telegram_id": uid}) or {}
        name = str(user.get("first_name") or user.get("name") or order.get("customer_name") or "Customer")
        if user.get("last_name"):
            name += " " + str(user["last_name"])
        raw_uid = str(uid or "")
        masked_uid = raw_uid[:3] + "***" + raw_uid[-3:] if len(raw_uid) > 6 else "***"
        key = str(delivered_key).strip()
        masked_key = key if len(key) <= 8 else key[:4] + "*" * min(12, max(4, len(key)-7)) + key[-3:]
        product_doc = product_doc or {}
        product_name = str(order.get("product_name") or product_doc.get("name") or "Service")
        duration = str(order.get("duration") or "")
        action = "Purchased: " + product_name + (f" ({duration})" if duration else "")
        price = float(order.get("final_amount", order.get("amount", 0)) or 0)
        stamp = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d %H:%M:%S")
        esc = lambda x: html.escape(str(x))
        body = (
            "🔔 <b>User Buy Feedback</b>\n"
            f"👤 <b>Name:</b> {esc(name)}\n"
            f"🆔 <b>User ID:</b> {esc(masked_uid)}\n"
            f"⚙️ <b>Action:</b> {esc(action)}\n"
            f"🔑 <b>Key Delivered:</b> <code>{esc(masked_key)}</code>\n"
            f"📅 <b>Time:</b> {esc(stamp)}"
        )
        markup = None
        product_ref = product_doc.get("api_service_id") or product_doc.get("api_product_id")
        if product_ref is None:
            product_ref = order.get("api_service_id") or order.get("api_product_id")
        # PanelStore/local products may not have an external API service ID.
        # Use the exact product document ID as a safe deep-link fallback.
        if product_ref is None and product_doc.get("_id") is not None:
            product_ref = "oid_" + str(product_doc["_id"])
        if product_ref is not None:
            me = await bot.get_me()
            markup = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Start Bot & Buy Now ↗", url=f"https://t.me/{me.username}?start=product_{product_ref}", style="success")
            ]])
        msg = await bot.send_message(channel_id, body, parse_mode="HTML", reply_markup=markup)
        orders.update_one({"order_id": oid}, {"$set": {
            "proof_posted": True, "proof_posting": False,
            "proof_message_id": msg.message_id, "proof_posted_at": now()
        }})
    except Exception as exc:
        orders.update_one({"order_id": oid}, {"$set": {"proof_post_error": str(exc)[:500]}})
        print("Order proof post failed:", exc)


async def fulfill_order(bot, oid, payment_method, payment_id=None, notify_failure=True):
    # Atomically claim the order for fulfillment so duplicate webhooks/status checks
    # cannot generate the same provider key twice.
    o=orders.find_one_and_update(
        {"order_id":oid, "status":"awaiting_payment"},
        {"$set":{"status":"fulfilling","payment_method":payment_method,"payment_id":payment_id,"updated_at":now()}},
        return_document=ReturnDocument.AFTER
    )
    if not o:
        return False
    # API services are fulfilled from the provider only after payment is verified.
    is_api=(o.get("api_provider") in ("aditya", "panelstore", "banti"))
    if is_api:
        try:
            result,keys=await _deliver_api_order(bot,o)
            cost=float(o.get("api_cost",0) or 0) if o.get("api_provider")=="banti" else float(result.get("total_cost", o.get("api_cost",0)) or 0)
            paid=float(o.get("final_amount",o.get("amount",0)) or 0)
            profit=round(paid-cost,2)
            orders.update_one({"_id":o["_id"]},{"$set":{
                "status":"completed","paid_at":o.get("paid_at") or now(),"payment_method":payment_method,
                "payment_id":payment_id,"api_result":result,"api_keys":keys,"api_cost":cost,
                "profit_amount":profit,"updated_at":now()}})
            users.update_one({"telegram_id":o["telegram_id"]},{"$set":{"last_service_purchase":now()}})
            reward_referrer(o["telegram_id"],oid,paid)
            key_text="\n".join(f"<code>{k}</code>" for k in keys) if keys else "No key returned. Please contact support."

            # Use the same custom animated emoji configured for this product.
            product_doc = products.find_one({"_id": o.get("product_id")}) or {}
            product_emoji_id = str(product_doc.get("custom_emoji_id") or "").strip()
            product_emoji = str(product_doc.get("emoji") or "📦").strip() or "📦"

            def ce(emoji_id, fallback):
                if emoji_id:
                    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'
                return fallback

            order_confirmed_icon = ce("6123169616450555342", "✅")
            product_icon = ce(product_emoji_id, product_emoji)
            duration_icon = ce("5382194935057372936", "⏳")
            amount_icon = ce("5350452584119279096", "💰")
            payment_icon = ce("4967853603151676186", "💳")
            order_icon = ce("4967853603151676186", "🔖")
            key_icon = ce("6176966310920983412", "🔑")
            verified_icon = ce("6064568365404396804", "✅")
            generated_icon = ce("6123040393769521180", "⚡")
            private_icon = ce("6255861213721270794", "🔐")
            date_icon = ce("5274055917766202507", "📅")

            from datetime import timezone
            from zoneinfo import ZoneInfo

            purchased_at = o.get("paid_at") or now()

            try:
                if purchased_at.tzinfo is None:
                    purchased_at = purchased_at.replace(tzinfo=timezone.utc)

                purchased_at = purchased_at.astimezone(
                    ZoneInfo("Asia/Kolkata")
                )

                purchased_text = purchased_at.strftime(
                    "%d %b %Y • %I:%M %p"
                ).lstrip("0")
            except Exception:
                purchased_text = str(purchased_at)

            product_name = str(
                o.get("product_name") or product_doc.get("name") or "Service"
            )

            duration_text = str(o.get("duration") or "-")

            payment_display = str(
                payment_id
                or o.get("famgateway_order_id")
                or "-"
            )

            confirmation = (
                f"{order_confirmed_icon} <b>ORDER CONFIRMED</b>\n\n"

                f"{product_icon} <b>Product</b>\n"
                f"{product_name}\n\n"

                f"{duration_icon} <b>Duration</b>\n"
                f"{duration_text}\n\n"

                f"{amount_icon} <b>Amount Paid</b>\n"
                f"₹{paid:.2f}\n\n"

                f"{payment_icon} <b>Payment ID</b>\n"
                f"<code>{payment_display}</code>\n\n"

                f"{order_icon} <b>Order ID</b>\n"
                f"<code>{oid}</code>\n\n"

                f"{key_icon} <b>YOUR LICENSE KEY</b>\n"
                f"{key_text}\n\n"

                "━━━━━━━━━━━━━━━━━━━━\n\n"

                f"{verified_icon} <b>Payment Successfully Verified</b>\n"
                f"{generated_icon} Your key has been generated automatically.\n"
                f"{private_icon} Keep your license key private.\n\n"

                f"{date_icon} <b>Purchased:</b> {purchased_text}"
            )

            await bot.send_message(
                o["telegram_id"],
                confirmation,
                parse_mode="HTML"
            )
            await _post_order_proof(bot, o, " ".join(str(k) for k in keys), product_doc)

            notify_website(
                o.get("telegram_id"),
                "Order completed",
                f"{product_name} · {duration_text} is ready to view.",
                "success",
                f"completed:{oid}",
                oid,
            )

            await log_event(bot,"Service purchase completed",f"🆔 Order: <code>{oid}</code>\n👤 User: <code>{o['telegram_id']}</code>\n📦 {o.get('product_name','Service')} • {o.get('duration','')}\n💳 {payment_method}\n💰 ₹{paid:.2f}\n📈 Profit: ₹{profit:.2f}")
            return True
        except Exception as e:
            orders.update_one({"_id":o["_id"]},{"$set":{"status":"provider_error","provider_error":str(e)[:1000],
                "payment_method":payment_method,"payment_id":payment_id,"updated_at":now()}})
            if notify_failure:
                await bot.send_message(o["telegram_id"],
                    f"⚠️ <b>Payment received, but service generation is temporarily unavailable.</b>\n\n"
                    f"Order: <code>{oid}</code>\n\nYour payment is recorded. Please contact support if the key is not delivered shortly.",parse_mode="HTML")
            notify_website(
                o.get("telegram_id"),
                "Order needs attention",
                "Payment was recorded, but automatic delivery needs support.",
                "warning",
                f"provider_error:{oid}",
                oid,
            )
            return False
    amount=float(o.get("final_amount",o.get("amount",0)))
    orders.update_one({"_id":o["_id"]},{"$set":{"status":"completed","paid_at":now(),"payment_method":payment_method,"payment_id":payment_id,"updated_at":now()}})
    users.update_one({"telegram_id":o["telegram_id"]},{"$set":{"last_service_purchase":now()}})
    reward_referrer(o["telegram_id"],oid,amount)
    pl=plans.find_one({"_id":o.get("plan_id")}) or {}
    product=products.find_one({"_id":o.get("product_id")}) or {}
    value=pl.get("delivery_value") or product.get("delivery_value")
    # This legacy placeholder was an admin hint, not customer content.
    if value == "Configure delivery for this plan with /editplan":
        value = ""
    dtype=pl.get("delivery_type") or product.get("delivery_type")

    # Preserve the exact manually delivered key/value in order history.
    if dtype == "text" and value:
        orders.update_one(
            {"_id": o["_id"]},
            {"$set": {
                "manual_delivery_key": str(value),
                "updated_at": now()
            }}
        )

    if dtype=="file" and value:
        await bot.send_document(o["telegram_id"],value,caption=f"📦 {o['product_name']} • {o.get('duration','')}\nOrder: {oid}")
    elif value:
        await bot.send_message(o["telegram_id"],f"✅ <b>Payment confirmed</b>\n\n📦 <b>{o['product_name']}</b> • {o.get('duration','')}\n\n{value}",parse_mode="HTML")
    else:
        await bot.send_message(o["telegram_id"],f"✅ <b>Payment confirmed</b>\n\nOrder: <code>{oid}</code>\n\nYour service is being processed.",parse_mode="HTML")
    if value:
        await _post_order_proof(bot, o, str(value), product)
    notify_website(
        o.get("telegram_id"),
        "Order completed",
        f"{o.get('product_name','Your order')} · {o.get('duration','Plan')} is ready to view.",
        "success",
        f"completed:{oid}",
        oid,
    )
    await log_event(bot,"Service purchase completed",f"🆔 Order: <code>{oid}</code>\n👤 User: <code>{o['telegram_id']}</code>\n📦 {o.get('product_name','Service')} • {o.get('duration','')}\n💳 {payment_method}\n💰 ₹{amount:.2f}")
    return True
