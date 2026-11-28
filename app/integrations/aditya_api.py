"""Aditya Reseller API integration.

API contract supplied by the user:
GET  /products.php      -> products, durations, price and stock
GET  /balance.php       -> reseller balance
POST /generate.php      -> generate keys immediately
Auth: X-Api-Key
"""
import httpx
from app.db import settings

def configured():
    enabled = settings.find_one({"key": "aditya_enabled"})
    key = settings.find_one({"key": "aditya_api_key"})
    return bool(enabled and enabled.get("value")) and bool(key and key.get("value"))

class AdityaResellerAPI:
    def __init__(self):
        base = settings.find_one({"key": "aditya_api_base_url"})
        key = settings.find_one({"key": "aditya_api_key"})
        self.base_url = str((base or {}).get("value") or "https://adityareseller.shop/aditya/api/reseller").rstrip("/")
        api_key = str((key or {}).get("value") or "").strip()
        if not api_key:
            raise RuntimeError("Configure the Aditya API key from the admin bot with /setadityakey.")
        self.headers = {"X-Api-Key": api_key, "Accept": "application/json"}

    async def _request(self, method, path, **kwargs):
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.request(method, self.base_url + path, headers=self.headers, **kwargs)
            try:
                data = r.json()
            except Exception:
                data = {"success": False, "error": r.text[:500]}
            if r.status_code >= 400:
                msg = data.get("error") if isinstance(data, dict) else None
                raise RuntimeError(f"Aditya API HTTP {r.status_code}: {msg or r.text[:300]}")
            return data

    async def products(self):
        return await self._request("GET", "/products.php")

    async def balance(self):
        return await self._request("GET", "/balance.php")

    async def generate(self, *, product_id=None, duration_id=None, product_slug=None,
                       duration_days=None, quantity=1, android_id=None):
        payload = {"quantity": int(quantity)}
        if product_id is not None:
            payload["product_id"] = int(product_id)
        elif product_slug:
            payload["product_slug"] = str(product_slug)
        else:
            raise ValueError("Aditya product_id or product_slug is required")
        if duration_id is not None:
            payload["duration_id"] = int(duration_id)
        elif duration_days is not None:
            payload["duration_days"] = int(duration_days)
        if android_id is not None:
            payload["android_id"] = str(android_id).strip()
        return await self._request("POST", "/generate.php", json=payload)
