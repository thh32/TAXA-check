#!/usr/bin/env python3
"""Remove placeholder labels from normalized TAXA-check data.

Usage:
    python build/filter_placeholders.py \
        output/lpsn_normalized.json \
        output/seqcode_normalized.json

Each supplied JSON file is filtered in place. A combined audit is written to:
    output/placeholder_filter_report.json

Removed:
    Placeholder labels that are not names (digits, genome database rank
    prefixes, "not assigned to ..." labels and generic terms such as
    "species").

Kept but reported:
    Names without standing in nomenclature, for example "Firmicutes" or
    SeqCode Registry names with the status "Automated discovery". These stay
    in the database so TAXA-check can recognise them and mark them as not
    valid in the ICNP or SeqCode. They are excluded from the summary charts
    by the analysis script.

Standing in nomenclature is defined as:
    - LPSN records: the validly_published field names a code (e.g. "ICNP").
    - SeqCode Registry records: the status "Valid (SeqCode)",
      "Valid (ICNP)" or "Valid (ICNafp)".
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any


SEQCODE_VALID = re.compile(r"\bvalid\s*\(", re.IGNORECASE)

NOT_ASSIGNED = re.compile(
    r"\bnot\s+assigned\s+to\s+"
    r"(?:domain|kingdom|phylum|class|order|family|genus|species|subspecies)\b",
    re.IGNORECASE,
)

# Genome database placeholder prefixes, for example f__R501 or g__UBA6910.
RANK_PREFIX = re.compile(r"^[dpcofgs]__", re.IGNORECASE)

# Prokaryotic names never contain digits, so any digit indicates a
# placeholder label such as UBA1875 or DSM-16500.
CONTAINS_DIGIT = re.compile(r"\d")

PLACEHOLDER_NAMES = {
    "species", "sp", "spp", "genus", "genera", "family", "families",
    "order", "class", "phylum", "kingdom", "domain", "strain", "isolate",
    "bacterium", "bacteria", "archaeon", "archaea", "organism",
    "microorganism", "microbe", "uncultured", "unclassified", "unknown",
    "candidate",
}

PLACEHOLDER_PHRASES = (
    "uncultured bacterium",
    "uncultured organism",
    "unclassified bacterium",
    "unclassified organism",
    "unknown bacterium",
    "unknown organism",
    "candidate taxon",
)

NAME_FIELDS = ("name", "display_name", "full_name", "scientific_name", "taxon_name")


def text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def candidate_values(record):
    """Return every non-empty name field of a record and its raw record."""
    values = [record.get(field) for field in NAME_FIELDS]
    raw = record.get("raw")
    if isinstance(raw, dict):
        values.extend(raw.get(field) for field in NAME_FIELDS)
    return [text(value) for value in values if text(value)]


def has_standing(record):
    """Return True when the record has standing in nomenclature."""
    source = text(record.get("source"))

    if source == "SeqCode Registry":
        return bool(SEQCODE_VALID.search(text(record.get("status"))))

    if source == "LPSN":
        value = record.get("validly_published")
        if value is True:
            return True
        validity = text(value).casefold()
        if not validity or validity in {"false", "no"}:
            return False
        return "not" not in validity.split()

    return True


def removal_reason(record):
    """Return the reason a record should be removed, or None to keep it."""
    name = text(record.get("name")).strip("\"“”'‘’")

    if RANK_PREFIX.match(name):
        return "genome database rank-prefixed placeholder"

    if CONTAINS_DIGIT.search(name):
        return "placeholder label containing digits"

    for value in candidate_values(record):
        normalized = re.sub(r"\s+", " ", value).strip().casefold()
        unquoted = normalized.strip("\"“”'‘’")

        if NOT_ASSIGNED.search(value):
            return "not-assigned classification placeholder"

        if unquoted in PLACEHOLDER_NAMES:
            return "generic taxonomic placeholder"

        if any(phrase in normalized for phrase in PLACEHOLDER_PHRASES):
            return "uncultured or unclassified placeholder"

    return None


def process_file(path):
    if not path.exists():
        raise SystemExit("Input file does not exist: " + str(path))

    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise SystemExit("Expected a JSON list in " + str(path))

    retained = []
    removed = []
    reasons = Counter()
    without_standing = []

    for record in records:
        if not isinstance(record, dict):
            continue

        reason = removal_reason(record)

        if reason:
            removed.append({
                "name": record.get("name"),
                "rank": record.get("rank"),
                "source": record.get("source"),
                "status": record.get("status"),
                "record_no": record.get("record_no"),
                "reason": reason,
            })
            reasons[reason] += 1
            continue

        retained.append(record)

        if not has_standing(record):
            without_standing.append({
                "name": record.get("name"),
                "source": record.get("source"),
                "status": record.get("status"),
                "validly_published": record.get("validly_published"),
                "correct_name": record.get("correct_name") or record.get("current_name"),
            })

    path.write_text(json.dumps(retained, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "file": str(path),
        "records_before": len(records),
        "records_after": len(retained),
        "records_removed": len(removed),
        "reasons": dict(reasons),
        "retained_without_standing": len(without_standing),
        "without_standing": without_standing,
        "removed": removed,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="+", help="Normalized JSON files to filter in place")
    parser.add_argument("--report", default="output/placeholder_filter_report.json")
    args = parser.parse_args()

    results = [process_file(Path(filename)) for filename in args.files]

    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(
            {
                "files_processed": len(results),
                "total_removed": sum(r["records_removed"] for r in results),
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    for result in results:
        print(
            f"{result['file']}: {result['records_before']:,} -> "
            f"{result['records_after']:,}; removed {result['records_removed']:,}"
        )
        for reason, count in sorted(result["reasons"].items(), key=lambda item: -item[1]):
            print(f"    {count:>6,}  {reason}")
        print(
            f"    kept without standing in nomenclature: "
            f"{result['retained_without_standing']:,}"
        )

    print("Audit:", report_path)


if __name__ == "__main__":
    main()
