from house_expenditures.url_index import HOUSE_GOV_BASE, find_unprocessed_quarters


def test_reports_only_quarters_without_output(tmp_path):
    (tmp_path / "2026Q2-detail.csv").write_text("x")
    scraped = {
        (2026, 2, "detail"): "/files/APR-JUN-2026-DETAIL.csv",
        (2026, 2, "summary"): "/files/APR-JUN-2026-SUMMARY.csv",
        (2026, 3, "detail"): "/files/JUL-SEP-2026-DETAIL.csv",
        (2026, 3, "summary"): "/files/JUL-SEP-2026-SUMMARY.csv",
        (2026, 4, "summary"): "/files/OCT-DEC-2026-SUMMARY.csv",
    }
    new = find_unprocessed_quarters(tmp_path, scraped)
    assert new == [
        {
            "year": 2026,
            "quarter": 3,
            "detail": HOUSE_GOV_BASE + "/files/JUL-SEP-2026-DETAIL.csv",
            "summary": HOUSE_GOV_BASE + "/files/JUL-SEP-2026-SUMMARY.csv",
        }
    ]
