import json, hmac, hashlib
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
from aiogram.types import Update
from app.db import users, products, plans, orders, payments, settings, ping
import os
from app.famgateway import verify_webhook, verify_payment, amount_equal, is_payment_success
from app.famgateway_handler import confirm_famgateway_payment
from app.fulfillment import fulfill_order
from app.logging_utils import log_event

app=FastAPI(title="Happy Key Bot Power Admin")
DASHBOARD_TOKEN=os.getenv("ADMIN_DASHBOARD_TOKEN","")
def dashboard_guard(request):
    if DASHBOARD_TOKEN and not hmac.compare_digest(request.headers.get("X-Admin-Token",""), DASHBOARD_TOKEN):
        raise HTTPException(401,"Admin dashboard authentication required")

@app.get("/", response_class=HTMLResponse)
def dashboard(request:Request):
    dashboard_guard(request)
    ping()
    paid=list(orders.find({"status":"completed"}))
    revenue=sum(float(x.get("final_amount",x.get("amount",0))) for x in paid)
    api_services=products.count_documents({"api_service_id":{"$exists":True,"$ne":""}})
    fampay=orders.count_documents({"payment_method":"famgateway"})
    pending=orders.count_documents({"status":{"$in":["awaiting_payment","payment_pending"]}})
    profit=sum(float(x.get("profit_amount",0)) for x in paid)
    aditya_balance=settings.find_one({"key":"aditya_balance"})
    aditya_balance_value=aditya_balance.get("value") if aditya_balance else "-"
    return f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Happy Key Bot • Power Admin</title>
<style>
body{{font-family:Inter,system-ui;margin:0;background:#0b1020;color:#eaf0ff}}.wrap{{max-width:1200px;margin:auto;padding:28px}}
h1{{font-size:30px}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}}
.card{{background:#121a2e;border:1px solid #263454;border-radius:18px;padding:20px;box-shadow:0 10px 30px #0003}}
.num{{font-size:26px;font-weight:800;margin-top:8px}}.muted{{color:#9ca9c5}}
table{{width:100%;border-collapse:collapse;margin-top:20px}}td,th{{padding:12px;border-bottom:1px solid #263454;text-align:left}}
.badge{{display:inline-block;padding:5px 9px;border-radius:10px;background:#1b2948}}
</style></head><body><div class="wrap">
<h1>⚡ Happy Key Bot — Power Admin</h1><p class="muted">Live operational dashboard • payments • API services • margins</p>
<div class="grid">
<div class="card">👥 Users<div class="num">{users.count_documents({})}</div></div>
<div class="card">📦 Active Services<div class="num">{products.count_documents({"active":True})}</div></div>
<div class="card">🔌 API Services<div class="num">{api_services}</div></div>
<div class="card">🧾 Orders<div class="num">{orders.count_documents({})}</div></div>
<div class="card">⏳ Pending<div class="num">{pending}</div></div>
<div class="card">💰 Revenue<div class="num">₹{revenue:,.2f}</div></div>
<div class="card">📈 Gross Profit<div class="num">₹{profit:,.2f}</div></div>
<div class="card">⚡ FamGateway<div class="num">{fampay}</div></div>
<div class="card">🔌 Aditya Balance<div class="num">{aditya_balance_value}</div></div>
</div>
<div class="card" style="margin-top:18px"><h2>Quick Controls</h2>
<p><span class="badge">/admin</span> Telegram dashboard (Wallet, Pricing, Payments, Products, Plans)</p>
<p><span class="badge">/webhooks/famgateway</span> signed automatic payment webhook</p>
</div>
</div></body></html>"""


@app.get("/health")
def health(): ping(); return {"ok":True}


@app.post("/webhooks/telegram")
async def telegram_webhook(request:Request):
    secret = getattr(request.app.state, "telegram_webhook_secret", "")
    if secret and not hmac.compare_digest(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), secret):
        raise HTTPException(401, "Invalid Telegram webhook secret")
    dp = getattr(request.app.state, "dp", None)
    bot = getattr(request.app.state, "bot", None)
    if dp is None or bot is None:
        raise HTTPException(503, "Telegram dispatcher is not ready")
    data = await request.json()
    update = Update.model_validate(data)
    await dp.feed_update(bot, update)
    return {"ok": True}

@app.post("/webhooks/famgateway")
async def famgateway_webhook(request:Request):
    raw=await request.body()
    sig=(
        request.headers.get("HTTP_X_FAMGATEWAY_SIGNATURE")
        or request.headers.get("X-FamGateway-Signature")
        or request.headers.get("X-Signature")
        or request.headers.get("X-Webhook-Signature")
        or ""
    )
    if sig and not verify_webhook(raw, sig):
        raise HTTPException(401,"Invalid FamGateway signature")
    try:
        data=json.loads(raw)
    except Exception:
        raise HTTPException(400,"Invalid JSON")
    inner = data.get("data") if isinstance(data.get("data"), dict) else data
    event = str(data.get("event") or "").strip().lower()
    status = str(data.get("status") or inner.get("status") or inner.get("payment_status") or "").strip().lower()
    if event and event != "payment.success" and status not in ("success", "paid", "completed"):
        return {"ok":True}
    if not event and status not in ("success", "paid", "completed"):
        return {"ok":True}

    fam_order_id=str(inner.get("order_id") or data.get("order_id") or "").strip()
    if not fam_order_id:
        raise HTTPException(400,"Missing order_id")

    # If the webhook was unsigned, always verify directly against FamGateway API before crediting.
    if not sig:
        verified = await verify_payment(fam_order_id)
        if not is_payment_success(verified):
            return {"ok": False, "message": "Unverified payment"}
        inner = verified.get("data") if isinstance(verified.get("data"), dict) else verified

    payload={
        "order_id":fam_order_id,
        "transaction_id":inner.get("transaction_id",data.get("transaction_id","")),
        "utr":inner.get("utr",data.get("utr","")),
        "amount":inner.get("amount",data.get("amount")),
        "payable_amount":inner.get("payable_amount",inner.get("paid_amount",data.get("payable_amount",data.get("amount")))),
        "sender_name":inner.get("sender_name",data.get("sender_name","")),
        "payment_time_ist":inner.get("payment_time_ist",data.get("payment_time_ist",""))
    }
    ok,msg=await confirm_famgateway_payment(getattr(request.app.state, "bot", None),fam_order_id,payload)
    if not ok:
        raise HTTPException(400,f"Payment rejected: {msg}")
    return {"ok":True}
