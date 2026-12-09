"""Tests for single-quarter (--quarter) anomaly reporting."""

import pandas as pd
import pytest

from anomaly.config import AnomalyConfig
from anomaly.focus import finding_involves_quarter, label_covers, parse_quarter, shift_quarter
from anomaly.loader import load_data
from anomaly.report import Finding
from anomaly.triage import build_leads


def finding(quarter=None, bioguide_id="X1", vendor_name="VENDOR A", detector_id="E", **extra):
    return Finding(
        detector_id=detector_id, detector_name="test", severity="MEDIUM",
        bioguide_id=bioguide_id, member_name=bioguide_id, party="D", state="MD",
        quarter=quarter, description="test", amount=10000.0,
        vendor_name=vendor_name, extra=extra,
    )


class TestQuarterLabels:
    def test_parse_and_shift(self):
        assert parse_quarter("2026q3") == (2026, 3)
        assert shift_quarter("2026Q3", -8) == "2024Q3"
        assert shift_quarter("2026Q1", -1) == "2025Q4"
        assert shift_quarter("2025Q4", 1) == "2026Q1"

    def test_parse_rejects_bad_labels(self):
        with pytest.raises(ValueError):
            parse_quarter("2026Q5")
        with pytest.raises(ValueError):
            parse_quarter("Q3 2026")

    @pytest.mark.parametrize("label,expected", [
        ("2026Q3", True),
        ("2026Q2", False),
        ("2025Q4, 2026Q1, 2026Q3", True),
        ("2025Q3, 2026Q2", False),     # 2025Q3 is not 2026Q3
        ("2026Q2–Q3", True),           # detector N's election-window range
        ("2026Q1–Q2", False),
        ("2025Q2–Q3", False),
    ])
    def test_label_covers(self, label, expected):
        assert label_covers(label, "2026Q3") is expected


class TestFindingInvolvesQuarter:
    def test_quarter_field(self):
        assert finding_involves_quarter(finding(quarter="2026Q3"), "2026Q3")
        assert not finding_involves_quarter(finding(quarter="2026Q2"), "2026Q3")

    def test_extra_quarters_list(self):
        f = finding(quarters="2025Q4, 2026Q3")
        assert finding_involves_quarter(f, "2026Q3")
        assert not finding_involves_quarter(f, "2026Q1")

    def test_new_vendor_active_quarters(self):
        f = finding(detector_id="G", debut_year=2026, active_quarters="2026Q1, 2026Q2")
        assert finding_involves_quarter(f, "2026Q2")
        assert not finding_involves_quarter(f, "2026Q3")

    def test_wash_pair_dates(self):
        f = finding(detector_id="J", positive_date="2026-09-30", negative_date="2026-10-02")
        assert finding_involves_quarter(f, "2026Q3")
        assert finding_involves_quarter(f, "2026Q4")
        assert not finding_involves_quarter(f, "2026Q2")

    def test_no_quarter_info(self):
        assert not finding_involves_quarter(finding(), "2026Q3")


class TestFocusedLeads:
    def test_keeps_only_leads_touching_focus_quarter(self):
        findings = [
            finding(quarter="2026Q2", bioguide_id="OLD", vendor_name="V1"),
            finding(quarter="2026Q3", bioguide_id="NEW", vendor_name="V2"),
        ]
        leads = build_leads(findings, AnomalyConfig(focus_quarter="2026Q3"))
        assert [lead.bioguide_id for lead in leads] == ["NEW"]

    def test_earlier_findings_still_count_toward_score(self):
        recurring = [
            finding(quarter="2026Q1", bioguide_id="R"),
            finding(quarter="2026Q2", bioguide_id="R"),
            finding(quarter="2026Q3", bioguide_id="R"),
        ]
        one_off = [finding(quarter="2026Q3", bioguide_id="S", vendor_name="V2")]
        leads = build_leads(recurring + one_off, AnomalyConfig(focus_quarter="2026Q3"))
        assert [lead.bioguide_id for lead in leads] == ["R", "S"]
        assert len(leads[0].findings) == 3

    def test_cap_applies_after_filtering(self):
        findings = [
            finding(quarter="2026Q2", bioguide_id=f"OLD{i}", vendor_name=f"O{i}")
            for i in range(5)
        ] + [finding(quarter="2026Q3", bioguide_id="NEW", vendor_name="N")]
        leads = build_leads(findings, AnomalyConfig(focus_quarter="2026Q3", max_leads=2))
        assert [lead.bioguide_id for lead in leads] == ["NEW"]


def test_loader_ignores_quarters_after_focus(tmp_path):
    cols = {"bioguide_id": "X1", "quarter_label": None, "is_member": "true",
            "data_source": "AP", "amount": 1.0, "category": "TRAVEL",
            "transaction_date": "2026-01-01", "vendor_name": "V", "vendor_id": ""}
    for q in ["2026Q1", "2026Q2", "2026Q3", "2026Q4"]:
        pd.DataFrame([{**cols, "quarter_label": q}]).to_csv(tmp_path / f"{q}-detail.csv", index=False)
        pd.DataFrame([{"bioguide_id": "X1", "quarter_label": q, "is_member": "true",
                       "ytd_amount": 1.0, "qtd_amount": 1.0}]).to_csv(
            tmp_path / f"{q}-summary.csv", index=False)
    config = AnomalyConfig(output_dir=tmp_path, since_quarter="2026Q2", focus_quarter="2026Q3")
    detail, summary = load_data(config)
    assert sorted(detail["quarter_label"].unique()) == ["2026Q2", "2026Q3"]
    assert sorted(summary["quarter_label"].unique()) == ["2026Q2", "2026Q3"]


def test_new_vendor_ignores_vendors_present_in_first_loaded_quarter():
    from anomaly.detectors.vendor import detect_new_expensive_vendors
    from tests.anomaly_helpers import make_detail

    rows = []
    for i in range(4):
        # Paid since the first loaded quarter: debut unknown, not "new"
        rows.append(dict(bioguide_id=f"M{i}", member_name=f"M{i}", vendor_name="OLDVENDOR",
                         amount=30000.0, quarter_label="2024Q3", transaction_date="2024-08-01"))
        rows.append(dict(bioguide_id=f"M{i}", member_name=f"M{i}", vendor_name="OLDVENDOR",
                         amount=30000.0, quarter_label="2026Q3", transaction_date="2026-08-01"))
        # First seen in 2026Q2: genuinely new
        rows.append(dict(bioguide_id=f"M{i}", member_name=f"M{i}", vendor_name="NEWVENDOR",
                         amount=30000.0, quarter_label="2026Q2", transaction_date="2026-05-01"))
    findings = detect_new_expensive_vendors(make_detail(rows), AnomalyConfig())
    assert [f.vendor_name for f in findings] == ["NEWVENDOR"]
    assert findings[0].extra["active_quarters"] == "2026Q2"
