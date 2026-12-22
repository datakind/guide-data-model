"""Deterministic XLSX extraction for the GUIDE data model workbook layout. Never executes cell text."""
import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import openpyxl

VERSION = "1.0.0"
# Repo root (this file lives in <repo>/scripts/), so defaults work wherever the repo is cloned.
REPO_ROOT = Path(__file__).resolve().parents[2]

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def normalize(value):
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite number cannot be represented in strict JSON")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ValueError(f"Unsupported cell type: {type(value).__name__}")

def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".conversion-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def convert(source, profile_path, destination):
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    source_hash = digest(source)
    profile_hash = digest(profile_path)
    job_id = hashlib.sha256(f"{source_hash}:{profile_hash}:{VERSION}".encode()).hexdigest()
    book = openpyxl.load_workbook(source, data_only=False)
    try:
        if book.sheetnames != list(profile["sheets"]):
            raise ValueError(f"Sheet layout changed: {book.sheetnames}")
        result = {
            "format_version": VERSION,
            "source": {"filename": source.name, "sha256": source_hash},
            "conversion": {
                "job_id": job_id, "profile_sha256": profile_hash,
                "openpyxl_version": openpyxl.__version__,
                "rules": {"blank_cells": "null", "dates": "ISO 8601; no timezone inferred",
                          "headers": "exact original text", "formulas": "reject",
                          "scope": "cell values, hyperlinks and notes; not visual formatting"},
            },
            "sheets": {},
        }
        stats = {}
        for sheet in book:
            layout = profile["sheets"][sheet.title]
            header_row = layout["header_row"]
            headers = [c.value for c in sheet[header_row]]
            if headers != layout["headers"] or len(set(headers)) != len(headers):
                raise ValueError(f"{sheet.title}: missing, duplicate or changed headers")
            expected_merges = set(layout.get("allowed_merged_ranges", []))
            actual_merges = {str(merged) for merged in sheet.merged_cells.ranges}
            if actual_merges != expected_merges:
                raise ValueError(
                    f"{sheet.title}: merged cells require an explicit mapping: "
                    f"{sorted(actual_merges)}"
                )
            end = layout.get("last_data_row", sheet.max_row)
            exported = {"header_row": header_row, "headers": headers, "records": [],
                        "source_rows": [], "non_table_rows": [], "blank_rows": [],
                        "date_cells": [], "hyperlinks": {}, "cell_notes": {}}
            nonempty = 0
            for row in sheet:
                row_number = row[0].row
                values = []
                for cell in row:
                    if cell.data_type in ("f", "e"):
                        raise ValueError(f"{sheet.title}!{cell.coordinate}: formula or Excel error")
                    values.append(normalize(cell.value))
                    nonempty += cell.value is not None
                    if isinstance(cell.value, (dt.datetime, dt.date, dt.time)):
                        exported["date_cells"].append({"cell": cell.coordinate,
                            "source_type": type(cell.value).__name__, "number_format": cell.number_format})
                    if cell.hyperlink:
                        exported["hyperlinks"][cell.coordinate] = {
                            "target": cell.hyperlink.target, "location": cell.hyperlink.location}
                    if cell.comment:
                        exported["cell_notes"][cell.coordinate] = {
                            "text": cell.comment.text, "author": cell.comment.author}
                if row_number == header_row:
                    continue
                if all(v is None for v in values):
                    exported["blank_rows"].append(row_number)
                elif header_row < row_number <= end:
                    exported["records"].append(dict(zip(headers, values)))
                    exported["source_rows"].append(row_number)
                else:
                    exported["non_table_rows"].append({"row": row_number, "values": values})
            result["sheets"][sheet.title] = exported
            # Reconstruct every source row, including headers and notes, and compare all values.
            reconstructed = {header_row: headers}
            reconstructed.update({r: [record[h] for h in headers]
                for r, record in zip(exported["source_rows"], exported["records"])})
            reconstructed.update({r["row"]: r["values"] for r in exported["non_table_rows"]})
            reconstructed.update({r: [None] * len(headers) for r in exported["blank_rows"]})
            for row in sheet:
                assert reconstructed[row[0].row] == [normalize(c.value) for c in row]
            stats[sheet.title] = {"records": len(exported["records"]),
                "nonempty_cells_verified": nonempty, "source_rows": sheet.max_row,
                "source_columns": sheet.max_column, "date_cells": len(exported["date_cells"]),
                "non_table_rows": len(exported["non_table_rows"])}
        if digest(source) != source_hash:
            raise ValueError("Source changed during conversion; retry after upload completes")
        # Validate JSON serialization before publishing anything.
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        assert json.loads(encoded) == result
        atomic_json(destination, result)
        saved = json.loads(destination.read_text(encoding="utf-8"))
        assert saved == result
        report = {"status": "passed", "job_id": job_id, "source_sha256": source_hash,
            "output_sha256": digest(destination), "sheets": stats,
            "total_records": sum(s["records"] for s in stats.values()),
            "total_nonempty_cells_verified": sum(s["nonempty_cells_verified"] for s in stats.values()),
            "checks": ["exact sheet layout and headers", "no formulas or Excel errors",
                "all source cell values reconciled", "source unchanged during processing",
                "strict JSON serialization and saved-file round trip"],
            "scope": "Extraction correctness; does not validate the UDTS model's business rules or relationships."}
        atomic_json(destination.with_suffix(".validation.json"), report)
        return report
    finally:
        book.close()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, default=REPO_ROOT / "guide_data_model_schema_v1.0.1.xlsx")
    parser.add_argument("output", nargs="?", type=Path, default=REPO_ROOT / "guide_data_model_schema_v1.0.1.json")
    parser.add_argument("--profile", type=Path, default=Path(__file__).with_name("guide_dm_profile.json"))
    args = parser.parse_args()
    try:
        report = convert(args.source, args.profile, args.output)
        print(json.dumps({"status": report["status"], "total_records": report["total_records"]}))
    except Exception as error:
        parser.exit(1, f"Conversion failed: {error}\n")
