"""Tests for the per-quarter "Quarter in Review" summaries."""

import json

import pandas as pd

import quarter_review
from quarter_review import build_quarter_reviews, shift_quarter

QUARTERS = [f"{y}Q{q}" for y in (2024, 2025, 2026) for q in (1, 2, 3, 4)][:11]  # 2024Q1..2026Q3


def row(quarter, amount, category="OTHER SERVICES", description="CONSULTING", vendor="OLD VENDOR",
        vendor_id=None, office="A1", name="Ann One", channel=None, budget_year=None):
    return {
        "organization": f"{budget_year or quarter[:4]} HON. {name.upper()}",
        "quarter_label": quarter, "amount": amount, "category": category,
        "description_clean": description, "vendor_name": vendor, "vendor_id": vendor_id,
        "bioguide_id": office, "member_name": name, "party": "D", "state": "MD", "channel": channel,
    }


def frame(rows):
    df = pd.DataFrame(rows)
    for col in ("vendor_name", "vendor_id", "member_name", "bioguide_id"):
        df[col] = df[col].astype("string")
    return df


def build(tmp_path, rows, leads=None):
    leads_dir = tmp_path / "repo"
    leads_dir.mkdir()
    if leads is not None:
        leads.to_csv(leads_dir / "anomaly_2026Q3_leads.csv", index=False)
    dest = tmp_path / "quarters"
    build_quarter_reviews(frame(rows), QUARTERS, dest, leads_dir)
    return dest


def test_shift_quarter():
    assert shift_quarter("2026Q3", -8) == "2024Q3"
    assert shift_quarter("2026Q1", -1) == "2025Q4"


def test_compares_with_same_quarter_two_years_earlier(tmp_path):
    rows = [row(q, 100.0) for q in QUARTERS]
    rows += [row("2026Q3", 50.0, category="TRAVEL", description="AIRFARE")]
    dest = build(tmp_path, rows)
    review = json.loads((dest / "2026Q3.json").read_text())
    assert review["compare_quarter"] == "2024Q3"
    assert review["previous_quarter"] == "2026Q2"
    assert review["totals"] == {"amount": 150.0, "offices": 1, "per_office": 150.0}
    assert review["compare_totals"]["amount"] == 100.0
    travel = next(c for c in review["categories"] if c["category"] == "TRAVEL")
    assert travel == {"category": "TRAVEL", "amount": 50.0, "compare_amount": 0.0}

    # The first quarters have nothing two years back and too little history for "new" lists
    first = json.loads((dest / "2024Q1.json").read_text())
    assert first["compare_quarter"] is None and first["compare_totals"] is None
    assert first["new_vendors"] is None and first["new_line_items"] is None


def test_late_bills_from_earlier_years_count_in_total_but_not_offices(tmp_path):
    rows = [row(q, 100.0) for q in QUARTERS]
    # A former member's late bill against the 2025 budget, paid in 2026Q3
    rows += [row("2026Q3", 40.0, office="Z9", name="Zed Former", budget_year=2025)]
    dest = build(tmp_path, rows)
    totals = json.loads((dest / "2026Q3.json").read_text())["totals"]
    assert totals == {"amount": 140.0, "offices": 1, "per_office": 100.0}


def test_new_vendors(tmp_path, monkeypatch):
    monkeypatch.setattr(quarter_review, "NEW_VENDOR_MIN_AMOUNT", 1)
    rows = [row(q, 100.0) for q in QUARTERS]
    rows += [
        # Same vendor, punctuation variant, no vendor id: not new
        row("2026Q3", 100.0, vendor="OLD VENDOR, LLC"),
        # Genuinely new, paid by two offices, no vendor id (as in pre-2023 data)
        row("2026Q3", 700.0, vendor="NEW MAILER"),
        row("2026Q3", 300.0, vendor="NEW MAILER", office="B2", name="Bo Two"),
        # Staff pay rows name people, not vendors
        row("2026Q3", 5000.0, category="PERSONNEL COMPENSATION", description="STAFF", vendor="DOE JANE"),
        # Member expense reimbursements are routine
        row("2026Q3", 900.0, vendor="HON ANN ONE"),
    ]
    dest = build(tmp_path, rows)
    review = json.loads((dest / "2026Q3.json").read_text())
    assert review["new_vendors"] == [{
        "vendor": "NEW MAILER", "category": "OTHER SERVICES", "amount": 1000.0,
        "offices": 2, "sample_offices": ["Ann One", "Bo Two"],
    }]


def test_new_line_items_and_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(quarter_review, "LINE_ITEM_CHANGE_MIN", 1)
    rows = [row(q, 100.0) for q in QUARTERS]
    rows += [row("2026Q3", 2000.0, description="SOFTWARE LESS THAN $1000")]
    dest = build(tmp_path, rows)
    review = json.loads((dest / "2026Q3.json").read_text())
    assert review["new_line_items"][0]["description"] == "SOFTWARE LESS THAN $1000"
    assert review["line_item_changes"]["up"][0] == {
        "description": "SOFTWARE LESS THAN $1000", "category": "OTHER SERVICES",
        "amount": 2000.0, "compare_amount": 0.0, "status": "new",
    }


def test_top_outreach_offices_and_leads(tmp_path):
    rows = [row(q, 100.0) for q in QUARTERS]
    rows += [
        row("2026Q3", 500.0, category="FRANKED MAIL", channel="Franked mail"),
        row("2026Q3", 200.0, description="ADVERTISEMENTS", channel="Advertising"),
        row("2026Q3", 300.0, office="B2", name="Bo Two", channel="Advertising"),
    ]
    leads = pd.DataFrame([{
        "rank": 1, "score": 9.0, "bioguide_id": "A1", "member_name": "Ann One", "party": "D",
        "state": "MD", "vendor_name": None, "amount": 700.0, "quarters": "2026Q3",
        "detectors": "D, N", "n_findings": 2, "hook": "Ann One: $700",
    }])
    dest = build(tmp_path, rows, leads=leads)
    review = json.loads((dest / "2026Q3.json").read_text())
    top = review["top_outreach_offices"]
    assert [o["member_name"] for o in top] == ["Ann One", "Bo Two"]
    assert top[0]["by_channel"] == {"Advertising": 200.0, "Franked mail": 500.0}
    assert review["leads_csv"] == "anomaly_2026Q3_leads.csv"
    assert review["leads"][0]["signals"] == ["Rare category dominates", "Pre-election outreach surge"]
    assert review["leads"][0]["vendor_name"] is None

    index = json.loads((dest / "index.json").read_text())
    assert index[0] == {"quarter": "2026Q3", "amount": 1100.0, "has_leads": True}
    assert [r["quarter"] for r in index] == sorted(QUARTERS, reverse=True)


def test_vendor_id_takes_its_most_used_spelling():
    """Pairs are deduplicated for speed, but the name for an id is still chosen by row count."""
    rows = [row("2026Q3", 10.0, vendor="FIRESIDE 21 LLC", vendor_id="35378") for _ in range(5)]
    rows += [row("2026Q3", 10.0, vendor="FISCALNOTE INC", vendor_id="35378")]
    canon = quarter_review.add_vendors(frame(rows))["canonical_vendor"]
    assert set(canon) == {"FIRESIDE 21"}
