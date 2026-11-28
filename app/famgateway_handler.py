from datetime import timedelta
from app.db import orders, payments, reseller_payments, users, web_users, wallet_transactions, now, sync_user_wallet, refund_undelivered_order_to_wallet
from app.famgateway import amount_equal, verify_payment, is_payment_success, configured
from app.fulfillment import fulfill_order
from app.logging_utils import log_event
from app.web_notifications import notify_website


def _extract_payload(data):
    if not isinstance(data, dict):
        return {}
    inner = data.get("data")
    if isinstance(inner, dict):
        merged = dict(data)
        merged.update(inner)
        return merged
    return dict(data)


def _matches_expected_amount(record, payload):
    """Check whether the verified payment amount matches either the exact gateway payable
    amount (with paisa) or the base order/topup/upgrade amount."""
    received = payload.get("payable_amount")
    if received in (None, ""):
        received = payload.get("paid_amount")
    if received in (None, ""):
        received = payload.get("amount")

    candidates = []
    for field in ("famgateway_payable_amount", "final_amount", "amount"):
        val = record.get(field)
        if val not in (None, ""):
            candidates.append(val)

    if not candidates:
        return True
    if received in (None, ""):
        return False
    return any(amount_equal(exp, received) for exp in candidates)


async def confirm_famgateway_payment(bot, fam_order_id, data=None):
    payload = _extract_payload(data)
    tx_order_id = str(payload.get("order_id") or fam_order_id or "").strip()
    if not tx_order_id:
        return False, "missing order_id"
    if str(fam_order_id or "").strip() and tx_order_id != str(fam_order_id).strip():
        return False, "order_id mismatch"

    # If the caller did not supply amount details (e.g. partial webhook payload),
    # fetch the authoritative verification response from FamGateway first.
    if payload.get("payable_amount") in (None, "") and payload.get("amount") in (None, "") and payload.get("paid_amount") in (None, ""):
        try:
            verified = await verify_payment(tx_order_id)
            if not is_payment_success(verified):
                return False, "payment not verified by gateway"
            payload = _extract_payload(verified)
        except Exception as exc:
            return False, f"verification error: {exc}"

    utr = str(payload.get("utr") or payload.get("bank_utr") or payload.get("rrn") or "").strip()
    tx_id = str(payload.get("transaction_id") or payload.get("txn_id") or tx_order_id).strip()
    received_val = payload.get("payable_amount", payload.get("paid_amount", payload.get("amount")))

    # 1. Service order payment
    p = payments.find_one({"$or": [{"famgateway_order_id": tx_order_id}, {"order_id": tx_order_id}]})
    if not p:
        legacy_order = orders.find_one({
            "$or": [{"famgateway_order_id": tx_order_id}, {"order_id": tx_order_id}],
            "status": {"$in": ["awaiting_payment", "payment_pending", "created", "cancelled"]},
        })
        if legacy_order:
            payments.update_one(
                {"order_id": legacy_order["order_id"]},
                {"$setOnInsert": {
                    "order_id": legacy_order["order_id"],
                    "famgateway_order_id": legacy_order.get("famgateway_order_id") or tx_order_id,
                    "famgateway_payable_amount": legacy_order.get("famgateway_payable_amount", legacy_order.get("final_amount", legacy_order.get("amount"))),
                    "status": "created",
                    "created_at": legacy_order.get("created_at", now()),
                    "updated_at": now(),
                }},
                upsert=True,
            )
            p = payments.find_one({"order_id": legacy_order["order_id"]})

    if p:
        if p.get("status") in ("paid", "completed", "approved"):
            return True, "already paid"
        oid = p.get("order_id")
        o = orders.find_one({"order_id": oid}) if oid else None
        if not o:
            o = orders.find_one({"famgateway_order_id": tx_order_id})
            if o:
                oid = o.get("order_id")
        if not o:
            return False, "internal order not found"

        if not _matches_expected_amount(p, payload) and not _matches_expected_amount(o, payload):
            expected = p.get("famgateway_payable_amount", o.get("final_amount", o.get("amount")))
            await log_event(
                bot,
                "FamGateway amount mismatch",
                f"🆔 Order: <code>{oid}</code>\nExpected: ₹{expected}\nReceived: ₹{received_val}",
            )
            return False, "amount mismatch"

        if o.get("status") == "completed":
            payments.update_one({"_id": p["_id"]}, {"$set": {"status": "paid", "updated_at": now()}})
            return True, "already paid"

        if o.get("status") != "awaiting_payment":
            orders.update_one(
                {"_id": o["_id"]},
                {"$set": {
                    "status": "awaiting_payment",
                    "payment_status": "verifying",
                    "updated_at": now(),
                }},
            )

        r = payments.update_one(
            {"_id": p["_id"], "status": {"$nin": ["paid", "completed", "approved"]}},
            {"$set": {
                "status": "paid",
                "utr": utr,
                "transaction_id": tx_id,
                "sender_name": payload.get("sender_name", ""),
                "payment_time_ist": payload.get("payment_time_ist", ""),
                "updated_at": now(),
            }},
        )
        if not r.modified_count:
            return True, "already paid"

        orders.update_one(
            {"_id": o["_id"]},
            {"$set": {
                "payment_method": "famgateway",
                "payment_status": "paid",
                "famgateway_utr": utr,
                "famgateway_transaction_id": tx_id,
                "paid_amount": received_val,
                "updated_at": now(),
            }},
        )
        await log_event(
            bot,
            "FamGateway payment confirmed",
            f"🆔 Order: <code>{oid}</code>\n👤 User: <code>{o.get('telegram_id','-')}</code>\n💰 Paid: ₹{received_val}\n🔢 UTR: <code>{utr or '-'}</code>",
        )
        try:
            delivered = await fulfill_order(bot, oid, "famgateway", utr or tx_id or tx_order_id, notify_failure=False)
        except TypeError:
            delivered = await fulfill_order(bot, oid, "famgateway", utr or tx_id or tx_order_id)
        after_o = orders.find_one({"order_id": oid}) or {}
        if not delivered or after_o.get("status") != "completed":
            await refund_undelivered_order_to_wallet(bot, oid, "famgateway")
            return True, "refunded_to_wallet"
        return True, "paid"

    # 2. Wallet top-up
    rtop = reseller_payments.find_one({
        "$and": [
            {"$or": [{"famgateway_order_id": tx_order_id}, {"topup_id": tx_order_id}]},
            {"$or": [{"topup_id": {"$exists": True}}, {"kind": "topup"}]},
        ]
    })
    if rtop:
        topup_id = rtop.get("topup_id") or str(rtop["_id"])
        if rtop.get("status") in ("completed", "approved"):
            return True, "already paid"

        # Prevent duplicate credits if a wallet transaction for this topup_id already exists.
        existing_tx = wallet_transactions.find_one({"topup_id": topup_id, "type": "topup"})
        if existing_tx:
            reseller_payments.update_one(
                {"_id": rtop["_id"]},
                {"$set": {"status": "completed", "updated_at": now()}},
            )
            return True, "already paid"

        if not _matches_expected_amount(rtop, payload):
            expected = rtop.get("famgateway_payable_amount", rtop.get("amount"))
            await log_event(
                bot,
                "FamGateway top-up amount mismatch",
                f"🆔 Top-up: <code>{topup_id}</code>\nExpected: ₹{expected}\nReceived: ₹{received_val}",
            )
            return False, "amount mismatch"

        upd = reseller_payments.update_one(
            {"_id": rtop["_id"], "status": {"$nin": ["paid", "completed", "approved"]}},
            {"$set": {
                "status": "completed",
                "utr": utr,
                "transaction_id": tx_id,
                "paid_amount": float(received_val if received_val not in (None, "") else rtop.get("amount", 0)),
                "completed_at": now(),
                "updated_at": now(),
            }},
        )
        if not upd.modified_count:
            return True, "already paid"

        amount = round(float(rtop.get("amount", 0) or 0), 2)
        tid = rtop.get("telegram_id")
        new_bal = amount
        if tid is not None:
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
        elif rtop.get("web_user_id"):
            web_users.update_one(
                {"_id": rtop["web_user_id"]},
                {"$inc": {"balance": amount}, "$set": {"updated_at": now()}},
            )
            wu = web_users.find_one({"_id": rtop["web_user_id"]}) or {}
            new_bal = round(float(wu.get("balance", 0) or 0), 2)

        if rtop.get("web_user_id") and tid is not None:
            web_users.update_one(
                {"_id": rtop["web_user_id"]},
                {"$set": {"balance": new_bal, "updated_at": now()}},
            )

        wallet_transactions.insert_one({
            "telegram_id": tid,
            "web_user_id": rtop.get("web_user_id"),
            "type": "topup",
            "amount": amount,
            "balance_after": new_bal,
            "topup_id": topup_id,
            "famgateway_order_id": tx_order_id,
            "famgateway_utr": utr,
            "transaction_id": tx_id,
            "source": rtop.get("source", "bot"),
            "created_at": now(),
        })

        if tid is not None and bot is not None:
            try:
                await bot.send_message(
                    tid,
                    f"💰 <b>Wallet credited automatically</b>\n\n"
                    f"Added: <b>₹{amount:.2f}</b>\n"
                    f"New balance: <b>₹{new_bal:.2f}</b>\n\n"
                    f"Payment ID: <code>{topup_id}</code>\n"
                    f"UTR: <code>{utr or '-'}</code>",
                    parse_mode="HTML",
                )
            except Exception as exc:
                print("Could not send topup confirmation message:", exc)

        notify_website(
            tid,
            "Wallet credited",
            f"₹{amount:.2f} was added to your shared wallet. New balance: ₹{new_bal:.2f}.",
            "payment",
            f"topup:{topup_id}",
        )
        await log_event(
            bot,
            "Funds added",
            f"👤 User: <code>{tid}</code>\n💰 Added: ₹{amount:.2f}\n💳 FamGateway: <code>{tx_order_id}</code>\n🔢 UTR: <code>{utr or '-'}</code>",
        )
        return True, "wallet credited"

    # 3. Reseller upgrade
    rup = reseller_payments.find_one({
        "$and": [
            {"$or": [{"famgateway_order_id": tx_order_id}, {"upgrade_id": tx_order_id}]},
            {"$or": [{"upgrade_id": {"$exists": True}}, {"kind": "upgrade"}]},
        ]
    })
    if rup:
        upgrade_id = rup.get("upgrade_id") or str(rup["_id"])
        tid = rup.get("telegram_id")

        if not _matches_expected_amount(rup, payload):
            expected = rup.get("famgateway_payable_amount", rup.get("amount"))
            await log_event(
                bot,
                "FamGateway reseller upgrade amount mismatch",
                f"🆔 Upgrade: <code>{upgrade_id}</code>\nExpected: ₹{expected}\nReceived: ₹{received_val}",
            )
            return False, "amount mismatch"

        upd = reseller_payments.update_one(
            {"_id": rup["_id"], "status": {"$nin": ["completed", "approved"]}},
            {"$set": {
                "status": "completed",
                "utr": utr,
                "transaction_id": tx_id,
                "paid_amount": float(received_val if received_val not in (None, "") else rup.get("amount", 0)),
                "completed_at": now(),
                "updated_at": now(),
            }},
        )

        # Always ensure the user record in both `users` and `web_users` has reseller=True
        # even if a prior partial run marked status="paid" without finishing activation.
        already_reseller = False
        if tid is not None:
            u_curr = users.find_one({"telegram_id": tid}) or {}
            already_reseller = bool(u_curr.get("reseller"))
            users.update_one(
                {"telegram_id": tid},
                {
                    "$set": {
                        "reseller": True,
                        "account_type": "Reseller",
                        "last_service_purchase": now(),
                        "reseller_since": u_curr.get("reseller_since") or now(),
                        "updated_at": now(),
                    },
                    "$setOnInsert": {"created_at": now(), "balance": 0.0},
                },
                upsert=True,
            )
            web_users.update_many(
                {"telegram_id": tid},
                {"$set": {"reseller": True, "account_type": "Reseller", "updated_at": now()}},
            )
        if rup.get("web_user_id"):
            web_users.update_one(
                {"_id": rup["web_user_id"]},
                {"$set": {"reseller": True, "account_type": "Reseller", "updated_at": now()}},
            )

        if not upd.modified_count and already_reseller:
            return True, "already paid"

        if tid is not None and bot is not None:
            try:
                from app.keyboards import main as main_kb
                await bot.send_message(
                    tid,
                    "🎉 <b>Reseller upgrade activated automatically!</b>\n\n"
                    "Your payment has been verified and your reseller account is now active on both the bot and website.",
                    parse_mode="HTML",
                    reply_markup=main_kb(True, True),
                )
            except Exception as exc:
                print("Could not send reseller upgrade confirmation:", exc)

        notify_website(
            tid,
            "Reseller upgrade active",
            "Your reseller account is now active on the bot and website.",
            "success",
            f"reseller:{upgrade_id}",
        )
        await log_event(
            bot,
            "Reseller upgrade completed",
            f"👤 User: <code>{tid}</code>\n💰 ₹{float(rup.get('amount', 0) or 0):.2f}\n💳 FamGateway: <code>{tx_order_id}</code>\n🔢 UTR: <code>{utr or '-'}</code>",
        )
        return True, "reseller activated"

    return False, "unknown payment order"


async def verify_pending_famgateway_payments(bot, lookback_hours: int = 24):
    """Inspect unconfirmed FamGateway orders, wallet top-ups, and reseller upgrades
    and automatically confirm any payment that succeeded on FamGateway."""
    stats = {"checked": 0, "confirmed": 0, "expired": 0, "errors": 0}
    if not configured():
        return stats

    cutoff = now() - timedelta(hours=max(1, int(lookback_hours)))
    pending_statuses = ["created", "pending", "awaiting_payment"]

    # Check service order payments
    order_pay_rows = list(
        payments.find({
            "famgateway_order_id": {"$exists": True, "$ne": ""},
            "status": {"$in": pending_statuses},
            "$or": [
                {"created_at": {"$gte": cutoff}},
                {"updated_at": {"$gte": cutoff}},
            ],
        }).sort("created_at", -1).limit(50)
    )

    # Check wallet top-ups and reseller upgrades (including any stuck in "paid" without completion)
    reseller_pay_rows = list(
        reseller_payments.find({
            "famgateway_order_id": {"$exists": True, "$ne": ""},
            "status": {"$in": pending_statuses + ["paid"]},
            "$or": [
                {"created_at": {"$gte": cutoff}},
                {"updated_at": {"$gte": cutoff}},
                {"created_at": {"$exists": False}},
            ],
        }).sort("created_at", -1).limit(50)
    )

    seen_ids = set()
    for rec in order_pay_rows + reseller_pay_rows:
        fam_oid = str(rec.get("famgateway_order_id") or "").strip()
        if not fam_oid or fam_oid in seen_ids:
            continue
        seen_ids.add(fam_oid)
        stats["checked"] += 1
        try:
            result = await verify_payment(fam_oid)
            status = str(result.get("status") or "").strip().lower()
            if is_payment_success(result):
                ok, msg = await confirm_famgateway_payment(
                    bot,
                    fam_oid,
                    result.get("data") if isinstance(result.get("data"), dict) else result,
                )
                if ok and msg not in ("already paid",):
                    stats["confirmed"] += 1
            elif status == "expired":
                payments.update_many(
                    {"famgateway_order_id": fam_oid, "status": {"$in": pending_statuses}},
                    {"$set": {"status": "expired", "updated_at": now()}},
                )
                orders.update_many(
                    {"famgateway_order_id": fam_oid, "status": "awaiting_payment"},
                    {"$set": {"payment_status": "expired", "updated_at": now()}},
                )
                reseller_payments.update_many(
                    {"famgateway_order_id": fam_oid, "status": {"$in": pending_statuses}},
                    {"$set": {"status": "expired", "updated_at": now()}},
                )
                stats["expired"] += 1
        except Exception as exc:
            stats["errors"] += 1
            print(f"Background FamGateway check error ({fam_oid}):", exc)

    return stats
