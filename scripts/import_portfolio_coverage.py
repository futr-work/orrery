"""Enroll declared business properties and owned authority targets for coverage reporting."""
import argparse
import hashlib
from pathlib import Path
import sys
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measurement import MeasurementService, _LABEL
from orrery import MissionStore


def declared_domains(content):
    result, unresolved = {}, []
    for line in content.splitlines():
        cells = [part.strip() for part in line.strip().strip("|").split("|")]
        if len(cells) != 7 or cells[2] not in {"business-product", "owned authority"}:
            continue
        domain = cells[0].lower()
        if len(domain.split(".")) < 2 or not all(_LABEL.fullmatch(part) for part in domain.split(".")):
            unresolved.append(domain)
            continue
        result[domain] = cells[2]
    if not result:
        raise ValueError("No business or owned authority domains found")
    return result, unresolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("--data-dir", required=True, type=Path)
    args = parser.parse_args()
    if not (args.data_dir / "orrery.sqlite3").is_file():
        parser.error("Choose an existing Orrery database")
    content = args.inventory.read_bytes()
    domains, unresolved = declared_domains(content.decode())
    source = hashlib.sha256(content).hexdigest()
    store = MissionStore(args.data_dir)
    MeasurementService(store)
    with closing(store._connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM measurement_portfolio WHERE inventory=?", ("authority-network-001/PORTFOLIO.md",))
        db.executemany("INSERT INTO measurement_portfolio VALUES (?, ?, ?, ?)", [
            ("authority-network-001/PORTFOLIO.md", domain, role, source) for domain, role in domains.items()
        ])
    for label in unresolved:
        print(f"Unresolved group, needs exact domains: {label}")
    print(f"Recorded coverage membership for {len(domains)} declared domains. Source SHA-256 {source}.")


if __name__ == "__main__":
    main()
