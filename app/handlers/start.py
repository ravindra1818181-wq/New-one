import html
import asyncio
from datetime import timedelta

from aiogram import Router, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from app.db import users, orders, now, settings, wallet_transactions, support_tickets, binance_payments, sync_user_wallet
from app.config import STORE_NAME, SUPPORT_USERNAME, DEFAULT_LOG_CHANNEL_LINK, ADMIN_IDS
from app.keyboards import main, profile as profile_kb, support as support_kb, howto, referral as referral_kb, wallet as wallet_kb, orders_actions, force_channel, add_fund
from app.logging_utils import get_setting, set_setting, log_event
from app.ui import page, button_text, all_admin_ids, page_title_html

from app.states import TicketCreate, WalletTopup

router=Router()

def setting(key, default=None):
    return get_setting(key, default)

async def force_channel_ok(bot, user_id):
    # Mandatory for every account, including existing users and admins.
    # The original configured channel and the proof channel must both be joined.
    required = [
        (setting("force_channel_id", None), setting("force_channel_link", "https://t.me/happy_key_official")),
        (-1004305854330, "https://t.me/+cMwjhtly7etlMTM1"),
    ]
    for channel_id, _link in required:
        if not channel_id:
            return False
        try:
            member = await bot.get_chat_member(chat_id=channel_id, user_id=user_id)
            if not (member.status in {"creator", "administrator", "member"} or bool(getattr(member, "is_member", False))):
                return False
        except Exception as exc:
            print(f"Force channel membership check ({channel_id}):", exc)
            return False
    return True

async def force_gate(m):
    if await force_channel_ok(m.bot, m.from_user.id):
        return True
    links = [
        (setting("force_channel_link", "https://t.me/happy_key_official"), "📢 Join Official Channel"),
        ("https://t.me/+cMwjhtly7etlMTM1", "🧾 Join Order Proofs Channel"),
    ]
    await m.answer(
        "🔒 <b>CHANNEL JOIN REQUIRED</b>\n\n"
        "Please join both required channels first.\n\n"
        "After joining, tap <b>✅ Verify Membership</b> to continue.\n\n"
        "👤 <b>Owner:</b> @happy_huu",
        reply_markup=force_channel(links), parse_mode="HTML")
    return False

def reseller_enabled():
    return bool(setting("reseller_enabled", True))

def is_reseller(uid):
    u=users.find_one({"telegram_id":uid},{"reseller":1})
    return bool(u and u.get("reseller"))

async def render_home(target):
    pg = page("home")
    text = f"{page_title_html('home', 'HAPPY KEY BOT', '🛍️')}\n\n{pg.get('description','')}"
    await target.edit_text(
        text,
        reply_markup=main(reseller_enabled(), is_reseller(target.chat.id)),
        parse_mode="HTML",
    )

@router.message(CommandStart())
async def start(m:Message):
    if users.find_one({"telegram_id":m.from_user.id,"blocked":True}):
        return await m.answer("🚫 Your account is blocked. Please contact support.")
    existing = users.find_one({"telegram_id":m.from_user.id})
    referral_id = None
    parts = (m.text or "").split(maxsplit=1)
    start_payload = parts[1].strip() if len(parts) == 2 else ""
    if start_payload.startswith("ref_"):
        try:
            candidate = int(start_payload[4:])
            if candidate != m.from_user.id:
                referral_id = candidate
        except ValueError:
            pass
    insert_fields = {"telegram_id":m.from_user.id,"created_at":now(),"balance":0.0,"reseller":False}
    if not existing and referral_id:
        insert_fields["referred_by"] = referral_id
    result=users.update_one({"telegram_id":m.from_user.id},
      {"$set":{"username":m.from_user.username or "","first_name":m.from_user.first_name or "","updated_at":now()},
       "$setOnInsert":insert_fields},
      upsert=True)
    if not existing and result.upserted_id:
        await log_event(m.bot, "New user joined", f"👤 {m.from_user.full_name}\n🆔 <code>{m.from_user.id}</code>\n🔗 @{m.from_user.username or '-'}")
    if start_payload.startswith("product_"):
        users.update_one(
            {"telegram_id":m.from_user.id},
            {"$set":{"pending_start_payload":start_payload,"updated_at":now()}},
        )
    if not await force_gate(m):
        return
    users.update_one({"telegram_id":m.from_user.id},{"$set":{"force_channel_verified":True,"updated_at":now()}})
    if start_payload.startswith("product_"):
        api_service_id = start_payload[len("product_"):].strip()
        users.update_one(
            {"telegram_id":m.from_user.id},
            {"$unset":{"pending_start_payload":""},"$set":{"updated_at":now()}},
        )
        from app.handlers.shop import send_api_service_plans
        await send_api_service_plans(
            m.bot, m.chat.id, m.from_user.id, api_service_id
        )
        return
    pg = page("home")
    await m.answer(
        f"{page_title_html('home', 'HAPPY KEY BOT', '🛍️')}\n\n{pg.get('description','')}",
        reply_markup=main(reseller_enabled(), is_reseller(m.from_user.id)),parse_mode="HTML")

@router.callback_query(F.data=="verify_force_channel")
async def verify_force_channel(c):
    ok = await force_channel_ok(c.bot, c.from_user.id)
    if not ok:
        return await c.answer("❌ Please join both required channels first.", show_alert=True)
    users.update_one({"telegram_id":c.from_user.id},{"$set":{"force_channel_verified":True,"updated_at":now()}})
    user_doc = users.find_one({"telegram_id":c.from_user.id}, {"pending_start_payload":1}) or {}
    pending_payload = str(user_doc.get("pending_start_payload") or "").strip()
    users.update_one({"telegram_id":c.from_user.id},{"$unset":{"pending_start_payload":""},"$set":{"updated_at":now()}})
    await c.message.edit_text(
        "✅ <b>Membership verified!</b>\n\nWelcome to Happy Key Bot. You can now use the bot.",
        reply_markup=main(reseller_enabled(), is_reseller(c.from_user.id)), parse_mode="HTML")
    await log_event(c.bot,"Force-channel verified",f"👤 <code>{c.from_user.id}</code> @{c.from_user.username or '-'}")
    if pending_payload.startswith("product_"):
        from app.handlers.shop import send_api_service_plans
        await send_api_service_plans(c.bot, c.message.chat.id, c.from_user.id, pending_payload[len("product_"):].strip())
    await c.answer("Verified!")

@router.callback_query(F.data=="home")
async def home(c): await render_home(c.message); await c.answer()

@router.callback_query(F.data=="profile")
async def profile(c):
    u = users.find_one({"telegram_id": c.from_user.id}) or {}

    # Dynamic user information
    name = u.get("first_name") or c.from_user.first_name or "User"
    username = c.from_user.username or u.get("username") or "not set"
    chat_id = c.from_user.id
    balance = float(u.get("balance", 0) or 0)

    # User joining date
    joined = u.get("created_at")
    join_date = joined.strftime("%d/%m/%Y") if hasattr(joined, "strftime") else "-"

    # Count only COMPLETED orders dynamically
    total_orders = orders.count_documents({
        "telegram_id": c.from_user.id,
        "status": "completed"
    })

    text = (
        "• <b>User Account Information</b>\n"
        "________________________________________________\n\n"
        "—\n\n"
        f"├ <tg-emoji emoji-id='4967667085606912536'>🧑</tg-emoji> <b>Name:</b> {name}\n"
        f"├ <tg-emoji emoji-id='5334890573281114250'>🆔</tg-emoji> <b>Username:</b> {username}\n"
        f"├ <tg-emoji emoji-id='5334890573281114250'>🆔</tg-emoji> <b>Chat ID:</b> <code>{chat_id}</code>\n\n"
        "________________________________________________\n\n"
        "—\n\n"
        f"├ <tg-emoji emoji-id='5350452584119279096'>💰</tg-emoji> <b>Balance:</b> {balance:.2f} INR\n\n"
        "________________________________________________\n\n"
        "—\n\n"
        f"├ <tg-emoji emoji-id='5382194935057372936'>⏱️</tg-emoji> <b>Date:</b> {join_date}\n"
        f"├ <tg-emoji emoji-id='5258134813302332906'>📦</tg-emoji> <b>Total Order:</b> {total_orders}\n\n"
        "________________________________________________\n\n"
        "—"
    )

    await c.message.edit_text(
        text,
        reply_markup=profile_kb(bool(u.get("reseller"))),
        parse_mode="HTML"
    )
    await c.answer()


@router.callback_query(F.data=="ludo_spin")
async def ludo_spin(c):
    """Allow one Ludo spin every 24 hours and credit the configured prize."""
    uid = c.from_user.id
    current = now()
    cutoff = current - timedelta(hours=24)

    # Reserve the daily spin atomically so rapid double-clicks cannot create
    # two rewards for the same user.
    reserved = users.update_one(
        {
            "telegram_id": uid,
            "$or": [
                {"last_ludo_spin_at": {"$exists": False}},
                {"last_ludo_spin_at": {"$lte": cutoff}},
            ],
        },
        {"$set": {"last_ludo_spin_at": current, "updated_at": current}},
    )
    if reserved.modified_count != 1:
        user = users.find_one({"telegram_id": uid}, {"last_ludo_spin_at": 1}) or {}
        last = user.get("last_ludo_spin_at")
        if last is not None:
            if getattr(last, "tzinfo", None) is None:
                last = last.replace(tzinfo=now().tzinfo)
            remaining = max(timedelta(0), (last + timedelta(hours=24)) - now())
            total = int(remaining.total_seconds())
            hours, rem = divmod(total, 3600)
            minutes, seconds = divmod(rem, 60)
            countdown = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        else:
            countdown = "24:00:00"
        denied = page("ludo_denied").get("description", "🚫 Access denied.\n\nNext spin in: {countdown}")
        denied = denied.replace("{countdown}", countdown)
        import html as html_lib
        import re as re_lib
        alert_text = re_lib.sub(r"<tg-emoji[^>]*>(.*?)</tg-emoji>", r"\1", denied, flags=re_lib.S)
        alert_text = html_lib.unescape(re_lib.sub(r"<[^>]+>", "", alert_text))
        return await c.answer(alert_text, show_alert=True)

    rewards = setting("ludo_prizes_inr", {str(i): 0 for i in range(1, 7)})
    if not isinstance(rewards, dict):
        rewards = {str(i): 0 for i in range(1, 7)}

    def prize_for(number):
        try:
            return max(0.0, float(rewards.get(str(number), 0) or 0))
        except (TypeError, ValueError):
            return 0.0

    await c.answer("🎲 Rolling the dice…")
    dice = await c.bot.send_dice(uid, emoji="🎲")
    value = int(getattr(getattr(dice, "dice", None), "value", 0) or 0)
    prize = prize_for(value)

    await asyncio.sleep(4)

    if prize > 0:
        users.update_one(
            {"telegram_id": uid},
            {"$inc": {"balance": prize}, "$set": {"updated_at": now()}},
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
        msg = page("ludo_result").get("description", "🎲 <b>You rolled {value}!</b>\n\n🎁 Prize: <b>₹{prize:.2f}</b>\n💰 Balance: <b>₹{balance:.2f}</b>")
        msg = msg.format(value=value, prize=prize, balance=balance)
    else:
        msg = (
            f"🎲 <b>You rolled {value}!</b>\n\n"
            "No prize is configured for this number yet."
        )
    await c.message.answer(msg, parse_mode="HTML")

@router.callback_query(F.data=="addfund")
async def addfund_page(c):
    u = users.find_one({"telegram_id": c.from_user.id}, {"balance": 1}) or {}
    balance = float(u.get("balance", 0) or 0)
    pg = page("addfund")
    description = str(pg.get("description", "Choose a payment method below."))
    await c.message.edit_text(
        f"{page_title_html('addfund', 'ADD FUND', '💰')}\n\n"
        f"💳 <b>Current Balance:</b> ₹{balance:.2f}\n\n"
        f"{description}",
        reply_markup=add_fund(),
        parse_mode="HTML",
    )
    await c.answer()

@router.callback_query(F.data=="addbalance")
async def addbalance_legacy(c, state:FSMContext):
    # Wallet and top-up are available to every registered user.
    u = users.find_one({"telegram_id": c.from_user.id}, {"balance": 1}) or {}
    balance = float(u.get("balance", 0) or 0)
    pg = page("addfund")
    description = str(pg.get("description", "Choose a payment method below."))
    await c.message.edit_text(
        f"{page_title_html('addfund', 'ADD FUND', '💰')}\n\n"
        f"💳 <b>Current Balance:</b> ₹{balance:.2f}\n\n"
        f"{description}",
        reply_markup=add_fund(),
        parse_mode="HTML",
    )
    await c.answer()

@router.callback_query(F.data=="create_ticket")
async def create_ticket(c, state:FSMContext):
    await state.set_state(TicketCreate.message)
    await c.message.answer(
        "🎫 <b>Create Support Ticket</b>\n\nPlease describe your issue in one message.",
        parse_mode="HTML",
    )
    await c.answer()

@router.message(TicketCreate.message)
async def ticket_message(m:Message, state:FSMContext):
    text=(m.text or m.caption or "").strip()
    if not text:
        return await m.answer("Please send your issue as text.")
    ticket_id="TKT-"+__import__("uuid").uuid4().hex[:8].upper()
    support_tickets.insert_one({
        "ticket_id": ticket_id,
        "telegram_id": m.from_user.id,
        "username": m.from_user.username or "",
        "name": m.from_user.full_name,
        "message": text,
        "status": "open",
        "created_at": now(),
        "updated_at": now(),
    })
    await state.clear()
    await m.answer(
        f"🎫 <b>Ticket Created</b>\n\nTicket ID: <code>{ticket_id}</code>\n\n"
        "Our admin will review your ticket and reply here.",
        parse_mode="HTML",
    )
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Reply", callback_data=f"ticket_reply:{ticket_id}", style="primary"),
         InlineKeyboardButton(text="🔴 Close", callback_data=f"ticket_close:{ticket_id}", style="danger")]
    ])
    for admin_id in all_admin_ids(ADMIN_IDS):
        try:
            await m.bot.send_message(
                admin_id,
                f"🎫 <b>NEW SUPPORT TICKET</b>\n\n"
                f"ID: <code>{ticket_id}</code>\n"
                f"User: <code>{m.from_user.id}</code>\n"
                f"@{m.from_user.username or '-'}\n\n"
                f"{html.escape(text)}",
                parse_mode="HTML", reply_markup=markup,
            )
        except Exception:
            pass

@router.callback_query(F.data.in_({"support","help"}))
async def support_page(c):
    pg=page("support")
    text=("━━━━━━━━━━━━━━━━━━━━\n\n"
          f"{page_title_html('support', 'OFFICIAL SUPPORT CENTER', '❓')}\n\n"
          "━━━━━━━━━━━━━━━━━━━━\n\n"
          f"{pg.get('description','')}\n\n"
          "━━━━━━━━━━━━━━━━━━━━\n\n"
          "<i>Click the button below to start a chat:</i>")
    await c.message.edit_text(text,reply_markup=support_kb(),parse_mode="HTML"); await c.answer()

@router.callback_query(F.data=="howto")
async def how_to(c):
    pg=page("howto")
    text=(page_title_html("howto", "How to Buy — Happy Key Bot", "📖")+"\n\n"
          +str(pg.get("description","")))
    await c.message.edit_text(text,reply_markup=howto(setting("tutorial_url","")),parse_mode="HTML"); await c.answer()

@router.callback_query(F.data=="referral")
async def referral(c):
    u = users.find_one({"telegram_id":c.from_user.id}) or {}
    credit = float(u.get("referral_credit", 0))
    pg=page("referral")
    await c.message.edit_text(
      f"{page_title_html('referral', 'REFER AND EARN', '🎁')}\n\n{pg.get('description','')}\n\n"
      f"💰 Available referral credit: <b>₹{credit:.2f}</b>\n\nYour referral ID: <code>{c.from_user.id}</code>",
      reply_markup=referral_kb(),parse_mode="HTML"); await c.answer()

@router.callback_query(F.data=="refshare")
async def refshare(c):
    me=await c.bot.get_me()
    link=f"https://t.me/{me.username}?start=ref_{c.from_user.id}"
    await c.message.answer(f"📤 <b>Your referral link</b>\n\n<code>{link}</code>",parse_mode="HTML"); await c.answer()

@router.callback_query(F.data=="orders")
async def order_history(c):
    # Last 10 completed / cancelled / expired orders.
    query = {
        "telegram_id": c.from_user.id,
        "$or": [
            {"status": "completed"},
            {"status": "cancelled"},
            {"status": "expired"},
            {"payment_status": "expired"},
        ]
    }

    rows = list(
        orders.find(query)
        .sort("created_at", -1)
        .limit(10)
    )

    # Telegram custom emojis.
    completed_icon = '<tg-emoji emoji-id="6123169616450555342">✅</tg-emoji>'
    failed_icon = '<tg-emoji emoji-id="6147483937414323172">❌</tg-emoji>'
    duration_icon = '<tg-emoji emoji-id="5382194935057372936">⏱</tg-emoji>'
    price_icon = '<tg-emoji emoji-id="5350452584119279096">💰</tg-emoji>'
    key_icon = '<tg-emoji emoji-id="6176966310920983412">🔑</tg-emoji>'
    date_icon = '<tg-emoji emoji-id="5274055917766202507">📅</tg-emoji>'

    def safe(v):
        return html.escape(str(v if v is not None else ""))

    def money(v):
        try:
            n = float(v or 0)
            return f"₹{n:.0f}" if n.is_integer() else f"₹{n:.2f}"
        except Exception:
            return f"₹{safe(v)}"

    def completed_time(o):
        dt = o.get("paid_at") or o.get("completed_at") or o.get("updated_at")
        if not hasattr(dt, "strftime"):
            return None

        try:
            if getattr(dt, "tzinfo", None) is None:
                dt = dt + timedelta(hours=5, minutes=30)
            else:
                dt = dt.astimezone()
        except Exception:
            pass

        text = dt.strftime("%d %b %Y, %I:%M %p")
        text = text.replace(", 0", ", ")
        return text

    def delivered_keys(o):
        keys = o.get("api_keys")

        if isinstance(keys, (list, tuple)):
            vals = [str(x).strip() for x in keys if str(x).strip()]
            if vals:
                return " • ".join(vals)

        if keys:
            return str(keys).strip()

        manual = o.get("manual_delivery_key")
        if manual:
            return str(manual).strip()

        return None

    lines = []

    for i, o in enumerate(rows, 1):
        raw_status = str(o.get("status") or "").lower()
        payment_status = str(o.get("payment_status") or "").lower()

        if raw_status == "completed":
            status = "Completed"
            status_icon = completed_icon
        elif raw_status == "expired" or payment_status == "expired":
            status = "Expired"
            status_icon = failed_icon
        else:
            status = "Cancelled"
            status_icon = failed_icon

        product = safe(o.get("product_name") or "Product")
        duration = safe(o.get("duration") or "Plan")
        price = money(o.get("final_amount", o.get("amount", 0)))

        lines.append(
            f"{i}. {status_icon} <b>{product}</b>\n"
            f"   {duration_icon} {duration} • {price_icon} {price} • {status}"
        )

        if status == "Completed":
            key = delivered_keys(o)
            if key:
                lines.append(f"   {key_icon} <code>{safe(key)}</code>")

            finished = completed_time(o)
            if finished:
                lines.append(f"   {date_icon} {safe(finished)}")

        lines.append("")

    separator = "━━━━━━━━━━━━━━━━━━━━━━━━"

    if rows:
        body = "\n".join(lines).rstrip()
        text = (
            f"{separator}\n"
            f"<tg-emoji emoji-id=\"5258134813302332906\">📦</tg-emoji> <b>MY ORDERS (last 10)</b>\n"
            f"{separator}\n\n"
            f"{body}\n\n"
            f"{separator}"
        )
    else:
        text = (
            f"{separator}\n"
            f"<tg-emoji emoji-id=\"5258134813302332906\">📦</tg-emoji> <b>MY ORDERS (last 10)</b>\n"
            f"{separator}\n\n"
            "You don't have any completed, cancelled or expired orders yet.\n\n"
            f"{separator}"
        )

    await c.message.edit_text(
        text,
        reply_markup=orders_actions(),
        parse_mode="HTML"
    )
    await c.answer()

@router.callback_query(F.data=="reseller")
async def reseller_page(c):
    if not reseller_enabled():
        return await c.answer("Reseller registration is currently disabled.",show_alert=True)
    u=users.find_one({"telegram_id":c.from_user.id}) or {}
    if u.get("reseller"):
        text=("💎 <b>RESELLER ACCOUNT</b>\n\n"
              "━━━━━━━━━━━━━━━━━━━━\n\n"
              "🔥 <b>Benefits:</b>\n\n"
              "• Special reseller prices on ALL products\n\n"
              "• Priority support\n\n"
              "• Balance tracking dashboard\n\n"
              f"💰 <b>Wallet Balance:</b> ₹{float(u.get('balance',0)):.2f}\n\n"
              "━━━━━━━━━━━━━━━━━━━━")
        from app.keyboards import wallet as wallet_kb
        return await c.message.edit_text(text,reply_markup=wallet_kb(),parse_mode="HTML")
    pg=page("reseller")
    text=(
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"<b>{pg.get('title','UPGRADE TO RESELLER')}</b>\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{pg.get('description','')}\n\n"
        "Ready to upgrade? 👇"
    )
    from app.keyboards import reseller_menu
    await c.message.edit_text(text,reply_markup=reseller_menu(),parse_mode="HTML");await c.answer()

@router.callback_query(F.data=="wallet")
async def wallet_page(c):
    u=users.find_one({"telegram_id":c.from_user.id})
    if not u: return await c.answer("User account not found. Send /start and try again.",show_alert=True)
    price_note = "reseller prices" if u.get("reseller") else "normal prices"
    await c.message.edit_text(f"💰 <b>MY WALLET</b>\n\nBalance: <b>₹{float(u.get('balance',0)):.2f}</b>\n\nUse your balance to buy services at {price_note}.",reply_markup=wallet_kb(),parse_mode="HTML"); await c.answer()

@router.callback_query(F.data=="wallethistory")
async def wallet_history(c):
    rows=list(
        wallet_transactions.find({"telegram_id":c.from_user.id})
        .sort("created_at",-1)
        .limit(30)
    )
    if not rows:
        text=(
            "📜 <b>WALLET HISTORY</b>\n\n"
            "No wallet transactions yet."
        )
    else:
        lines=[]
        for tx in rows:
            amount=float(tx.get("amount",0))
            sign="+" if amount >= 0 else "-"
            kind={
                "topup":"Wallet top-up",
                "purchase":"Service purchase",
                "purchase_refund":"Purchase refund",
                "referral_reward":"Referral reward",
                "admin_add":"Admin credit",
                "admin_deduct":"Admin debit",
                "admin_credit":"Admin credit",
                "admin_debit":"Admin debit",
                "ludo_reward":"Ludo spin reward",
            }.get(tx.get("type",""),str(tx.get("type","")).replace("_"," ").title())
            stamp=tx.get("created_at")
            date=stamp.strftime("%d/%m/%Y %H:%M") if hasattr(stamp,"strftime") else "-"
            reference=tx.get("order_id") or tx.get("topup_id")
            suffix=f"\n  <code>{reference}</code>" if reference else ""
            lines.append(f"{sign}₹{abs(amount):.2f} — <b>{kind}</b>\n  {date}{suffix}")
        text="📜 <b>WALLET HISTORY</b>\n\n"+"\n\n".join(lines)

    await c.message.edit_text(text,reply_markup=wallet_kb(),parse_mode="HTML")
    await c.answer()
