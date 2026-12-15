import json
from pathlib import Path

import pytest

from src.processor import CSVLoader, DataCleaner, PipelineError, Pipeline, main

HEADER = "total_bill,tip,sex,smoker,day,time,size\n"


def write(tmp_path: Path, body: str, header: str = HEADER) -> Path:
    p = tmp_path / "in.csv"
    p.write_text(header + body)
    return p


def test_cleaner_adds_tip_pct_and_normalises():
    rows = [dict(total_bill=" 10.0", tip="2", sex="female", smoker="no",
                 day="sun", time="dinner", size="2")]
    out = DataCleaner().clean(rows)
    assert out.valid[0]["tip_pct"] == 20.0
    assert out.valid[0]["sex"] == "Female"


def test_cleaner_rejects_bad_rows():
    rows = [
        dict(total_bill="abc", tip="2", sex="m", smoker="no", day="sun", time="d", size="2"),
        dict(total_bill="10", tip="", sex="m", smoker="no", day="sun", time="d", size="2"),
        dict(total_bill="-5", tip="1", sex="m", smoker="no", day="sun", time="d", size="2"),
    ]
    out = DataCleaner().clean(rows)
    assert not out.valid and len(out.rejected) == 3


def test_missing_file(tmp_path):
    with pytest.raises(PipelineError):
        CSVLoader(tmp_path / "nope.csv").load()


def test_missing_columns(tmp_path):
    p = write(tmp_path, "1,2\n", header="a,b\n")
    with pytest.raises(PipelineError):
        CSVLoader(p).load()


def test_full_pipeline(tmp_path):
    p = write(tmp_path, "10,3,Male,No,Sun,Dinner,2\n"
                        "20,1,Female,No,Sat,Dinner,2\n"
                        "bad,1,Male,No,Sun,Dinner,2\n")
    summary = Pipeline(p, tmp_path / "out", 15).run()
    assert summary["rows_valid"] == 2 and summary["rows_rejected"] == 1
    assert summary["filter"]["rows_kept"] == 1
    saved = json.loads((tmp_path / "out" / "summary.json").read_text())
    assert saved["rows_valid"] == 2
    assert (tmp_path / "out" / "rejected.csv").exists()


def test_main_returns_nonzero_on_empty(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("")
    assert main(["--input", str(p), "--output-dir", str(tmp_path / "o")]) == 2
