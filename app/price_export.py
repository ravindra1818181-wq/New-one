"""Price list export (all products / plans) for the admin. Pure functions: no DB import."""
import csv, io
from app import provider_router as router

HEADERS = ["Category", "Product", "Plan", "Customer ₹", "Reseller ₹", "Provider (cheapest)", "Cost ₹",
           "Margin ₹ (customer-cost)", "Other provider", "Other cost ₹", "Status", "Banti PID"]


def _f(v):
    try:
        return None if v is None or v == "" else round(float(v), 2)
    except (TypeError, ValueError):
        return None


def build_rows(products, plans, enabled, rate):
    pmap = {p["_id"]: p for p in products}
    rows = []
    for pl in plans:
        p = pmap.get(pl.get("product_id"))
        if not p:
            continue
        opts = router.options_for_plan(pl, rate)
        elig = sorted([o for o in opts if router.reject_reason(o, enabled) is None],
                      key=lambda o: (o["cost_inr"], router.PROVIDER_PRIORITY.get(o["provider"], 99)))
        shown = elig[0] if elig else None
        other = elig[1] if len(elig) > 1 else None
        cust, res = _f(pl.get("normal_price", pl.get("price"))), _f(pl.get("reseller_price"))
        cost = shown["cost_inr"] if shown else None
        if not opts:
            status = "Manual"
        elif shown:
            status = "Live" if p.get("active") and pl.get("active", True) else "Hidden"
        else:
            reasons = {router.reject_reason(o, enabled) for o in opts}
            status = "Maintenance" if "maintenance" in reasons else "Unavailable (" + ",".join(sorted(r for r in reasons if r)) + ")"
        if opts and not p.get("category"):
            status = "Hidden (no category)"
        bpid = p.get("banti_catalog_pid") or next((str(o.get("pid")) for o in opts if o["provider"] == "banti"), "")
        rows.append([p.get("category") or "", p.get("name") or "", pl.get("duration") or pl.get("name") or "", cust, res,
                     shown["provider"] if shown else (opts[0]["provider"] if opts else ""), cost,
                     round(cust - cost, 2) if cust is not None and cost is not None else None,
                     other["provider"] if other else "", other["cost_inr"] if other else None, status, bpid])
    rows.sort(key=lambda r: (str(r[0]).casefold(), str(r[1]).casefold(), r[3] if r[3] is not None else 0))
    return rows


def to_csv_bytes(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEADERS)
    w.writerows(rows)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM so Excel shows ₹ correctly
