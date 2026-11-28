"""Database-only helpers for the Telegram power-admin dashboard."""

from datetime import datetime, timezone


def _n(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _utc(value):
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def dashboard_snapshot(users, orders, payments, products, coupons, settings):
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    pipeline = list(orders.find({}))
    completed = [
        order
        for order in pipeline
        if str(order.get("status", "")).lower()
        in {"completed", "success", "successful", "delivered"}
    ]
    pending = [
        order
        for order in pipeline
        if str(order.get("status", "")).lower()
        in {"pending", "awaiting_payment", "payment_pending"}
    ]
    revenue = sum(_n(order.get("final_amount", order.get("amount"))) for order in completed)
    today_revenue = sum(
        _n(order.get("final_amount", order.get("amount")))
        for order in completed
        if _utc(order.get("created_at")) and _utc(order["created_at"]) >= today
    )
    return {
        "users": users.count_documents({}),
        "products": products.count_documents({}),
        "coupons": coupons.count_documents({}),
        "orders": orders.count_documents({}),
        "completed": len(completed),
        "pending": len(pending),
        "revenue": revenue,
        "today_revenue": today_revenue,
        "resellers": users.count_documents({"is_reseller": True}),
        "active_resellers": users.count_documents(
            {"is_reseller": True, "reseller_active": True}
        ),
    }


def top_products(orders, limit=10):
    counts = {}
    revenue = {}
    for order in orders.find({}):
        if str(order.get("status", "")).lower() not in {
            "completed",
            "success",
            "successful",
            "delivered",
        }:
            continue
        name = order.get("product_name") or order.get("service_name") or "Unknown"
        counts[name] = counts.get(name, 0) + 1
        revenue[name] = revenue.get(name, 0) + _n(
            order.get("final_amount", order.get("amount"))
        )
    return sorted(
        [
            {"name": name, "orders": counts[name], "revenue": round(revenue[name], 2)}
            for name in counts
        ],
        key=lambda item: item["revenue"],
        reverse=True,
    )[:limit]