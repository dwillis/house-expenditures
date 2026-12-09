"""Tests for vendor canonicalization and institutional-vendor identification."""

from anomaly.vendors import (
    add_canonical_vendor,
    clean_vendor_name,
    institutional_vendors,
)
from tests.anomaly_helpers import make_detail


class TestCleanVendorName:
    def test_strips_entity_suffixes(self):
        assert clean_vendor_name("ACME CONSULTING LLC") == ("ACME CONSULTING", False)
        assert clean_vendor_name("Acme Consulting, Inc.") == ("ACME CONSULTING", False)

    def test_collapses_punctuation(self):
        assert clean_vendor_name("W.B. MASON CO INC")[0] == "W B MASON"

    def test_gateway_prefix_stripped_and_flagged(self):
        name, is_gateway = clean_vendor_name("CITIBANK -EZCATER BONCHON")
        assert is_gateway
        assert name == "EZCATER BONCHON"

    def test_bare_gateway_not_flagged(self):
        name, is_gateway = clean_vendor_name("CITIBANK")
        assert not is_gateway
        assert name == "CITIBANK"

    def test_empty_and_none(self):
        assert clean_vendor_name(None) == ("", False)
        assert clean_vendor_name("") == ("", False)


class TestCanonicalVendor:
    def test_vendor_id_merges_typo_variants(self):
        df = make_detail([
            {"bioguide_id": "A1", "member_name": "A", "vendor_name": "SHARP ELECTRONICS",
             "vendor_id": "0000009514", "amount": 100},
            {"bioguide_id": "A1", "member_name": "A", "vendor_name": "SHARP ELECTRONICS",
             "vendor_id": "9514", "amount": 100},
            {"bioguide_id": "A2", "member_name": "B", "vendor_name": "SHARP ELECTRONICS CORPORATIION",
             "vendor_id": "9514", "amount": 100},
        ])
        assert set(df["canonical_vendor"]) == {"SHARP ELECTRONICS"}

    def test_gateway_submerchants_not_merged_by_shared_id(self):
        df = make_detail([
            {"bioguide_id": "A1", "member_name": "A", "vendor_name": "CITIBANK -MAILCHIMP",
             "vendor_id": "33707", "amount": 100},
            {"bioguide_id": "A2", "member_name": "B", "vendor_name": "CITIBANK -USHR CATERING",
             "vendor_id": "33707", "amount": 100},
        ])
        assert set(df["canonical_vendor"]) == {"MAILCHIMP", "USHR CATERING"}
        assert df["is_gateway_submerchant"].all()

    def test_null_vendor_id_keeps_cleaned_name(self):
        df = make_detail([
            {"bioguide_id": "A1", "member_name": "A", "vendor_name": "SOLO VENDOR LLC",
             "vendor_id": None, "amount": 100},
        ])
        assert df["canonical_vendor"].iloc[0] == "SOLO VENDOR"


class TestInstitutionalVendors:
    def test_ubiquitous_vendor_is_institutional(self):
        rows = []
        for i in range(10):
            rows.append({"bioguide_id": f"B{i}", "member_name": f"M{i}",
                         "vendor_name": "EVERYONE USES THIS", "amount": 100})
        rows.append({"bioguide_id": "B0", "member_name": "M0",
                     "vendor_name": "NICHE VENDOR", "amount": 100})
        df = make_detail(rows)
        inst = institutional_vendors(df, office_share_threshold=0.25)
        assert "EVERYONE USES THIS" in inst
        assert "NICHE VENDOR" not in inst

    def test_seed_list_included_in_cleaned_form(self):
        df = make_detail([
            {"bioguide_id": "B0", "member_name": "M0", "vendor_name": "X", "amount": 1},
        ])
        inst = institutional_vendors(df)
        assert "AMAZON COM" in inst  # "AMAZON.COM" cleaned
        assert "W B MASON" in inst   # "W.B. MASON" cleaned


def test_missing_vendor_ids_in_string_columns_are_not_merged():
    """String-dtype columns hold pd.NA, which must not become a shared "<NA>" id."""
    import pandas as pd

    df = pd.DataFrame({
        "vendor_name": pd.array(["ACME PRINTING", "BETA MEDIA", None], dtype="string"),
        "vendor_id": pd.array([None, None, None], dtype="string"),
    })
    out = add_canonical_vendor(df)
    assert out["canonical_vendor"].tolist() == ["ACME PRINTING", "BETA MEDIA", ""]


def test_staff_reimbursements_are_not_rare_vendors():
    """A staffer reimbursed for office costs is paid in their own name, which makes
    them look like a one-office vendor. Payroll from the same office marks them as staff."""
    from anomaly.config import AnomalyConfig
    from anomaly.detectors.vendor import detect_rare_vendors

    rows = [
        # Chief of staff's salary (payroll rows carry the staffer's name)
        dict(bioguide_id="A1", member_name="Ann One", vendor_name="ROE RICHARD Q", amount=50000.0,
             category="PERSONNEL COMPENSATION", data_source="GL", quarter_label="2026Q3"),
        # ...and their travel reimbursement, with a trailing period
        dict(bioguide_id="A1", member_name="Ann One", vendor_name="ROE RICHARD Q.", amount=90000.0,
             category="TRAVEL", quarter_label="2026Q3"),
        # A real one-office vendor
        dict(bioguide_id="A1", member_name="Ann One", vendor_name="LOCAL MAILERS", amount=90000.0,
             category="PRINTING AND REPRODUCTION", quarter_label="2026Q3"),
        # Same staff name paid by a different office is not that office's staff
        dict(bioguide_id="B2", member_name="Bo Two", vendor_name="ROE RICHARD Q", amount=90000.0,
             category="OTHER SERVICES", quarter_label="2026Q3"),
    ]
    findings = detect_rare_vendors(make_detail(rows), AnomalyConfig())
    flagged = {(f.bioguide_id, f.vendor_name) for f in findings}
    assert ("A1", "LOCAL MAILERS") in flagged
    assert ("A1", "ROE RICHARD Q") not in flagged
    assert ("B2", "ROE RICHARD Q") in flagged
