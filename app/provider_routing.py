"""Safe provider selection for equivalent, explicitly mapped plans.

This module never fuzzy-matches products. A plan must already contain exact provider
identifiers/durations written by an admin mapping or a verified catalog sync.
"""
from datetime import datetime, timezone
from app.db import settings
# Read provider flags/credentials/rate in one MongoDB query per routing operation.
_ROUTING_SETTING_KEYS = (
    "panelstore_enabled", "panelstore_api_key",
    "banti_enabled", "banti_api_key", "banti_master_key",
    "banti_usd_inr_rate",
)


def routing_config():
    rows = settings.find(
        {"key": {"$in": list(_ROUTING_SETTING_KEYS)}},
        {"key": 1, "value": 1},
    )
    values = {row.get("key"): row.get("value") for row in rows}
    try:
        rate = float(values.get("banti_usd_inr_rate", 28) or 28)
        if rate <= 0:
            rate = 28.0
    except (TypeError, ValueError):
        rate = 28.0
    return {
        "panelstore_enabled": bool(values.get("panelstore_enabled", True))
            and bool(str(values.get("panelstore_api_key") or "").strip()),
        "banti_enabled": bool(values.get("banti_enabled", False))
            and bool(str(values.get("banti_api_key") or "").strip())
            and bool(str(values.get("banti_master_key") or "").strip()),
        "banti_usd_inr_rate": rate,
    }


def banti_usd_rate(config=None):
    if config is not None:
        return float(config["banti_usd_inr_rate"])
    return float(routing_config()["banti_usd_inr_rate"])


def provider_enabled(name, config=None):
    config = config or routing_config()
    if name == "panelstore":
        return bool(config["panelstore_enabled"])
    if name == "banti":
        return bool(config["banti_enabled"])
    return False


def _as_float(value):
    try:
        value = float(value)
        return value if value >= 0 else None
    except (TypeError, ValueError):
        return None


def _is_maintenance(doc):
    if not doc:
        return False
    if doc.get("maintenance") is True or doc.get("under_maintenance") is True:
        return True
    status = str(doc.get("availability_status") or doc.get("status") or "").strip().casefold()
    if status in {
        "maintenance", "under maintenance", "unavailable", "not available",
        "disabled", "inactive", "out of stock", "sold out", "empty",
    }:
        return True
    name = " ".join(str(doc.get(k) or "") for k in ("name", "plan_name", "duration", "description"))
    return "under maintenance" in name.casefold()


def _stock_ok(value):
    if value is None or value == "":
        return True
    if isinstance(value, str) and value.strip().casefold() in {
        "out of stock", "sold out", "unavailable", "maintenance", "empty", "none",
    }:
        return False
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        # Unknown stock is not proof of zero stock; only explicit unavailable text blocks.
        return True


def provider_candidates(plan, product, config=None):
    """Return eligible provider options with reseller cost and exact routing fields."""
    config = config or routing_config()
    if not plan or not product or plan.get("active") is False or product.get("active") is False:
        return []
    if _is_maintenance(plan) or _is_maintenance(product):
        return []

    candidates = []

    # PanelStore: retain its own cost when this plan has also been mapped to Banti.
    ps_pid = plan.get("panelstore_pid") or product.get("panelstore_pid")
    ps_cost_raw = plan.get("panelstore_api_cost")
    if ps_cost_raw is None:
        ps_cost_raw = plan.get("panelstore_cost")
    if ps_cost_raw is None and plan.get("api_provider") == "panelstore":
        ps_cost_raw = plan.get("api_cost")
    if ps_cost_raw is None and product.get("api_provider") == "panelstore":
        ps_cost_raw = product.get("panelstore_api_cost")
        if ps_cost_raw is None:
            ps_cost_raw = product.get("api_cost")
    ps_cost = _as_float(ps_cost_raw)
    ps_stock = plan.get("panelstore_stock")
    if ps_stock is None and plan.get("api_provider") == "panelstore":
        ps_stock = plan.get("api_stock")
    if ps_pid not in (None, "") and ps_cost is not None and provider_enabled("panelstore", config=config) and _stock_ok(ps_stock) and not plan.get("panelstore_maintenance"):
        candidates.append({
            "provider": "panelstore",
            "cost_inr": ps_cost,
            "panelstore_pid": ps_pid,
            "quantity": 1,
            "custom_notes": None,
        })

    # Banti: use Pro USD cost × admin-controlled INR/USD rate, never retail prices.
    banti_pid = plan.get("banti_product_id")
    banti_duration = plan.get("banti_duration")
    banti_usd_raw = plan.get("banti_api_cost_usd")
    if banti_usd_raw is None:
        banti_usd_raw = plan.get("api_cost_usd")
    banti_inr_raw = plan.get("banti_api_cost_inr")
    if banti_inr_raw is None:
        banti_inr_raw = plan.get("api_cost_inr")
    banti_usd = _as_float(banti_usd_raw)
    banti_inr = _as_float(banti_inr_raw)
    if banti_usd is not None:
        banti_inr = round(banti_usd * banti_usd_rate(config), 2)
    elif banti_inr is None and plan.get("api_provider") == "banti":
        banti_inr = _as_float(plan.get("api_cost"))
    banti_stock = plan.get("banti_stock")
    if banti_stock is None and plan.get("api_provider") == "banti":
        banti_stock = plan.get("api_stock")
    if (
        banti_pid not in (None, "")
        and str(banti_duration or "").strip()
        and banti_inr is not None
        and provider_enabled("banti", config=config)
        and _stock_ok(banti_stock)
        and not plan.get("banti_maintenance")
    ):
        candidates.append({
            "provider": "banti",
            "cost_inr": banti_inr,
            "cost_usd": banti_usd,
            "banti_product_id": str(banti_pid),
            "banti_duration": str(banti_duration).strip(),
            "api_requires_android_id": bool(
                plan.get("banti_requires_android_id", plan.get("api_requires_android_id", False))
            ),
            "quantity": 1,
        })

    # Existing Aditya history remains fulfillable, but it is deliberately not a
    # candidate for new automatic routing.
    return sorted(candidates, key=lambda item: (item["cost_inr"], item["provider"]))


def choose_provider(plan, product):
    candidates = provider_candidates(plan, product)
    return candidates[0] if candidates else None


def snapshot_for_order(order, plan, product):
    """Select the cheapest eligible provider and return immutable order snapshot fields."""
    selected = choose_provider(plan, product)
    if not selected:
        return None
    return {
        "api_provider": selected["provider"],
        "api_cost": float(selected["cost_inr"]),
        "provider_selected_at": datetime.now(timezone.utc),
        "provider_selection": {
            "provider": selected["provider"],
            "reseller_cost_inr": float(selected["cost_inr"]),
            "banti_cost_usd": selected.get("cost_usd"),
            "panelstore_pid": selected.get("panelstore_pid"),
            "banti_product_id": selected.get("banti_product_id"),
            "banti_duration": selected.get("banti_duration"),
        },
        **{k: v for k, v in selected.items() if k not in {"provider", "cost_inr", "cost_usd"}},
    }


def is_api_plan(plan, product):
    return bool(
        plan.get("api_provider") in {"aditya", "panelstore", "banti"}
        or product.get("api_provider") in {"aditya", "panelstore", "banti"}
        or product.get("delivery_type") == "api"
        or plan.get("delivery_type") == "api"
    )


def available_plans(product, plans_collection, plan_rows=None, config=None):
    """Filter API plans; optionally use plans and provider settings already fetched in a batch."""
    config = config or routing_config()
    rows = plan_rows
    if rows is None:
        rows = list(plans_collection.find({
            "product_id": product.get("_id"),
            "active": True
        }))
    result = []
    for plan in rows:
        if plan.get("mapping_shadowed") is True:
            continue
        if not is_api_plan(plan, product):
            result.append(plan)
        elif provider_candidates(plan, product, config=config):
            result.append(plan)
    return result


def product_is_available(product, plans_collection, plan_rows=None, config=None):
    if not product or product.get("active") is False:
        return False
    rows = plan_rows
    if rows is None:
        rows = list(plans_collection.find({
            "product_id": product.get("_id"),
            "active": True
        }))
    if not rows:
        # Preserve the existing empty-catalog display for local products only.
        return product.get("api_provider") not in {"aditya", "panelstore", "banti"} and product.get("delivery_type") != "api"
    # Reuse the same fetched rows; do not issue a second query.
    return bool(available_plans(product, plans_collection, plan_rows=rows, config=config))
