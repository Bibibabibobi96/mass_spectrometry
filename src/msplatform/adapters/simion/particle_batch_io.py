"""SIMION particle_id CSV and native per-batch summary file operations.

These codecs preserve the supplied row order, ID offsets and summary dialect.
Partition choice, admission and native execution belong to their callers.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
from typing import Any
import zipfile


def merge_rebased_particle_csvs(
    batches: list[tuple[Path, int]], output: Path
) -> None:
    """Merge batch CSVs while restoring canonical global particle IDs.

    Rows remain in batch and solver emission order.  This supports both event
    tables (multiple rows per particle) and trajectory tables. The particle_id
    column is selected by name; the original column order is preserved.
    """
    if not batches:
        raise ValueError("at least one batch CSV is required")
    expected_header: list[str] | None = None
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as destination:
        writer: csv.DictWriter | None = None
        for source, offset in batches:
            if offset < 0:
                raise ValueError("SIMION particle ID offset must be non-negative")
            with source.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if not reader.fieldnames or reader.fieldnames.count("particle_id") != 1:
                    raise ValueError(f"batch CSV requires exactly one particle_id column: {source}")
                if expected_header is None:
                    expected_header = list(reader.fieldnames)
                    writer = csv.DictWriter(destination, fieldnames=expected_header)
                    writer.writeheader()
                elif reader.fieldnames != expected_header:
                    raise ValueError(f"batch CSV header differs: {source}")
                assert writer is not None
                for row in reader:
                    try:
                        local_id = int(row["particle_id"])
                    except (KeyError, ValueError) as error:
                        raise ValueError(f"batch CSV has an invalid particle ID: {source}") from error
                    if local_id < 1:
                        raise ValueError(f"batch CSV has a non-positive particle ID: {source}")
                    row["particle_id"] = str(local_id + offset)
                    writer.writerow(row)


def merge_simion_summaries(
    summaries: list[Path], batch_plan: dict[str, Any], output: Path
) -> None:
    """Aggregate per-batch SIMION summaries under one validated batch plan."""
    if not summaries:
        raise ValueError("at least one batch summary is required")
    documents = [json.loads(path.read_text(encoding="utf-8-sig")) for path in summaries]
    first = documents[0]
    for field in ("solver", "mode", "operating_point", "parent_resolved_design_sha256"):
        if any(document.get(field) != first.get(field) for document in documents[1:]):
            raise ValueError(f"batch summary field differs: {field}")
    for field in ("particles", "census_plane_crossings", "hits"):
        if any(not isinstance(document.get(field), int) for document in documents):
            raise ValueError(f"batch summary lacks integer {field}")
    result = dict(first)
    for field in ("particles", "census_plane_crossings", "hits"):
        result[field] = sum(document[field] for document in documents)
    if result["particles"] != batch_plan["particle_count"]:
        raise ValueError("batch summaries do not cover the planned particle population")
    result["transmission"] = result["census_plane_crossings"] / result["particles"]
    result["batch_execution"] = {
        "dispatch": batch_plan["dispatch"],
        "batch_count": batch_plan["batch_count"],
        "particle_id_intervals": [
            {"first": item["particle_id_min"], "last": item["particle_id_max"]}
            for item in batch_plan["batches"]
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


def count_csv_rows(path: Path, event: str | None = None, status: str | None = None) -> int:
    """Stream-count CSV rows, optionally under exact event/status selectors."""
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None:
            raise ValueError(f"CSV lacks a header: {path}")
        if event is not None and "event" not in reader.fieldnames:
            raise ValueError(f"CSV lacks event column: {path}")
        if status is not None and "status" not in reader.fieldnames:
            raise ValueError(f"CSV lacks status column: {path}")
        return sum(1 for row in reader if (event is None or row["event"] == event) and (status is None or row["status"] == status))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--merge-rebase-csv", action="store_true")
    parser.add_argument("--batch-csv", action="append", nargs=2, metavar=("PATH", "OFFSET"))
    parser.add_argument("--merge-summaries", action="store_true")
    parser.add_argument("--batch-summary", action="append", type=Path)
    parser.add_argument("--batch-plan", type=Path)
    parser.add_argument("--count-csv", type=Path)
    parser.add_argument("--event")
    parser.add_argument("--status")
    args = parser.parse_args()
    if args.count_csv:
        if args.merge_rebase_csv or args.merge_summaries:
            parser.error("CSV count accepts no batch or merge arguments")
        result = {"rows": count_csv_rows(args.count_csv, args.event, args.status)}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result) + "\n", encoding="utf-8")
        print(f"SIMION_PARTICLE_CSV_COUNT=PASS ROWS={result['rows']}")
        return 0
    if args.merge_rebase_csv:
        batches = [(Path(path), int(offset)) for path, offset in args.batch_csv or []]
        merge_rebased_particle_csvs(batches, args.output)
        print(f"SIMION_PARTICLE_CSV_MERGE=PASS BATCHES={len(batches)}")
        return 0
    if args.merge_summaries:
        if not args.batch_plan:
            parser.error("summary merge requires only --batch-plan and --batch-summary")
        batch_plan = json.loads(args.batch_plan.read_text(encoding="utf-8-sig"))
        merge_simion_summaries(args.batch_summary or [], batch_plan, args.output)
        print(f"SIMION_SUMMARY_MERGE=PASS BATCHES={len(args.batch_summary or [])}")
        return 0
    parser.error("file operation requires --count-csv, --merge-rebase-csv or --merge-summaries")


def read_native_particle_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames or [], list(reader)


def write_native_particle_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_worker_csv_archive(run: Path, archive: Path, records: list[dict]) -> None:
    """Write and flush the unchanged exact raw worker ZIP encoding."""
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for record in records:
            with (run / record["path"]).open("rb") as source, bundle.open(record["path"], "w", force_zip64=True) as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
    with archive.open("rb+") as stream:
        stream.flush()
        os.fsync(stream.fileno())

def restore_worker_csv_archive(archive: Path, run: Path, names: list[str], records: list[dict]) -> None:
    """Restore only the admitted original CSV members with exact bytes and failure order."""
    with zipfile.ZipFile(archive) as bundle:
        if bundle.namelist() != names:
            raise ValueError("partial archive member inventory differs")
        for item in records:
            destination = run / item["path"]
            digest, count = hashlib.sha256(), 0
            with bundle.open(item["path"]) as src, destination.open("xb") as dst:
                while block := src.read(1024 * 1024):
                    dst.write(block)
                    digest.update(block)
                    count += len(block)
            if count != item["bytes"] or digest.hexdigest().upper() != item["sha256"]:
                raise ValueError("partial archive member identity differs")
if __name__ == "__main__":
    raise SystemExit(main())
