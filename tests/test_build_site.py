import json
import re
from pathlib import Path

import build_site

REPO_DIR = Path(__file__).parent.parent
OUTPUT_DIR = REPO_DIR / "output"
QUARTER_RE = re.compile(r"^(\d{4})Q(\d)-(detail|summary)\.csv$")


def _quarters_on_disk(output_dir: Path) -> set[tuple[int, int]]:
    quarters = set()
    for path in output_dir.glob("*.csv"):
        match = QUARTER_RE.match(path.name)
        if match:
            quarters.add((int(match.group(1)), int(match.group(2))))
    return quarters


def test_manifest_includes_all_quarters_on_disk():
    """CSVs added to output/ must appear in files.json or the site won't list them.

    Guards against adding a quarter's CSVs without rerunning build_site.py.
    """
    manifest = json.loads((OUTPUT_DIR / "files.json").read_text())
    in_manifest = {(q["year"], q["quarter"]) for q in manifest}
    missing = _quarters_on_disk(OUTPUT_DIR) - in_manifest
    assert not missing, (
        f"output/ contains CSVs missing from files.json (rerun build_site.py): {sorted(missing)}"
    )


def test_build_manifest_generates_newest_first(tmp_path, monkeypatch):
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "2026Q1-detail.csv").write_text("x")
    (out_dir / "2026Q1-summary.csv").write_text("x")
    (out_dir / "2026Q2-detail.csv").write_text("x")
    (out_dir / "2026Q2-summary.csv").write_text("x")
    manifest_path = out_dir / "files.json"
    monkeypatch.setattr(build_site, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(build_site, "MANIFEST_PATH", manifest_path)

    build_site.build_manifest()

    manifest = json.loads(manifest_path.read_text())
    assert [(q["year"], q["quarter"]) for q in manifest] == [(2026, 2), (2026, 1)]
    newest = manifest[0]
    assert newest["congress"] == 119
    assert newest["detail"]["filename"] == "2026Q2-detail.csv"
    assert newest["summary"]["filename"] == "2026Q2-summary.csv"

DETAIL_HEADER = [
    "bioguide_id", "quarter_label", "transaction_date", "category", "description",
    "amount", "is_member", "party", "data_source",
]


def _write_detail(path: Path, rows: list[dict]) -> None:
    import pandas as pd

    pd.DataFrame(rows, columns=DETAIL_HEADER).to_csv(path, index=False)


def _row(quarter, category, description, amount, date="", member="true", party="D", source="AP"):
    return {
        "bioguide_id": "X1", "quarter_label": quarter, "transaction_date": date,
        "category": category, "description": description, "amount": amount,
        "is_member": member, "party": party, "data_source": source,
    }


def test_build_aggregates(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    old_code = [_row("2021Q3", "TRAVEL", "TAXI/PARKING/TOLLS", 5000, "2021-08-01") for _ in range(60)]
    new_code = [_row("2021Q4", "TRAVEL", "PARKING", 5000, "2021-11-01") for _ in range(60)]
    _write_detail(out / "2021Q3-detail.csv", old_code + [
        _row("2021Q3", "PRINTING AND REPRODUCTION", "ADVERTISEMENTS", 1000, "2021-07-15"),
        _row("2021Q3", "PRINTING AND REPRODUCTION", "PRINTING & REPRODUCTION", 300, "2021-07-20"),
        _row("2021Q3", "RENT COMMUNICATION UTILITIES", "TELECOMSRV/EQ/TOLL CHARGE QTY - 4", 70, "2021-09-01"),
        _row("2021Q3", "FRANKED MAIL", "POSTAGE", 50, "", source="GL"),  # no date: not monthly
        _row("2021Q3", "TRAVEL", "AIRFARE", 9999, member="false"),         # committee: excluded
    ])
    # A staff title that debuts is a job title, not a spending line
    new_title = [_row("2021Q4", "PERSONNEL COMPENSATION", "NEW JOB TITLE", 10000) for _ in range(60)]
    _write_detail(out / "2021Q4-detail.csv", new_code + new_title + [
        _row("2021Q4", "RENT COMMUNICATION UTILITIES", "FRANKABLE TELECOM/TELETOWNHALL", 200, "2021-12-01"),
    ])

    build_site.build_aggregates(output_dir=out)
    agg = out / "aggregates"

    channels = {(r["quarter"], r["channel"]): r["amount"]
                for r in json.loads((agg / "outreach_channels.json").read_text())}
    assert channels[("2021Q3", "Advertising")] == 1000
    assert channels[("2021Q3", "Printing and mailers")] == 300   # ads not double-counted
    assert channels[("2021Q3", "Telephone town halls")] == 70    # old code, QTY suffix stripped
    assert channels[("2021Q3", "Franked mail")] == 50
    assert channels[("2021Q4", "Telephone town halls")] == 200
    assert channels[("2021Q4", "Advertising")] == 0              # every quarter x channel present

    monthly = {(r["month"], r["channel"]): r["amount"]
               for r in json.loads((agg / "monthly_outreach.json").read_text())}
    assert monthly[("2021-07", "Advertising")] == 1000
    assert not any(ch == "Franked mail" for _, ch in monthly)    # GL row had no date

    by_cat = json.loads((agg / "by_quarter_category.json").read_text())
    travel_q3 = sum(r["amount"] for r in by_cat if r["quarter"] == "2021Q3" and r["category"] == "TRAVEL")
    assert travel_q3 == 300000                                    # committee row excluded

    items = json.loads((agg / "line_items.json").read_text())
    assert (items["first_quarter"], items["last_quarter"]) == ("2021Q3", "2021Q4")
    by_code = {c["description"]: c for c in items["codes"]}
    assert by_code["TAXI/PARKING/TOLLS"]["last_quarter"] == "2021Q3"
    assert by_code["PARKING"]["first_quarter"] == "2021Q4"
    assert "NEW JOB TITLE" not in by_code


def test_annotations_reference_known_line_items():
    """Every code named in annotations.json should exist in line_items.json."""
    annotations = json.loads((REPO_DIR / "annotations.json").read_text())
    items = json.loads((OUTPUT_DIR / "aggregates" / "line_items.json").read_text())
    known = {c["description"] for c in items["codes"]}
    named = {code for group in annotations["line_item_groups"] for code in group["codes"]}
    assert named <= known, sorted(named - known)
