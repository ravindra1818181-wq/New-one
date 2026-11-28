"""Generate a dry-run report and optionally apply exact PanelStore mappings.

Run from the project root:
  python -m scripts.provider_mapping_report
  python -m scripts.provider_mapping_report --apply

No live API purchases are made. The script reads the existing MongoDB catalog.
"""
import argparse
import csv
import json
from pathlib import Path
from app.provider_mapping import build_panelstore_mapping_report, build_banti_mapping_report
from app.integrations.banti_api import usd_rate as banti_usd_rate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Apply only unique exact matches")
    parser.add_argument("--banti-csv", help="Optional Banti reference CSV to include in the same report")
    parser.add_argument("--output-dir", default="reports")
    args = parser.parse_args()

    report = {"panelstore": build_panelstore_mapping_report(apply=args.apply)}
    if args.banti_csv:
        report["banti"] = build_banti_mapping_report(args.banti_csv, apply=args.apply, usd_rate=banti_usd_rate())
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "provider_mapping_report.json"
    csv_path = out / "provider_mapping_exact_matches.csv"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    rows = []
    fields = ["provider", "product", "duration", "source_product", "source_duration",
              "target_product", "target_duration", "target_plan_id", "pid",
              "reseller_cost", "pro_usd", "cost_inr_at_rate", "stock"]
    for provider, section in report.items():
        for row in section.get("exact_matches", []):
            rows.append({"provider": provider, **row})
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    print(json.dumps({
        "applied": args.apply,
        "summary": {name: section.get("summary", {}) for name, section in report.items()},
        "json_report": str(json_path),
        "exact_match_csv": str(csv_path),
    }, indent=2))


if __name__ == "__main__":
    main()
