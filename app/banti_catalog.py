"""Banti Bhaiya catalog: parse the reseller product table, import it, assign
permanent categories and link Banti plans to existing products.

The collections are passed in, so this module has no import-time DB dependency.

Rules:
* Import never overwrites a product's name, category, category_locked or active
  flag, or a plan's customer prices / active flag. Re-running is idempotent.
* New Banti products start hidden (active=False, no category) until the admin
  assigns a category; that assignment is permanent (category_locked=True).
* Cost: Pro USD x admin rate (computed at order time by provider_router).
  Customer prices default to Banti's own U (normal) / R (reseller) INR prices.
* Truncated or unparsable rows are reported and skipped, never guessed.
"""
import re
from datetime import datetime, timezone

from app import provider_router as router

ENTRY = re.compile(
    r"\s*(?P<label>[^\[\|]+?)\s*\[(?P<status>[^\]]+)\]\s*\|\s*U:\s*₹(?P<u>[\d,]+(?:\.\d+)?)"
    r"\s*\|\s*R:\s*₹(?P<r>[\d,]+(?:\.\d+)?)\s*\|\s*Pro:\s*\$(?P<p>\d+(?:\.\d{1,2})?)(?![\d.])"
)
LINE_SPACED = re.compile(r"^(?P<name>.+?)\s+(?P<pid>\d{1,5})\s+(?P<blob>\d.*)$")


def _now():
    return datetime.now(timezone.utc)


def _money(s):
    return float(str(s).replace(",", ""))


def parse_catalog(text):
    """Return (products, problems). products: [{name, pid, plans:[...]}]."""
    products, problems = [], []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.upper().startswith("PRODUCT NAME"):
            continue
        if "\t" in line:
            parts = [x.strip() for x in line.split("\t") if x.strip()]
            if len(parts) >= 3 and parts[1].isdigit():
                name, pid, blob = parts[0], parts[1], " ".join(parts[2:])
            else:
                problems.append(f"Unreadable line: {line[:60]}")
                continue
        else:
            m = LINE_SPACED.match(line)
            if not m:
                problems.append(f"Unreadable line: {line[:60]}")
                continue
            name, pid, blob = m["name"], m["pid"], m["blob"]
        plans, pos = [], 0
        for m in ENTRY.finditer(blob):
            gap = blob[pos:m.start()].strip()
            if gap:
                problems.append(f"PID {pid}: unparsed text skipped: {gap[:50]}")
            pos = m.end()
            status = m["status"].strip()
            su = status.upper()
            plans.append({
                "label": m["label"].strip(),
                "maintenance": "MAINTENANCE" in su,
                "auto": "AUTO" in su,
                "stock_snapshot": int(re.search(r"\d+", status).group()) if su.startswith("STOCK") and re.search(r"\d+", status) else None,
                "u_inr": _money(m["u"]), "r_inr": _money(m["r"]), "usd": float(m["p"]),
            })
        tail = blob[pos:].strip()
        if tail:
            problems.append(f"PID {pid} ({name}): incomplete/truncated entry skipped: '{tail[:60]}'")
        clean = re.sub(r"\s+MAINTENANCE$", "", name.strip(), flags=re.I).strip()
        if plans:
            products.append({"name": clean, "pid": pid, "plans": plans, "listed_maintenance": clean != name.strip()})
        else:
            problems.append(f"PID {pid} ({name}): no valid plans")
    return products, problems


def marked_up(cost_inr, pct):
    """Same formula as PanelStore: price = cost x (1 + percent/100)."""
    try:
        return round(float(cost_inr) * (1 + float(pct) / 100), 2)
    except (TypeError, ValueError):
        return None


def _price_fields(plan, cost_inr, cust_pct, res_pct):
    """New markup prices. original_* always follow the markup; the live price only
    follows if the admin has not set/edited it (same protection as PanelStore)."""
    cust, res = marked_up(cost_inr, cust_pct), marked_up(cost_inr, res_pct)
    if cust is None or res is None:
        return {}
    f = {"original_normal_price": cust, "original_reseller_price": res}
    fixed = bool(plan.get("manual_price_fixed") or plan.get("global_price_enabled") or plan.get("custom_price_enabled"))
    old_o_n, old_o_r = plan.get("original_normal_price"), plan.get("original_reseller_price")
    untouched_n = old_o_n is None or plan.get("normal_price") == old_o_n
    untouched_r = old_o_r is None or plan.get("reseller_price") == old_o_r
    if not fixed and untouched_n:
        f["normal_price"] = cust; f["price"] = cust
    if not fixed and untouched_r and not plan.get("reseller_price_fixed"):
        f["reseller_price"] = res
    return f


def reprice_plans(plans_col, rate, cust_pct, res_pct):
    """Recompute Banti cost (USD x rate) and markup prices for standalone Banti plans."""
    n = 0
    for pl in plans_col.find({"api_provider": "banti"}):
        if pl.get("merged_into") or pl.get("api_cost_usd") is None:
            continue
        cost = router.banti_inr_cost(pl.get("api_cost_usd"), rate)
        if cost is None:
            continue
        upd = {"api_cost": cost, "api_cost_inr": cost, "updated_at": _now(), **_price_fields(pl, cost, cust_pct, res_pct)}
        plans_col.update_one({"_id": pl["_id"]}, {"$set": upd})
        n += 1
    return n


def display_duration(label):
    return re.sub(r"\s+", " ", label.strip()).title()


def import_catalog(parsed, rate, products_col, plans_col, cust_pct=250.0, res_pct=75.0):
    rep = {"products_new": 0, "products_seen": 0, "plans_new": 0, "plans_updated": 0, "maintenance_plans": 0}
    for item in parsed:
        rep["products_seen"] += 1
        pdoc = products_col.find_one({"banti_catalog_pid": item["pid"]})
        if not pdoc:
            res = products_col.insert_one({
                "name": item["name"], "category": "", "active": False, "description": "",
                "delivery_type": "api", "api_provider": "banti", "banti_catalog_pid": item["pid"],
                "category_locked": False, "banti_pending_category": True,
                "created_at": _now(), "updated_at": _now(),
            })
            pid_oid = res.inserted_id
            rep["products_new"] += 1
        else:
            pid_oid = pdoc["_id"]
            products_col.update_one({"_id": pid_oid}, {"$set": {"updated_at": _now()}})
        for i, p in enumerate(item["plans"]):
            rep["maintenance_plans"] += int(p["maintenance"])
            cost_inr = router.banti_inr_cost(p["usd"], rate)
            existing = plans_col.find_one({"banti_product_id": item["pid"], "banti_duration": p["label"]})
            if existing and existing.get("merged_into"):
                target = plans_col.find_one({"_id": existing["merged_into"]}) or {}
                opts = list(target.get("provider_options") or [])
                for o in opts:
                    if o.get("provider") == "banti" and str(o.get("pid")) == item["pid"] and o.get("duration") == p["label"]:
                        o.update({"cost_usd": p["usd"], "maintenance": p["maintenance"]})
                if opts:
                    plans_col.update_one({"_id": target["_id"]}, {"$set": {"provider_options": opts, "updated_at": _now()}})
                rep["plans_updated"] += 1
                continue
            provider_fields = {
                "api_provider": "banti", "banti_product_id": item["pid"], "banti_duration": p["label"],
                "api_cost_usd": p["usd"], "api_cost": cost_inr, "api_cost_inr": cost_inr,
                "maintenance": p["maintenance"], "banti_stock_snapshot": p["stock_snapshot"],
                "banti_auto_api": p["auto"], "delivery_type": "api", "updated_at": _now(),
            }
            provider_fields["banti_list_user_price"] = p["u_inr"]
            provider_fields["banti_list_reseller_price"] = p["r_inr"]
            if existing:
                plans_col.update_one({"_id": existing["_id"]}, {"$set": {**provider_fields, **_price_fields(existing, cost_inr, cust_pct, res_pct)}})
                rep["plans_updated"] += 1
            else:
                new = {
                    **provider_fields, "product_id": pid_oid, "name": display_duration(p["label"]),
                    "duration": display_duration(p["label"]), "description": "",
                    "api_requires_android_id": False, "api_stock": None,
                    "active": True, "sort": i, "created_at": _now(),
                }
                pf = _price_fields({}, cost_inr, cust_pct, res_pct)
                if not pf:  # cost unusable: fall back to Banti's own table prices
                    pf = {"normal_price": p["u_inr"], "price": p["u_inr"], "reseller_price": p["r_inr"],
                          "original_normal_price": p["u_inr"], "original_reseller_price": p["r_inr"]}
                new.update(pf)
                plans_col.insert_one(new)
                rep["plans_new"] += 1
    return rep


def set_category(pids, category, products_col, settings_col):
    """Permanent category assignment for Banti products by catalog PID."""
    category = " ".join(category.split()).strip()
    if not category:
        raise ValueError("Category name required")
    # Reuse an existing category spelling (case-insensitive) to avoid duplicates.
    known = set(str(x) for x in (products_col.distinct("category") or []) if x)
    row = settings_col.find_one({"key": "categories"}) or {}
    known |= set(str(x) for x in (row.get("value") or []))
    for k in known:
        if k.casefold() == category.casefold():
            category = k
            break
    done, missing = [], []
    for pid in pids:
        pdoc = products_col.find_one({"banti_catalog_pid": str(pid)})
        if not pdoc:
            missing.append(str(pid))
            continue
        products_col.update_one({"_id": pdoc["_id"]}, {"$set": {
            "category": category, "category_locked": True, "active": True,
            "banti_pending_category": False, "updated_at": _now()}})
        done.append(str(pid))
    if done:
        settings_col.update_one({"key": "categories"}, {"$addToSet": {"value": category}}, upsert=True)
    return category, done, missing


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", str(s).casefold())


def _dur_key(text):
    """Canonical duration key: (minutes, variant words). None if no leading duration."""
    m = re.match(r"\s*(\d+)\s*(hours?|hrs?|days?|years?)\b(.*)$", str(text), flags=re.I)
    if not m:
        return None
    n, unit, rest = int(m[1]), m[2].lower(), m[3]
    mult = 60 if unit.startswith("h") else 1440 if unit.startswith("d") else 525600
    return (n * mult, _norm(rest))


def link_product(banti_pid, target_product_id, products_col, plans_col):
    """Attach Banti options to an existing product's plans where product-identical
    (same duration AND same variant). Returns report; unmatched stay standalone."""
    bprod = products_col.find_one({"banti_catalog_pid": str(banti_pid)})
    if not bprod:
        raise ValueError("Banti product not imported")
    target_plans = list(plans_col.find({"product_id": target_product_id}))
    rep = {"linked": [], "unmatched": [], "ambiguous": []}
    for bp in plans_col.find({"product_id": bprod["_id"], "banti_product_id": str(banti_pid)}):
        if bp.get("merged_into"):
            continue
        key = _dur_key(bp.get("banti_duration"))
        matches = [t for t in target_plans if key and _dur_key(t.get("duration") or t.get("name")) == key]
        label = bp.get("duration")
        if not matches:
            rep["unmatched"].append(label); continue
        if len(matches) > 1:
            rep["ambiguous"].append(label); continue
        t = matches[0]
        opts = list(t.get("provider_options") or router.options_for_plan(t))
        opts = [o for o in opts if not (o.get("provider") == "banti" and str(o.get("pid")) == str(banti_pid) and o.get("duration") == bp["banti_duration"])]
        opts.append({"provider": "banti", "pid": str(banti_pid), "duration": bp["banti_duration"],
                     "cost_usd": bp.get("api_cost_usd"), "stock": None,
                     "maintenance": bool(bp.get("maintenance")), "requires_android_id": bool(bp.get("api_requires_android_id"))})
        plans_col.update_one({"_id": t["_id"]}, {"$set": {"provider_options": opts, "delivery_type": "api", "updated_at": _now()}})
        plans_col.update_one({"_id": bp["_id"]}, {"$set": {"merged_into": t["_id"], "active": False, "updated_at": _now()}})
        rep["linked"].append(label)
    return rep


def suggestions(products_col):
    """Existing non-Banti products whose normalized name equals an imported Banti product."""
    out = {}
    for b in products_col.find({"banti_catalog_pid": {"$exists": True}}):
        key = _norm(b.get("name"))
        for p in products_col.find({}):
            if p.get("banti_catalog_pid") or _norm(p.get("name")) != key:
                continue
            out.setdefault(b["banti_catalog_pid"], []).append(str(p["_id"]))
    return out
