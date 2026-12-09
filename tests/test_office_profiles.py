"""Tests for the per-office fingerprint profiles."""

import json

import pandas as pd

from office_profiles import build_office_profiles, full_year_offices

QUARTERS = ["2025Q1", "2025Q2", "2025Q3", "2025Q4", "2026Q1"]


def row(quarter, office, amount, category="TRAVEL", vendor="ACME", channel=None, budget_year=None,
        name=None):
    name = name or f"Member {office}"
    return {
        "quarter_label": quarter, "bioguide_id": office, "amount": amount, "category": category,
        "canonical_vendor": vendor, "channel": channel, "member_name": name, "party": "D",
        "state": "MD", "district": "5", "organization": f"{budget_year or quarter[:4]} HON. {name.upper()}",
    }


def frame(rows):
    df = pd.DataFrame(rows)
    for col in ("bioguide_id", "canonical_vendor", "member_name", "organization", "district"):
        df[col] = df[col].astype("string")
    return df


def build(tmp_path, rows, leads=None):
    leads_dir = tmp_path / "repo"
    leads_dir.mkdir()
    if leads is not None:
        leads.to_csv(leads_dir / "anomaly_2026Q1_leads.csv", index=False)
    dest = tmp_path / "offices"
    build_office_profiles(frame(rows), QUARTERS, dest, leads_dir)
    load = lambda name: json.loads((dest / name).read_text())  # noqa: E731
    return load


def full_year(office, amount_per_quarter, **kw):
    return [row(q, office, amount_per_quarter, **kw) for q in QUARTERS]


def test_full_year_offices_need_every_quarter_of_this_years_budget():
    rows = full_year("A1", 100.0)
    rows += [row(q, "B2", 100.0) for q in QUARTERS[:3]]          # left mid-2025
    rows += [row("2026Q1", "C3", 50.0, budget_year=2025)]       # only a late bill in 2026
    full = full_year_offices(frame(rows), QUARTERS)
    assert full == {"2025": {"A1"}, "2026": {"A1"}}


def test_profile_totals_ranks_and_medians(tmp_path):
    rows = full_year("A1", 100.0) + full_year("B2", 300.0) + full_year("C3", 200.0)
    rows += [row("2025Q2", "A1", 50.0, category="PRINTING AND REPRODUCTION", vendor="MAILER",
                 channel="Printing and mailers")]
    load = build(tmp_path, rows)
    a1 = load("A1.json")
    y = a1["years"]["2025"]
    assert y["total"] == 450
    assert (y["rank"], y["ranked"]) == (3, 3)
    assert y["categories"] == {"TRAVEL": 400, "PRINTING AND REPRODUCTION": 50}
    assert y["outreach"] == {"Printing and mailers": 50}
    assert a1["quarters"]["2025Q2"] == 150
    assert a1["current"] is True

    bench = load("benchmarks.json")
    assert bench["by_year"]["2025"]["total"]["median"] == 800  # C3: 4 x 200
    assert bench["by_year"]["2025"]["categories"]["TRAVEL"]["median"] == 800
    assert bench["by_quarter"]["2025Q2"]["median"] == 200
    assert bench["by_year"]["2025"]["outreach"]["median"] == 0
    assert bench["by_year"]["2025"]["staff_share"]["median"] == 0


def test_top_payees_exclude_staff_pay(tmp_path):
    rows = full_year("A1", 100.0)
    rows += [row("2025Q1", "A1", 5000.0, category="PERSONNEL COMPENSATION", vendor="STAFFER")]
    load = build(tmp_path, rows)
    vendors = load("A1.json")["years"]["2025"]["vendors"]
    assert [v["vendor"] for v in vendors] == ["ACME"]
    assert vendors[0] == {"vendor": "ACME", "amount": 400, "category": "TRAVEL"}


def test_index_and_leads(tmp_path):
    rows = full_year("A1", 100.0) + [row("2025Q1", "Z9", 10.0, name="Zed Former")]
    leads = pd.DataFrame([{
        "rank": 4, "score": 1.0, "bioguide_id": "A1", "member_name": "Member A1", "party": "D",
        "state": "MD", "vendor_name": "ACME", "amount": 1234.5, "quarters": "2026Q1",
        "detectors": "E,F", "n_findings": 2, "hook": "Member A1: $1,235 to ACME",
    }])
    load = build(tmp_path, rows, leads)
    index = load("index.json")
    assert index["last_quarter"] == "2026Q1"
    assert [(o["id"], o["current"], o["leads"]) for o in index["offices"]] == [("A1", True, 1), ("Z9", False, 0)]

    lead = load("A1.json")["leads"][0]
    assert lead["report"] == "2026Q1" and lead["rank"] == 4
    assert lead["signals"] == ["Rare vendor", "Vendor concentration"]

def test_service_range_ignores_late_bills(tmp_path):
    rows = [row(q, "Z9", 100.0) for q in QUARTERS[:2]]
    rows += [row("2026Q1", "Z9", 5.0, budget_year=2025)]   # late bill after leaving
    load = build(tmp_path, rows)
    z9 = load("Z9.json")
    assert (z9["served_first"], z9["served_last"], z9["last_quarter"]) == ("2025Q1", "2025Q2", "2026Q1")
    assert (load("index.json")["offices"][0]["first"], load("index.json")["offices"][0]["last"]) == ("2025Q1", "2025Q2")
