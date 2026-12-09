"""Tests for the vendor market share aggregate."""

import pandas as pd

from vendor_market import build_vendor_markets, display_name

QUARTERS = ["2025Q1", "2025Q2", "2026Q1"]


def row(quarter, vendor, amount, office="A1", channel="Advertising", description="ADVERTISEMENTS",
        source="AP"):
    return {
        "quarter_label": quarter, "canonical_vendor": vendor, "amount": amount, "bioguide_id": office,
        "channel": channel, "description_clean": description, "data_source": source,
    }


def markets(rows):
    df = pd.DataFrame(rows)
    df["canonical_vendor"] = df["canonical_vendor"].astype("string")
    out = build_vendor_markets(df, QUARTERS)
    return out, {m["id"]: m for m in out["markets"]}


def test_ranks_offices_and_totals_by_year():
    out, m = markets([
        row("2025Q1", "AMPLIFY", 300.0, office="A1"),
        row("2025Q2", "AMPLIFY", 200.0, office="B2"),
        row("2025Q1", "THE AEJ GROUP", 400.0),
        row("2026Q1", "THE AEJ GROUP", 100.0),
    ])
    assert out["quarters_per_year"] == {"2025": 2, "2026": 1}
    outreach = m["outreach"]
    assert outreach["totals"] == {"2025": 900.0, "2026": 100.0}
    amplify = next(v for v in outreach["vendors"] if v["vendor"] == "AMPLIFY")
    assert amplify["years"]["2025"] == {"amount": 500.0, "offices": 2, "rank": 1}
    assert "2026" not in amplify["years"]
    assert [v["name"] for v in outreach["vendors"]] == ["Amplify", "The AEJ Group"]


def test_leaves_out_carriers_postage_reimbursements_and_staff_pay():
    _, m = markets([
        row("2025Q1", "UNITED STATES POSTAL SERVICE", 900.0, channel="Franked mail"),
        row("2025Q1", "VERIZON WIRELESS", 900.0, channel="Telephone town halls"),
        row("2025Q1", "HON ANN ONE", 900.0),
        row("2025Q1", "PAYROLL", 900.0, source="GL"),
        row("2025Q1", "MAIL MATTERS", 50.0, channel="Franked mail"),
    ])
    assert [v["vendor"] for v in m["outreach"]["vendors"]] == ["MAIL MATTERS"]


def test_merges_aliases_and_separates_markets():
    _, m = markets([
        row("2025Q1", "FIRESIDE 21", 100.0, channel=None, description="TECHNOLOGY SERVICE CONTRACTS"),
        row("2026Q1", "FIRESIDE21", 50.0, channel=None, description="WEB DEV HST EMAIL & RLTD SERV"),
        row("2025Q1", "AMPLIFY", 10.0),
    ])
    tech = m["technology"]["vendors"]
    assert [(v["name"], v["total"]) for v in tech] == [("Fireside21", 150.0)]
    assert [v["vendor"] for v in m["outreach"]["vendors"]] == ["AMPLIFY"]


def test_display_name():
    assert display_name("CAPITOL FRANKING GROUP") == "Capitol Franking Group"
    assert display_name("THE PIVOT GROUP") == "The Pivot Group"
    assert display_name("ICONSTITUENT") == "iConstituent"
