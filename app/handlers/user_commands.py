import asyncio
import html
from datetime import timedelta

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.db import users, orders, wallet_transactions, now, sync_user_wallet
from app.keyboards import (
    profile as profile_kb,
    support as support_kb,
    referral as referral_kb,
    add_fund,
)
from app.ui import page, page_title_html
from app.logging_utils import get_setting
from app.config import SUPPORT_USERNAME

from app.handlers.shop import category_menu

router = Router()


def setting(key, default=None):
    return get_setting(key, default)


@router.message(Command("shop"))
async def cmd_shop(m: Message):
    await m.answer(
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<tg-emoji emoji-id=\"6093562529978522804\">🛒</tg-emoji> <b>SHOP CATEGORIES</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Choose a category 👇",
        reply_markup=category_menu(),
        parse_mode="HTML",
    )


@router.message(Command("profile"))
async def cmd_profile(m: Message):
    u = users.find_one({"telegram_id": m.from_user.id}) or {}

    name = u.get("first_name") or m.from_user.first_name or "User"
    username = m.from_user.username or u.get("username") or "not set"
    chat_id = m.from_user.id
    balance = float(u.get("balance", 0) or 0)

    joined = u.get("created_at")
    join_date = (
        joined.strftime("%d/%m/%Y")
        if hasattr(joined, "strftime")
        else "-"
    )

    total_orders = orders.count_documents({
        "telegram_id": m.from_user.id,
        "status": "completed",
    })

    text = (
        "• <b>User Account Information</b>\n"
        "________________________________________________\n\n"
        "—\n\n"
        f"├ 🧑 <b>Name:</b> {html.escape(str(name))}\n"
        f"├ 🆔 <b>Username:</b> {html.escape(str(username))}\n"
        f"├ 🆔 <b>Chat ID:</b> <code>{chat_id}</code>\n\n"
        "________________________________________________\n\n"
        "—\n\n"
        f"├ 💰 <b>Balance:</b> {balance:.2f} INR\n\n"
        "________________________________________________\n\n"
        "—\n\n"
        f"├ ⏱️ <b>Date:</b> {join_date}\n"
        f"├ 📦 <b>Total Order:</b> {total_orders}\n\n"
        "________________________________________________\n\n"
        "—"
    )

    await m.answer(
        text,
        reply_markup=profile_kb(bool(u.get("reseller"))),
        parse_mode="HTML",
    )


@router.message(Command("balance"))
async def cmd_balance(m: Message):
    u = users.find_one(
        {"telegram_id": m.from_user.id},
        {"balance": 1},
    ) or {}

    balance = float(u.get("balance", 0) or 0)

    await m.answer(
        "━━━━━━━━━━━━━━━━━━━━\n"
        "💰 <b>YOUR BALANCE</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💳 Available Balance: <b>₹{balance:.2f}</b>\n\n"
        "Use /addfund to add money.",
        parse_mode="HTML",
    )


@router.message(Command("addfund"))
async def cmd_addfund(m: Message):
    u = users.find_one(
        {"telegram_id": m.from_user.id},
        {"balance": 1},
    ) or {}

    balance = float(u.get("balance", 0) or 0)

    pg = page("addfund")
    description = str(
        pg.get(
            "description",
            "Choose a payment method below.",
        )
    )

    await m.answer(
        f"{page_title_html('addfund', 'ADD FUND', '💰')}\n\n"
        f"💳 <b>Current Balance:</b> ₹{balance:.2f}\n\n"
        f"{description}",
        reply_markup=add_fund(),
        parse_mode="HTML",
    )


@router.message(Command("history"))
async def cmd_history(m: Message):
    query = {
        "telegram_id": m.from_user.id,
        "$or": [
            {"status": "completed"},
            {"status": "cancelled"},
            {"status": "expired"},
            {"payment_status": "expired"},
        ],
    }

    rows = list(
        orders.find(query)
        .sort("created_at", -1)
        .limit(10)
    )

    def safe(v):
        return html.escape(str(v if v is not None else ""))

    def money(v):
        try:
            n = float(v or 0)
            return f"₹{n:.0f}" if n.is_integer() else f"₹{n:.2f}"
        except Exception:
            return f"₹{safe(v)}"

    lines = []

    for i, o in enumerate(rows, 1):
        raw_status = str(o.get("status") or "").lower()
        payment_status = str(
            o.get("payment_status") or ""
        ).lower()

        if raw_status == "completed":
            status = "Completed"
            icon = "✅"
        elif raw_status == "expired" or payment_status == "expired":
            status = "Expired"
            icon = "❌"
        else:
            status = "Cancelled"
            icon = "❌"

        product = safe(o.get("product_name") or "Product")
        duration = safe(o.get("duration") or "Plan")
        price = money(
            o.get("final_amount", o.get("amount", 0))
        )

        lines.append(
            f"{i}. {icon} <b>{product}</b>\n"
            f"   ⏱️ {duration} • 💰 {price} • {status}"
        )

        if status == "Completed":
            keys = o.get("api_keys")

            if isinstance(keys, (list, tuple)):
                vals = [
                    str(x).strip()
                    for x in keys
                    if str(x).strip()
                ]
                key_text = " • ".join(vals)
            elif keys:
                key_text = str(keys).strip()
            else:
                key_text = o.get("manual_delivery_key")

            if key_text:
                lines.append(
                    f"   🔑 <code>{safe(key_text)}</code>"
                )

            dt = (
                o.get("paid_at")
                or o.get("completed_at")
                or o.get("updated_at")
            )

            if hasattr(dt, "strftime"):
                try:
                    if getattr(dt, "tzinfo", None) is None:
                        dt = dt + timedelta(
                            hours=5,
                            minutes=30,
                        )
                    finished = dt.strftime(
                        "%d %b %Y, %I:%M %p"
                    ).replace(", 0", ", ")
                    lines.append(
                        f"   📅 {safe(finished)}"
                    )
                except Exception:
                    pass

        lines.append("")

    separator = "━━━━━━━━━━━━━━━━━━━━━━━━"

    if rows:
        text = (
            f"{separator}\n"
            "<tg-emoji emoji-id=\"5258134813302332906\">📦</tg-emoji> <b>MY ORDERS (last 10)</b>\n"
            f"{separator}\n\n"
            + "\n".join(lines).rstrip()
            + f"\n\n{separator}"
        )
    else:
        text = (
            f"{separator}\n"
            "<tg-emoji emoji-id=\"5258134813302332906\">📦</tg-emoji> <b>MY ORDERS (last 10)</b>\n"
            f"{separator}\n\n"
            "You don't have any completed, cancelled "
            "or expired orders yet.\n\n"
            f"{separator}"
        )

    await m.answer(
        text,
        parse_mode="HTML",
    )


@router.message(Command("referral"))
async def cmd_referral(m: Message):
    u = users.find_one(
        {"telegram_id": m.from_user.id}
    ) or {}

    credit = float(
        u.get("referral_credit", 0) or 0
    )

    pg = page("referral")

    await m.answer(
        f"{page_title_html('referral', 'REFER AND EARN', '🎁')}\n\n"
        f"{pg.get('description', '')}\n\n"
        f"💰 Available referral credit: "
        f"<b>₹{credit:.2f}</b>\n\n"
        f"Your referral ID: "
        f"<code>{m.from_user.id}</code>",
        reply_markup=referral_kb(),
        parse_mode="HTML",
    )


@router.message(Command("ludospin"))
async def cmd_ludospin(m: Message):
    uid = m.from_user.id
    current = now()
    cutoff = current - timedelta(hours=24)

    reserved = users.update_one(
        {
            "telegram_id": uid,
            "$or": [
                {"last_ludo_spin_at": {"$exists": False}},
                {"last_ludo_spin_at": {"$lte": cutoff}},
            ],
        },
        {
            "$set": {
                "last_ludo_spin_at": current,
                "updated_at": current,
            }
        },
    )

    if reserved.modified_count != 1:
        user = users.find_one(
            {"telegram_id": uid},
            {"last_ludo_spin_at": 1},
        ) or {}

        last = user.get("last_ludo_spin_at")

        if last is not None:
            if getattr(last, "tzinfo", None) is None:
                last = last.replace(tzinfo=now().tzinfo)

            remaining = max(
                timedelta(0),
                (last + timedelta(hours=24)) - now(),
            )

            total = int(remaining.total_seconds())
            hours, rem = divmod(total, 3600)
            minutes, seconds = divmod(rem, 60)
            countdown = (
                f"{hours:02d}:"
                f"{minutes:02d}:"
                f"{seconds:02d}"
            )
        else:
            countdown = "24:00:00"

        denied = page("ludo_denied").get(
            "description",
            "🚫 Access denied.\n\n"
            "Next spin in: {countdown}",
        )

        denied = denied.replace(
            "{countdown}",
            countdown,
        )

        return await m.answer(
            denied,
            parse_mode="HTML",
        )

    rewards = setting(
        "ludo_prizes_inr",
        {str(i): 0 for i in range(1, 7)},
    )

    if not isinstance(rewards, dict):
        rewards = {
            str(i): 0
            for i in range(1, 7)
        }

    await m.answer("🎲 <b>Rolling the dice…</b>", parse_mode="HTML")

    dice = await m.bot.send_dice(
        uid,
        emoji="🎲",
    )

    value = int(
        getattr(
            getattr(dice, "dice", None),
            "value",
            0,
        ) or 0
    )

    try:
        prize = max(
            0.0,
            float(rewards.get(str(value), 0) or 0),
        )
    except (TypeError, ValueError):
        prize = 0.0

    await asyncio.sleep(4)

    if prize > 0:
        users.update_one(
            {"telegram_id": uid},
            {
                "$inc": {"balance": prize},
                "$set": {"updated_at": now()},
            },
        )
        balance = sync_user_wallet(uid)

        wallet_transactions.insert_one({
            "telegram_id": uid,
            "type": "ludo_reward",
            "amount": prize,
            "balance_after": balance,
            "ludo_result": value,
            "created_at": now(),
        })

        msg = page("ludo_result").get(
            "description",
            "🎲 <b>You rolled {value}!</b>\n\n"
            "🎁 Prize: <b>₹{prize:.2f}</b>\n"
            "💰 Balance: <b>₹{balance:.2f}</b>",
        )

        msg = msg.format(
            value=value,
            prize=prize,
            balance=balance,
        )
    else:
        msg = (
            f"🎲 <b>You rolled {value}!</b>\n\n"
            "No prize is configured for this number yet."
        )

    await m.answer(
        msg,
        parse_mode="HTML",
    )


@router.message(Command("support"))
async def cmd_support(m: Message):
    pg = page("support")

    text = (
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{page_title_html('support', 'OFFICIAL SUPPORT CENTER', '❓')}\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{pg.get('description', '')}\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>Click the button below to start a chat:</i>"
    )

    await m.answer(
        text,
        reply_markup=support_kb(),
        parse_mode="HTML",
    )
