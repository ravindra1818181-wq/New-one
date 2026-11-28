"""PanelStore API client. Credentials are stored in the bot's Mongo settings."""
import httpx
from app.db import settings

ENDPOINT = "https://www.panelstore.shop/api/v1/index.php"

def configured():
    row = settings.find_one({"key": "panelstore_api_key"})
    return bool(row and str(row.get("value") or "").strip())

class PanelStoreAPI:
    def __init__(self):
        row = settings.find_one({"key": "panelstore_api_key"}) or {}
        self.key = str(row.get("value") or "").strip()
        if not self.key:
            raise RuntimeError("PanelStore API key missing. Use /setpanelstorekey in the admin bot.")

    async def request(self, action, **params):
        payload = {"key": self.key, "action": action, **params}
        async with httpx.AsyncClient(timeout=40) as client:
            r = await client.post(ENDPOINT, json=payload, headers={"Accept": "application/json"})
            r.raise_for_status()
            try: data = r.json()
            except Exception: raise RuntimeError("PanelStore returned non-JSON response")
        if isinstance(data, dict) and (data.get("error") or data.get("success") is False):
            raise RuntimeError(str(data.get("error") or data.get("message") or "PanelStore API error")[:300])
        return data

    async def services(self): return await self.request("services")
    async def balance(self): return await self.request("balance")
    async def order(self, pid, quantity=1, custom_notes=None):
        params = {"pid": int(pid), "quantity": int(quantity)}
        if custom_notes: params["custom_notes"] = str(custom_notes)[:1000]
        return await self.request("order", **params)
