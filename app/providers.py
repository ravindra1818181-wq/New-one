"""Settings-backed provider state. Credentials stay in Mongo settings / env, never in source."""
from app.db import settings, plans, products, now
from app.integrations.banti_api import configured as banti_configured, usd_rate as banti_usd_rate
from app.integrations.panelstore_api import configured as panelstore_configured
from app import provider_router as router


def _get(key, default=None):
    row = settings.find_one({"key": key})
    return row["value"] if row and "value" in row else default


def _set(key, value):
    settings.update_one({"key": key}, {"$set": {"value": value, "updated_at": now()}}, upsert=True)


def panelstore_enabled():
    # Backward compatible: PanelStore was on whenever its key existed.
    return bool(_get("panelstore_enabled", True)) and panelstore_configured()


def enabled_map():
    return {"panelstore": panelstore_enabled(), "banti": banti_configured()}


def set_provider_enabled(provider, on):
    """Toggle a provider. Plans/products are never deleted: they are hidden by the
    router at order time, and 'active' flags are untouched, so ON restores them."""
    if provider == "panelstore":
        _set("panelstore_enabled", bool(on))
    elif provider == "banti":
        _set("banti_enabled", bool(on))
    else:
        raise ValueError("Unknown provider")


def select_for_plan(plan):
    return router.select_provider(plan, enabled_map(), banti_usd_rate())


def orderable(plan):
    return router.plan_is_orderable(plan, enabled_map(), banti_usd_rate())


def hide_aditya():
    """Deactivate Aditya for customers without touching history or old code."""
    _set("aditya_enabled", False)
    _set("aditya_hidden", True)
