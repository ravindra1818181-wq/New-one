"""Dry-run and apply exact PanelStore-to-existing-catalog mappings."""
import re
import csv
from datetime import datetime, timezone
from app.db import products, plans, now
from app.provider_routing import _is_maintenance


def norm(value):
    value = str(value or "").casefold().strip()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def norm_duration(value):
    value = norm(value)
    value = re.sub(r"\b(days|day)\b", "day", value)
    value = re.sub(r"\b(hours|hour|hrs|hr)\b", "hour", value)
    value = re.sub(r"\b(minutes|minute|mins|min)\b", "minute", value)
    return value


def compatibility_signature(value):
    tokens = set(norm(value).split())
    groups = (
        {"android", "ios", "iphone", "ipad", "pc", "windows"},
        {"root", "nonroot"},
        {"apkmod", "apk", "external", "internal"},
        {"proxy", "no-proxy"},
        {"safe", "bypass", "replay", "brutal"},
    )
    signature = []
    for group in groups:
        found = sorted(tokens & group)
        signature.append(tuple(found))
    return tuple(signature)


def _is_panelstore_source(product):
    return bool(product.get("panelstore_family_key") or (
        product.get("api_provider") == "panelstore" and product.get("provider_catalog_source") == "panelstore"
    ))


def build_panelstore_mapping_report(apply=False):
    source_products = [p for p in products.find({"active": True}) if _is_panelstore_source(p)]
    target_products = [p for p in products.find({"active": True}) if not _is_panelstore_source(p)]
    report = {"exact_matches": [], "uncertain": [], "unmatched": [], "maintenance": [], "duplicates": []}
    matched_source_products = set()

    for source_product in source_products:
        source_name = norm(source_product.get("name"))
        source_category = norm(source_product.get("category"))
        source_sig = compatibility_signature(source_product.get("name"))
        candidates = []
        for target in target_products:
            if norm(target.get("name")) != source_name:
                continue
            target_category = norm(target.get("category"))
            if source_category and target_category and source_category != target_category:
                continue
            if compatibility_signature(target.get("name")) != source_sig:
                continue
            candidates.append(target)

        source_plans = list(plans.find({"product_id": source_product["_id"], "active": True}))
        if len(candidates) > 1:
            report["duplicates"].append({
                "source_product": source_product.get("name"),
                "source_id": str(source_product["_id"]),
                "candidate_products": [str(x["_id"]) for x in candidates],
                "reason": "More than one exact product/category/compatibility match",
            })
            continue
        if not candidates:
            # Similar names are intentionally not accepted as matches.
            maybe = [
                t for t in target_products
                if source_name and (source_name in norm(t.get("name")) or norm(t.get("name")) in source_name)
            ]
            bucket = report["uncertain"] if maybe else report["unmatched"]
            bucket.append({
                "source_product": source_product.get("name"),
                "source_id": str(source_product["_id"]),
                "reason": "Name is similar but exact identity/category/compatibility match is not established"
                if maybe else "No exact product identity match in existing catalog",
            })
            continue

        target_product = candidates[0]
        target_plans = list(plans.find({"product_id": target_product["_id"], "active": True}))
        for source_plan in source_plans:
            pid = source_plan.get("panelstore_pid")
            cost = source_plan.get("panelstore_api_cost", source_plan.get("api_cost"))
            if pid in (None, "") or cost is None:
                report["unmatched"].append({
                    "source_product": source_product.get("name"),
                    "source_duration": source_plan.get("duration"),
                    "reason": "PanelStore PID or reseller cost missing from imported service record",
                })
                continue
            if _is_maintenance(source_plan):
                report["maintenance"].append({
                    "source_product": source_product.get("name"),
                    "source_duration": source_plan.get("duration"),
                    "pid": pid,
                    "reason": "Source plan marked maintenance/unavailable; not activated or mapped",
                })
                continue
            duration_key = norm_duration(source_plan.get("duration") or source_plan.get("name"))
            duration_matches = [
                tp for tp in target_plans
                if norm_duration(tp.get("duration") or tp.get("name")) == duration_key
            ]
            if len(duration_matches) > 1:
                report["duplicates"].append({
                    "source_product": source_product.get("name"),
                    "source_duration": source_plan.get("duration"),
                    "pid": pid,
                    "reason": "Multiple existing plans have the same normalized duration",
                })
                continue
            if not duration_matches:
                report["unmatched"].append({
                    "source_product": source_product.get("name"),
                    "source_duration": source_plan.get("duration"),
                    "pid": pid,
                    "reason": "No exact duration match under the exact product",
                })
                continue

            target_plan = duration_matches[0]
            target_sig = compatibility_signature(
                f"{target_product.get('name','')} {target_plan.get('duration','')}"
            )
            source_plan_sig = compatibility_signature(
                f"{source_product.get('name','')} {source_plan.get('duration','')}"
            )
            if target_sig != source_plan_sig:
                report["uncertain"].append({
                    "source_product": source_product.get("name"),
                    "source_duration": source_plan.get("duration"),
                    "target_product": target_product.get("name"),
                    "target_duration": target_plan.get("duration"),
                    "pid": pid,
                    "reason": "Device/root/variant compatibility signature differs",
                })
                continue

            entry = {
                "source_product": source_product.get("name"),
                "source_duration": source_plan.get("duration"),
                "target_product": target_product.get("name"),
                "target_duration": target_plan.get("duration"),
                "target_plan_id": str(target_plan["_id"]),
                "pid": pid,
                "reseller_cost": float(cost),
                "stock": source_plan.get("api_stock"),
            }
            report["exact_matches"].append(entry)
            matched_source_products.add(source_product["_id"])
            if apply:
                update = {
                    "panelstore_pid": pid,
                    "panelstore_api_cost": float(cost),
                    "panelstore_source_product_id": str(source_product["_id"]),
                    "panelstore_source_plan_id": str(source_plan["_id"]),
                    "panelstore_mapped_at": now(),
                    # Make a previously manual plan eligible for API routing while
                    # retaining its existing customer-facing product and price.
                    "delivery_type": "api",
                }
                if source_plan.get("api_stock") is not None:
                    update["panelstore_stock"] = source_plan.get("api_stock")
                plans.update_one({"_id": target_plan["_id"]}, {"$set": update})
                plans.update_one(
                    {"_id": source_plan["_id"]},
                    {"$set": {"mapping_shadowed": True, "updated_at": now()}},
                )

        if apply and source_plans and all(
            p.get("mapping_shadowed") is True or any(
                m.get("source_product") == source_product.get("name")
                and m.get("source_duration") == p.get("duration")
                for m in report["exact_matches"]
            )
            for p in source_plans
        ):
            products.update_one(
                {"_id": source_product["_id"]},
                {"$set": {"provider_catalog_only": True, "updated_at": now()}},
            )

    report["summary"] = {k: len(v) for k, v in report.items() if isinstance(v, list)}
    report["applied"] = bool(apply)
    return report


def build_banti_mapping_report(csv_path, apply=False, usd_rate=28.0):
    """Map a supplied Banti reference CSV to existing plans by exact product + duration."""
    report = {"exact_matches": [], "uncertain": [], "unmatched": [], "maintenance": [], "duplicates": []}
    all_products = [p for p in products.find({"active": True}) if not _is_panelstore_source(p)]
    with open(csv_path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"product_name", "pid", "duration", "pro_usd"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError("Banti CSV must include: product_name,pid,duration,pro_usd")

        for row in reader:
            name = str(row.get("product_name") or "").strip()
            pid = str(row.get("pid") or "").strip()
            duration = str(row.get("duration") or "").strip()
            try:
                usd = float(str(row.get("pro_usd") or "").replace("$", "").replace(",", "."))
            except (TypeError, ValueError):
                report["unmatched"].append({"product": name, "duration": duration, "pid": pid, "reason": "Missing/invalid Pro USD cost"})
                continue
            if not name or not pid or not duration or usd < 0:
                report["unmatched"].append({"product": name, "duration": duration, "pid": pid, "reason": "Missing product name, PID, duration or valid Pro USD cost"})
                continue
            maintenance = str(row.get("maintenance") or "").strip().casefold() in {"1", "true", "yes", "on", "maintenance", "under maintenance"}
            stock_text = str(row.get("stock") or "").strip().casefold()
            unavailable_stock = stock_text in {"0", "0.0", "out of stock", "sold out", "unavailable", "maintenance", "empty"}
            if maintenance or unavailable_stock:
                report["maintenance"].append({
                    "product": name, "duration": duration, "pid": pid,
                    "reason": "Banti reference marks this plan under maintenance or unavailable",
                })
                continue

            candidates = [
                p for p in all_products
                if norm(p.get("name")) == norm(name)
                and compatibility_signature(p.get("name")) == compatibility_signature(name)
                and (not row.get("category") or not p.get("category") or norm(p.get("category")) == norm(row.get("category")))
            ]
            if len(candidates) > 1:
                report["duplicates"].append({"product": name, "duration": duration, "pid": pid, "reason": "Multiple exact product/category/compatibility matches"})
                continue
            if not candidates:
                maybe = [p for p in all_products if norm(name) and (norm(name) in norm(p.get("name")) or norm(p.get("name")) in norm(name))]
                target = report["uncertain"] if maybe else report["unmatched"]
                target.append({"product": name, "duration": duration, "pid": pid, "reason": "Similar product name exists but exact identity is not established" if maybe else "No exact product match"})
                continue

            product = candidates[0]
            target_plans = list(plans.find({"product_id": product["_id"], "active": True}))
            matches = [pl for pl in target_plans if norm_duration(pl.get("duration") or pl.get("name")) == norm_duration(duration)]
            if len(matches) > 1:
                report["duplicates"].append({"product": name, "duration": duration, "pid": pid, "reason": "Multiple plans have the same normalized duration"})
                continue
            if not matches:
                report["unmatched"].append({"product": name, "duration": duration, "pid": pid, "reason": "No exact duration match"})
                continue
            plan = matches[0]
            if compatibility_signature(f"{product.get('name','')} {plan.get('duration','')}") != compatibility_signature(f"{name} {duration}"):
                report["uncertain"].append({"product": name, "duration": duration, "pid": pid, "reason": "Device/root/variant compatibility differs"})
                continue

            inr = round(usd * float(usd_rate), 2)
            entry = {
                "product": name, "duration": duration, "target_product": product.get("name"),
                "target_duration": plan.get("duration"), "target_plan_id": str(plan["_id"]),
                "pid": pid, "pro_usd": usd, "cost_inr_at_rate": inr,
                "stock": row.get("stock") or "",
            }
            report["exact_matches"].append(entry)
            if apply:
                update = {
                    "banti_product_id": pid,
                    "banti_duration": duration,
                    "banti_api_cost_usd": usd,
                    "banti_api_cost_inr": inr,
                    "banti_requires_android_id": str(row.get("android_id_required") or "").strip().casefold() in {"1", "true", "yes", "on"},
                    "banti_mapped_at": now(),
                    "delivery_type": "api",
                }
                stock = str(row.get("stock") or "").strip()
                if stock.isdigit():
                    update["banti_stock"] = int(stock)
                if not plan.get("panelstore_pid"):
                    update.update({"api_provider": "banti", "api_cost_usd": usd, "api_cost": inr, "api_cost_inr": inr})
                else:
                    update["api_provider"] = "panelstore"
                plans.update_one({"_id": plan["_id"]}, {"$set": update})

    report["summary"] = {k: len(v) for k, v in report.items() if isinstance(v, list)}
    report["applied"] = bool(apply)
    report["usd_rate"] = float(usd_rate)
    return report
