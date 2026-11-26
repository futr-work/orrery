"""Import a verified source file into an existing local Orrery database."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measurement import MeasurementService
from measurement_import import import_receipt
from orrery import MissionStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("gsc", "governor", "governor-legacy"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--property", help="Exact GSC domain or URL-prefix property")
    parser.add_argument("--brand", help="Brand used to score answer mentions")
    parser.add_argument("--data-dir", type=Path, required=True, help="Existing local Orrery data folder")
    args = parser.parse_args()
    if not (args.data_dir / "orrery.sqlite3").is_file():
        parser.error("Choose an existing Orrery database")
    if args.file.stat().st_size > 16_000_000:
        parser.error("Receipt exceeds 16 MB")
    service = MeasurementService.from_env(MissionStore(args.data_dir))
    result = import_receipt(service, args.file.read_bytes(), args.kind, args.domain, args.property, args.brand)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
