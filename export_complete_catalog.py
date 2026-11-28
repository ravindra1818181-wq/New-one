import asyncio
from collections import defaultdict
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

from app.db import products, plans, settings
from app.integrations.panelstore_api import PanelStoreAPI

OUTPUT = "HAPPY_KEYS_COMPLETE_PRODUCT_CATALOG.pdf"

def setting(key, default=None):
    row = settings.find_one({"key": key}) or {}
    return row.get("value", default)

try:
    RATE = float(setting("banti_usd_inr_rate", 28) or 28)
    if RATE <= 0:
        RATE = 28
except Exception:
    RATE = 28

def s(v, default="-"):
    return default if v is None or v == "" else str(v)

def oid(v):
    return str(v) if v is not None else ""

product_docs = list(products.find({}))
plan_docs = list(plans.find({}))
product_map = {oid(p.get("_id")): p for p in product_docs}

# One shared alphabetical catalog; exact names only.
catalog = defaultdict(list)
seen = set()

def add(name, provider, pid, duration, cost, stock,
        status, retail, category, extra="-"):
    name = s(name, "Unlisted product").strip()
    key = (
        name.casefold(), provider.casefold(), s(pid),
        s(duration).casefold(), s(cost), s(stock)
    )
    if key in seen:
        return
    seen.add(key)
    catalog[name].append([
        provider, s(pid), s(duration), s(cost), s(stock),
        s(status), s(retail), s(category), s(extra)
    ])

def product_for(plan):
    return product_map.get(oid(plan.get("product_id")), {})

async def main():
    live_count = 0
    live_error = None

    # PanelStore live read-only services
    try:
        response = await PanelStoreAPI().services()
        services = response.get("services", []) if isinstance(response, dict) else []
        for x in services if isinstance(services, list) else []:
            live_count += 1
            price = x.get("price")
            retail = x.get("retail_price")
            add(
                x.get("panel_name") or x.get("product_name") or x.get("name"),
                "PanelStore",
                x.get("pid") or x.get("service_id"),
                x.get("duration") or x.get("name"),
                f"₹{price}" if price is not None else "-",
                x.get("stock"),
                x.get("status"),
                f"₹{retail}" if retail is not None else "-",
                x.get("category")
            )
    except Exception as e:
        live_error = str(e)[:200]

    # Saved plan snapshots and provider options
    for plan in plan_docs:
        prod = product_for(plan)
        name = prod.get("name") or plan.get("product_name") or "Unlinked product"
        category = plan.get("category") or prod.get("category") or "-"

        provider = str(plan.get("api_provider") or "").lower()

        # PanelStore database-only plans
        if provider == "panelstore" or plan.get("panelstore_pid") is not None:
            pid = plan.get("panelstore_pid") or plan.get("service_id")
            cost = plan.get("panelstore_api_cost")
            if cost is None:
                cost = plan.get("panelstore_cost", plan.get("api_cost"))
            stock = plan.get("panelstore_stock")
            if stock is None:
                stock = plan.get("api_stock")
            retail = plan.get("retail_price") or plan.get("user_price")
            add(
                name, "PanelStore", pid,
                plan.get("duration") or plan.get("name"),
                f"₹{cost}" if cost is not None else "-",
                stock, "Maintenance" if plan.get("maintenance") else "Available",
                f"₹{retail}" if retail is not None else "-", category
            )

        # Banti direct plan records
        if (provider == "banti" or plan.get("banti_product_id") is not None
                or plan.get("banti_catalog_pid") is not None):
            pid = plan.get("banti_product_id") or plan.get("banti_catalog_pid")
            if pid is None:
                pid = prod.get("banti_catalog_pid")
            usd = plan.get("api_cost_usd")
            if usd is None:
                usd = plan.get("banti_api_cost_usd")
            inr = plan.get("api_cost_inr")
            if inr is None:
                inr = plan.get("banti_api_cost_inr")
            if inr is None and usd is not None:
                try:
                    inr = float(usd) * RATE
                except Exception:
                    pass
            cost = f"${usd} / ₹{float(inr):.2f}" if usd is not None and inr is not None else s(inr)
            stock = plan.get("banti_stock_snapshot")
            if stock is None:
                stock = plan.get("banti_stock")
            retail = plan.get("banti_list_user_price")
            reseller = plan.get("banti_list_reseller_price")
            add(
                name, "Banti", pid,
                plan.get("banti_duration") or plan.get("duration") or plan.get("name"),
                cost, stock,
                "Maintenance" if plan.get("maintenance") else "Available",
                f"₹{retail}" if retail is not None else "-",
                category,
                f"U: {s(retail)} | R: {s(reseller)}"
            )

        # Banti options attached to plans from another provider
        options = plan.get("provider_options") or []
        if isinstance(options, dict):
            options = list(options.values())
        if isinstance(options, list):
            for opt in options:
                if not isinstance(opt, dict):
                    continue
                if str(opt.get("provider", "")).lower() != "banti":
                    continue
                usd = opt.get("api_cost_usd", opt.get("cost_usd"))
                inr = opt.get("api_cost_inr", opt.get("cost_inr"))
                if inr is None and usd is not None:
                    try:
                        inr = float(usd) * RATE
                    except Exception:
                        pass
                cost = f"${usd} / ₹{float(inr):.2f}" if usd is not None and inr is not None else s(inr)
                add(
                    name, "Banti",
                    opt.get("product_id") or opt.get("pid"),
                    opt.get("duration") or plan.get("duration") or plan.get("name"),
                    cost, opt.get("stock"),
                    "Maintenance" if opt.get("maintenance") else "Available",
                    "-", category
                )

    # Keep Banti catalog products visible even if a plan is missing.
    for prod in product_docs:
        if (str(prod.get("api_provider") or "").lower() == "banti"
                or prod.get("banti_catalog_pid") is not None):
            if not any(
                row[0] == "Banti"
                for row in catalog.get(s(prod.get("name")), [])
            ):
                add(
                    prod.get("name"), "Banti",
                    prod.get("banti_catalog_pid"), "-", "-", "-",
                    "No saved plan", "-", prod.get("category")
                )

    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "MainTitle", parent=styles["Title"],
        alignment=TA_CENTER, fontSize=17, leading=21
    )
    small = ParagraphStyle(
        "SmallText", parent=styles["BodyText"],
        fontSize=6.8, leading=8
    )
    section = ParagraphStyle(
        "Section", parent=styles["Heading2"],
        fontSize=10, leading=12, spaceBefore=7, spaceAfter=3
    )

    doc = SimpleDocTemplate(
        OUTPUT, pagesize=landscape(A4),
        leftMargin=8*mm, rightMargin=8*mm,
        topMargin=9*mm, bottomMargin=10*mm
    )

    story = [
        Paragraph("HAPPY KEYS — COMBINED PRODUCT CATALOG A–Z", title),
        Spacer(1, 2*mm),
        Paragraph(
            f"Generated: {datetime.now().strftime('%d-%m-%Y %H:%M')} "
            f"| PanelStore live services: {live_count} "
            f"| Banti USD rate: ₹{RATE} | Read-only report",
            small
        )
    ]

    if live_error:
        story.append(Paragraph(
            "PanelStore live API unavailable; database snapshot used where available: "
            + s(live_error), small
        ))

    headers = [
        "Provider", "PID", "Duration / Plan", "Provider Cost",
        "Stock", "Status", "Retail Price", "Category", "Other Prices"
    ]

    for name in sorted(catalog, key=str.casefold):
        story.append(Paragraph(name, section))
        rows = [[Paragraph(f"<b>{h}</b>", small) for h in headers]]
        entries = sorted(
            catalog[name],
            key=lambda r: (r[0].casefold(), r[2].casefold(), r[1])
        )
        for entry in entries:
            rows.append([Paragraph(s(v), small) for v in entry])

        table = Table(
            rows,
            colWidths=[21*mm, 13*mm, 27*mm, 33*mm, 14*mm,
                       25*mm, 23*mm, 29*mm, 35*mm],
            repeatRows=1
        )
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9EAF7")),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        story.append(table)
        story.append(Spacer(1, 2*mm))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.drawString(8*mm, 5*mm, "HAPPY KEYS — Combined provider comparison")
        canvas.drawRightString(landscape(A4)[0]-8*mm, 5*mm, f"Page {doc.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)

    print("COMBINED PDF CREATED:", OUTPUT)
    print("Unique alphabetical product names:", len(catalog))
    print("Combined provider plan rows:", sum(len(v) for v in catalog.values()))
    print("PanelStore live services:", live_count)
    print("Banti USD rate:", RATE)

if __name__ == "__main__":
    asyncio.run(main())
