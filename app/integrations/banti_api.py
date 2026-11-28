"""Banti Bhaiya reseller API client. Uses server-side Mongo settings only."""
import httpx
from app.db import settings

ENDPOINT = "https://bantibhaiya.to/api/reseller_v1.php"

def _setting(key, default=None):
    row = settings.find_one({"key": key}) or {}
    return row.get("value", default)

def configured():
    return bool(_setting("banti_enabled", False)) and bool(str(_setting("banti_api_key", "")).strip()) and bool(str(_setting("banti_master_key", "")).strip())

def usd_rate():
    try:
        rate = float(_setting("banti_usd_inr_rate", 28) or 28)
        return rate if rate > 0 else 28.0
    except (TypeError, ValueError):
        return 28.0

class BantiAPI:
    def __init__(self):
        self.api_key = str(_setting("banti_api_key", "")).strip()
        self.master_key = str(_setting("banti_master_key", "")).strip()
        if not self.api_key or not self.master_key:
            raise RuntimeError("Configure Banti API key and master key in the admin bot.")

    async def buy(self, product_id, duration, quantity=1, android_id=None):
        if not str(product_id).strip() or not str(duration).strip():
            raise ValueError("Banti product ID and exact duration are required.")
        qty = int(quantity)
        if qty < 1 or qty > 100:
            raise ValueError("Banti quantity must be between 1 and 100.")
        payload = {
            "api_key": self.api_key,
            "action": "buy",
            "product_id": str(product_id).strip(),
            "duration": str(duration).strip(),
            "quantity": qty,
        }
        if android_id:
            payload["android_id"] = str(android_id).strip()
        async with httpx.AsyncClient(timeout=45, follow_redirects=True) as client:
            response = await client.post(
                ENDPOINT,
                data=payload,
                headers={"x-master-key": self.master_key, "Accept": "application/json"},
            )
            response.raise_for_status()
            try:
                data = response.json()
            except Exception as exc:
                raise RuntimeError("Banti API returned a non-JSON response.") from exc
        if not isinstance(data, dict):
            raise RuntimeError("Banti API returned an unexpected response.")
        success = data.get("success")
        status = str(data.get("status", "")).lower()
        if success is False or status in ("error", "failed", "failure") or data.get("error"):
            raise RuntimeError(str(data.get("message") or data.get("error") or "Banti order failed")[:400])
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        keys = data.get("keys") or inner.get("keys") or []
        if isinstance(keys, str):
            keys = [x.strip() for x in keys.splitlines() if x.strip()]
        elif not isinstance(keys, list):
            keys = [str(keys)] if keys else []
        keys = [str(x).strip() for x in keys if str(x).strip()]
        if not keys and not data.get("key"):
            raise RuntimeError(str(data.get("message") or "Banti order completed without returning keys")[:400])
        if not keys and data.get("key"):
            keys = [str(data["key"]).strip()]
        return data, keys
