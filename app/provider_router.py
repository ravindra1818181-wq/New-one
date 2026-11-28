"""Provider routing for HAPPY KEYS.

A plan can carry several provider options in ``plan["provider_options"]``:

    {"provider": "banti", "pid": "109", "duration": "30 Days", "cost_usd": 0.5,
     "cost_inr": 14.0, "stock": None, "maintenance": False,
     "requires_android_id": False}

Plans created before this module existed only have the legacy single-provider
fields (api_provider, panelstore_pid, banti_product_id, api_cost, api_stock ...).
``options_for_plan`` derives an option from those, so old data keeps working.

Selection rules (documented, deterministic):
  1. Only providers that are enabled and configured are considered.
  2. Options in maintenance, with stock == 0, or without a valid positive
     cost/PID are dropped. Nothing is guessed.
  3. Cheapest INR purchase cost wins.
  4. Ties: PanelStore before Banti (fixed PROVIDER_PRIORITY), then lowest PID.

Aditya is never selected (legacy/hidden) but its historical orders are untouched.
"""
from __future__ import annotations

ACTIVE_PROVIDERS = ("panelstore", "banti")
PROVIDER_PRIORITY = {"panelstore": 0, "banti": 1}
DEFAULT_BANTI_RATE = 28.0


def _num(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def banti_inr_cost(cost_usd, rate):
    """INR cost = Pro USD reseller price x admin USD rate. None if invalid."""
    usd, r = _num(cost_usd), _num(rate)
    if usd is None or r is None or usd <= 0 or r <= 0:
        return None
    return round(usd * r, 2)


def options_for_plan(plan, rate=DEFAULT_BANTI_RATE):
    """Return normalized provider options for a plan (new schema + legacy)."""
    plan = plan or {}
    out = []
    for raw in plan.get("provider_options") or []:
        if not isinstance(raw, dict):
            continue
        prov = str(raw.get("provider") or "").lower()
        opt = dict(raw)
        opt["provider"] = prov
        if prov == "banti":
            opt["cost_inr"] = banti_inr_cost(raw.get("cost_usd"), rate)
        else:
            opt["cost_inr"] = _num(raw.get("cost_inr", raw.get("cost")))
            # PanelStore sync keeps refreshing the legacy plan fields; they are the
            # source of truth for the plan's own PanelStore PID, so never use a stale copy.
            if (prov == "panelstore" and str(plan.get("api_provider") or "").lower() == "panelstore"
                    and str(plan.get("panelstore_pid")) == str(raw.get("pid")) and _num(plan.get("api_cost")) is not None):
                opt["cost_inr"] = _num(plan.get("api_cost"))
                opt["stock"] = plan.get("api_stock")
        out.append(opt)
    if out:
        return out
    # Legacy single-provider plan
    prov = str(plan.get("api_provider") or "").lower()
    if prov == "banti":
        out.append({
            "provider": "banti", "pid": plan.get("banti_product_id"),
            "duration": plan.get("banti_duration") or plan.get("duration"),
            "cost_usd": plan.get("api_cost_usd"),
            "cost_inr": banti_inr_cost(plan.get("api_cost_usd"), rate),
            "stock": plan.get("api_stock"), "maintenance": bool(plan.get("maintenance")),
            "requires_android_id": bool(plan.get("api_requires_android_id")),
        })
    elif prov == "panelstore":
        out.append({
            "provider": "panelstore", "pid": plan.get("panelstore_pid"),
            "duration": plan.get("duration"), "cost_inr": _num(plan.get("api_cost")),
            "stock": plan.get("api_stock"), "maintenance": bool(plan.get("maintenance")),
            "requires_android_id": False,
        })
    elif prov == "aditya":
        out.append({"provider": "aditya", "pid": plan.get("api_duration_id"),
                    "cost_inr": _num(plan.get("api_cost")), "stock": plan.get("api_stock"),
                    "maintenance": False, "requires_android_id": bool(plan.get("api_requires_android_id"))})
    return out


def reject_reason(opt, enabled):
    """Why an option is not eligible, or None if eligible."""
    prov = opt.get("provider")
    if prov not in ACTIVE_PROVIDERS:
        return "provider_inactive_or_legacy"
    if not enabled.get(prov):
        return "provider_off"
    if opt.get("maintenance"):
        return "maintenance"
    stock = opt.get("stock")
    if stock is not None:
        try:
            if int(stock) <= 0:
                return "out_of_stock"
        except (TypeError, ValueError):
            pass
    if opt.get("pid") in (None, ""):
        return "missing_pid"
    if prov == "banti" and not str(opt.get("duration") or "").strip():
        return "missing_duration"
    cost = opt.get("cost_inr")
    if cost is None or cost <= 0:
        return "invalid_cost"
    return None


def eligible_options(plan, enabled, rate=DEFAULT_BANTI_RATE):
    return [o for o in options_for_plan(plan, rate) if reject_reason(o, enabled) is None]


def select_provider(plan, enabled, rate=DEFAULT_BANTI_RATE, exclude=()):
    """Cheapest eligible option, or None. Never falls back to an unrelated product."""
    cands = [o for o in eligible_options(plan, enabled, rate) if o["provider"] not in exclude]
    if not cands:
        return None
    cands.sort(key=lambda o: (o["cost_inr"], PROVIDER_PRIORITY.get(o["provider"], 99), str(o.get("pid"))))
    return cands[0]


def order_fields(option):
    """Order-document fields for a chosen option (consumed by fulfillment)."""
    f = {"api_provider": option["provider"], "api_cost": option["cost_inr"],
         "provider_selected": {k: option.get(k) for k in ("provider", "pid", "duration", "cost_usd", "cost_inr")}}
    if option["provider"] == "banti":
        f.update({"banti_product_id": str(option["pid"]), "banti_duration": str(option["duration"]),
                  "api_requires_android_id": bool(option.get("requires_android_id")),
                  "api_cost_usd": option.get("cost_usd")})
    elif option["provider"] == "panelstore":
        f["panelstore_pid"] = int(option["pid"])
    return f


def plan_is_orderable(plan, enabled, rate=DEFAULT_BANTI_RATE):
    """Non-API plans (manual/text delivery) stay orderable; API plans need a provider."""
    opts = options_for_plan(plan, rate)
    if not opts:
        return True
    return select_provider(plan, enabled, rate) is not None
