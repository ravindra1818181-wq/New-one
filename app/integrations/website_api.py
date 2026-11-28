"""Configurable external service API adapter.

The endpoint paths/auth headers are environment-configurable so no provider-specific
API contract is guessed. /syncapi imports service catalogues and applies the admin
default profit percentage before publishing prices.
"""
import httpx
from app.config import (SERVICE_API_BASE_URL,SERVICE_API_KEY,SERVICE_API_AUTH_HEADER,
                        SERVICE_API_SERVICES_PATH,SERVICE_API_ORDER_PATH,SERVICE_API_STATUS_PATH)

class WebsiteAPI:
    def __init__(self):
        self.base_url=(SERVICE_API_BASE_URL or "").rstrip("/")
        self.headers={"Accept":"application/json"}
        if SERVICE_API_KEY:
            self.headers[SERVICE_API_AUTH_HEADER]=SERVICE_API_KEY
    async def _request(self, method, path, **kwargs):
        if not self.base_url: raise RuntimeError("SERVICE_API_BASE_URL is not configured.")
        async with httpx.AsyncClient(timeout=20) as c:
            r=await c.request(method,self.base_url+path,headers=self.headers,**kwargs)
            r.raise_for_status(); return r.json()
    async def list_services(self):
        data=await self._request("GET",SERVICE_API_SERVICES_PATH)
        if isinstance(data,list): return data
        return data.get("services",data.get("data",[]))
    async def get_service(self, service_id):
        return await self._request("GET",f"{SERVICE_API_SERVICES_PATH}/{service_id}")
    async def create_order(self, service_id, quantity, customer_data):
        payload={"service_id":service_id,"quantity":quantity,**(customer_data or {})}
        return await self._request("POST",SERVICE_API_ORDER_PATH,json=payload)
    async def get_order_status(self, remote_order_id):
        return await self._request("GET",SERVICE_API_STATUS_PATH.format(order_id=remote_order_id))
    async def get_order_result(self, remote_order_id):
        return await self.get_order_status(remote_order_id)
