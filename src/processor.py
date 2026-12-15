#!/usr/bin/env python3
"""CSV processor: cleans the 'tips' dataset, writes a JSON summary and a filtered CSV.

Malformed rows are never fatal: they are logged and written to a rejects file.
Compatible with Python 3.6+.
"""
import argparse
import csv
import json
import logging
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("processor")

REQUIRED_COLUMNS = ["total_bill", "tip", "sex", "smoker", "day", "time", "size"]
NUMERIC_COLUMNS = {"total_bill": float, "tip": float, "size": int}


class PipelineError(Exception):
    """Fatal error: the pipeline cannot continue."""


class CleanResult:
    """Holds valid rows and rejected rows (line number, raw row, reason)."""

    def __init__(self) -> None:
        self.valid = []      # type: List[dict]
        self.rejected = []   # type: List[Tuple[int, dict, str]]


class CSVLoader:
    """Reads a CSV file and validates its header."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> List[dict]:
        if not self.path.is_file():
            raise PipelineError("Input file not found: {}".format(self.path))
        if self.path.stat().st_size == 0:
            raise PipelineError("Input file is empty: {}".format(self.path))
        try:
            with self.path.open(newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                missing = [c for c in REQUIRED_COLUMNS
                           if c not in (reader.fieldnames or [])]
                if missing:
                    raise PipelineError("Missing required columns: {}".format(missing))
                rows = list(reader)
        except UnicodeDecodeError as exc:
            raise PipelineError("File is not valid UTF-8: {}".format(exc)) from exc
        except csv.Error as exc:
            raise PipelineError("CSV parse error: {}".format(exc)) from exc
        logger.info("Loaded %d rows from %s", len(rows), self.path)
        return rows


class DataCleaner:
    """Strips whitespace, converts types, validates values, adds tip_pct."""

    def clean(self, rows: List[dict]) -> CleanResult:
        result = CleanResult()
        for line_no, raw in enumerate(rows, start=2):  # line 1 is the header
            try:
                result.valid.append(self._clean_row(raw))
            except ValueError as exc:
                logger.warning("Row %d rejected: %s", line_no, exc)
                result.rejected.append((line_no, raw, str(exc)))
        logger.info("Cleaned: %d valid, %d rejected",
                    len(result.valid), len(result.rejected))
        return result

    @staticmethod
    def _clean_row(raw: dict) -> dict:
        if None in raw:  # more fields than the header has
            raise ValueError("too many fields")
        row = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items()}
        for col in REQUIRED_COLUMNS:
            if row.get(col) in (None, ""):
                raise ValueError("missing value in '{}'".format(col))
        for col, cast in NUMERIC_COLUMNS.items():
            try:
                row[col] = cast(row[col])
            except ValueError:
                raise ValueError("non-numeric '{}': {!r}".format(col, row[col])) from None
        if row["total_bill"] <= 0 or row["tip"] < 0 or row["size"] <= 0:
            raise ValueError("out-of-range numeric value")
        for col in ("sex", "smoker", "day", "time"):
            row[col] = row[col].title()
        row["tip_pct"] = round(row["tip"] / row["total_bill"] * 100, 2)
        return row


class Summarizer:
    """Builds the JSON summary."""

    def summarize(self, rows: List[dict], rejected_count: int, min_tip_pct: float,
                  filtered_count: int, source: str) -> dict:
        if not rows:
            raise PipelineError("No valid rows to summarise")
        by_day = defaultdict(list)  # type: Dict[str, List[float]]
        for r in rows:
            by_day[r["day"]].append(r["tip_pct"])
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source_file": source,
            "rows_valid": len(rows),
            "rows_rejected": rejected_count,
            "filter": {"min_tip_pct": min_tip_pct, "rows_kept": filtered_count},
            "total_bill": self._stats([r["total_bill"] for r in rows]),
            "tip": self._stats([r["tip"] for r in rows]),
            "tip_pct": self._stats([r["tip_pct"] for r in rows]),
            "avg_tip_pct_by_day": {d: round(statistics.mean(v), 2)
                                   for d, v in sorted(by_day.items())},
        }

    @staticmethod
    def _stats(values: List[float]) -> dict:
        return {
            "min": round(min(values), 2),
            "max": round(max(values), 2),
            "mean": round(statistics.mean(values), 2),
            "median": round(statistics.median(values), 2),
        }


class ReportWriter:
    """Writes output files."""

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def write_json(self, summary: dict, name: str = "summary.json") -> Path:
        path = self.out_dir / name
        path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return path

    def write_csv(self, rows: List[dict], name: str = "filtered.csv") -> Path:
        path = self.out_dir / name
        fields = REQUIRED_COLUMNS + ["tip_pct"]
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return path

    def write_rejects(self, rejected: List[Tuple[int, dict, str]],
                      name: str = "rejected.csv") -> Optional[Path]:
        if not rejected:
            return None
        path = self.out_dir / name
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["line", "reason", "raw_row"])
            for line, raw, reason in rejected:
                writer.writerow([line, reason, json.dumps(raw, default=str)])
        return path


class Pipeline:
    """Orchestrates load -> clean -> filter -> summarise -> write."""

    def __init__(self, input_path: Path, out_dir: Path, min_tip_pct: float) -> None:
        self.input_path = Path(input_path)
        self.loader = CSVLoader(self.input_path)
        self.cleaner = DataCleaner()
        self.summarizer = Summarizer()
        self.writer = ReportWriter(out_dir)
        self.min_tip_pct = min_tip_pct

    def run(self) -> dict:
        rows = self.loader.load()
        result = self.cleaner.clean(rows)
        filtered = [r for r in result.valid if r["tip_pct"] >= self.min_tip_pct]
        summary = self.summarizer.summarize(
            result.valid, len(result.rejected), self.min_tip_pct,
            len(filtered), self.input_path.name)
        self.writer.write_json(summary)
        self.writer.write_csv(filtered)
        self.writer.write_rejects(result.rejected)
        logger.info("Done: %d valid, %d kept by filter (tip_pct >= %s)",
                    len(result.valid), len(filtered), self.min_tip_pct)
        return summary


def setup_logging(log_file: Optional[Path]) -> None:
    fmt = "%(asctime)s [%(levelname)s] python: %(message)s"
    handlers = [logging.StreamHandler(sys.stdout)]  # type: List[logging.Handler]
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(str(log_file)))
    logging.basicConfig(level=logging.INFO, format=fmt, handlers=handlers)


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Process a tips CSV into a JSON summary and a filtered CSV.")
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--min-tip-pct", type=float, default=15.0)
    p.add_argument("--log-file", type=Path, default=None)
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    setup_logging(args.log_file)
    try:
        Pipeline(args.input, args.output_dir, args.min_tip_pct).run()
    except PipelineError as exc:
        logger.error("Pipeline failed: %s", exc)
        return 2
    except Exception:  # last-resort handler; traceback is logged
        logger.exception("Unexpected error")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
