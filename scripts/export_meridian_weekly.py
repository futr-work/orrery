"""Export a Meridian-ready weekly CSV and readiness manifest from an existing Orrery database."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measurement import MeasurementService
from meridian_export import build_meridian_weekly_export, write_meridian_csv
from orrery import MissionStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", required=True, help="Target domain to export (e.g., callfinix.com)")
    parser.add_argument("--data-dir", type=Path, required=True, help="Existing local Orrery data folder")
    parser.add_argument("--csv", type=Path, required=True, help="Output path for Meridian-ready weekly CSV")
    parser.add_argument("--manifest", type=Path, help="Optional output path for readiness JSON manifest")
    parser.add_argument("--brand-term", action="append", default=[], help="Brand query token/phrase (repeatable)")
    parser.add_argument("--default-geo", default="US", help="Default geo code for Property-level series")
    parser.add_argument("--paid-channels", type=int, default=0, help="Number of paid channels to merge later (>= 0)")
    parser.add_argument("--method", default=None, help="Optional exact observation method filter")
    args = parser.parse_args()

    if args.paid_channels < 0:
        parser.error("--paid-channels must be >= 0")
    if not (args.data_dir / "orrery.sqlite3").is_file():
        parser.error("Choose an existing Orrery database")

    service = MeasurementService.from_env(MissionStore(args.data_dir))
    overview = service.overview()
    bundle = build_meridian_weekly_export(
        overview,
        args.domain,
        brand_terms=args.brand_term,
        default_geo=args.default_geo,
        paid_channel_count=args.paid_channels,
        method=args.method,
    )
    if not bundle["rows"]:
        print(
            json.dumps({
                "error": f"No complete Mon-Sun summable observations matched domain {bundle['domain']!r}.",
                "schema_version": bundle["schema_version"],
                "domain": bundle["domain"],
                "readiness": bundle["readiness"],
            }, indent=2),
            file=sys.stderr,
        )
        sys.exit(1)

    write_meridian_csv(bundle, args.csv)
    manifest_payload = {
        "schema_version": bundle["schema_version"],
        "domain": bundle["domain"],
        "readiness": bundle["readiness"],
    }
    if args.manifest:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"csv": str(args.csv), **manifest_payload}, indent=2))


if __name__ == "__main__":
    main()
