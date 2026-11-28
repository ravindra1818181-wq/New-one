import asyncio
import hmac
import hashlib
import json
import os
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx
from app.db import settings, now

# Environment variables remain supported as a migration/fallback path, but the
# preferred configuration is stored by the admin controls in MongoDB.
def _setting(key, env_key=None, default=""):
    doc = settings.find_one({"key": key})
    if doc and doc.get("value") not in (None, ""):
        return doc.get("value")
    return os.getenv(env_key, default) if env_key else default

def get_base_url():
    return str(_setting("famgateway_base_url", "FAMGATEWAY_BASE_URL", "https://famgateway.in")).rstrip("/")

def get_api_key():
    return str(_setting("famgateway_api_key", "FAMGATEWAY_API_KEY", "")).strip()

def get_webhook_url():
    configured_url = str(_setting("famgateway_webhook_url", "FAMGATEWAY_WEBHOOK_URL", "")).strip()
    if configured_url:
        return configured_url
    base = os.getenv("PAYMENT_WEBHOOK_BASE_URL", "").rstrip("/")
    return base + "/webhooks/famgateway" if base else ""

def configured():
    enabled = _setting("famgateway_enabled", None, True)
    return bool(get_api_key()) and enabled not in (False, "false", "0", 0)


def verify_webhook(raw_body: bytes, signature: str) -> bool:
    api_key = get_api_key()
    sig = str(signature or "").strip()
    if sig.lower().startswith("sha256="):
        sig = sig.split("=", 1)[1].strip()
    if not api_key or not sig:
        return False
    expected = hmac.new(api_key.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), sig.lower())


def amount_equal(a, b):
    try:
        return Decimal(str(a)).quantize(Decimal("0.01")) == Decimal(str(b)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return False


async def create_payment(amount_inr: float, redirect_url: str = "", webhook_url: str = ""):
    api_key = get_api_key()
    if not configured():
        raise RuntimeError("FamGateway API key is not configured. Open /admin → Payments → FamGateway Settings.")
    params = {"api_key": api_key, "amount": f"{float(amount_inr):.2f}"}
    if redirect_url:
        params["redirect_url"] = redirect_url
    webhook = webhook_url or get_webhook_url()
    if webhook:
        params["webhook_url"] = webhook
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(f"{get_base_url()}/api/qr.php", params=params)
        r.raise_for_status()
        data = r.json()
    if data.get("status") != "success" or not data.get("data"):
        raise RuntimeError(data.get("message", "FamGateway payment creation failed."))
    return data["data"]


async def verify_payment(order_id: str):
    api_key = get_api_key()
    if not configured():
        raise RuntimeError("FamGateway API key is not configured. Open /admin → Payments → FamGateway Settings.")
    params = {"api_key": api_key, "order_id": str(order_id).strip()}
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(f"{get_base_url()}/api/verify-order.php", params=params)
        if r.status_code == 408:
            return {"status": "expired", "data": {"order_id": str(order_id).strip()}}
        r.raise_for_status()
        return r.json()


def is_payment_success(result: dict) -> bool:
    if not isinstance(result, dict):
        return False
    top_status = str(result.get("status") or "").strip().lower()
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    inner_status = str(data.get("status") or data.get("payment_status") or "").strip().lower()
    if top_status in ("success", "paid", "completed"):
        if inner_status and inner_status in ("pending", "created", "failed", "expired", "cancelled"):
            return False
        return True
    return inner_status in ("success", "paid", "completed")


async def poll_payment(order_id: str, on_success, max_seconds: int = 600):
    """Fallback polling. FamGateway recommends 3–5s; use 5s to stay under rate limits."""
    elapsed = 0
    while elapsed < max_seconds:
        try:
            result = await verify_payment(order_id)
            status = str(result.get("status", "")).lower()
            if is_payment_success(result):
                payload = result.get("data") if isinstance(result.get("data"), dict) else result
                await on_success(payload or {})
                return
            if status == "expired":
                return
        except Exception as exc:
            print("FamGateway polling:", exc)
        await asyncio.sleep(5)
        elapsed += 5
