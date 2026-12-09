"""Helpers for reporting on a single quarter (``--quarter``)."""

import re
from datetime import date

QUARTER_RE = re.compile(r"^(\d{4})Q([1-4])$")
# A same-year range label such as "2026Q2–Q3" (detector N)
RANGE_RE = re.compile(r"^(\d{4})Q([1-4])[–-]Q([1-4])$")

# Quarters of history loaded before the focus quarter when --since is not given.
DEFAULT_LOOKBACK_QUARTERS = 8


def parse_quarter(label: str) -> tuple[int, int]:
    """Parse '2026Q3' into (2026, 3); raise ValueError if malformed."""
    m = QUARTER_RE.match(label.strip().upper())
    if not m:
        raise ValueError(f"Quarter must look like 2026Q3, got {label!r}")
    return int(m.group(1)), int(m.group(2))


def shift_quarter(label: str, n: int) -> str:
    """Return the quarter label n quarters after (negative: before) label."""
    year, q = parse_quarter(label)
    idx = year * 4 + (q - 1) + n
    return f"{idx // 4}Q{idx % 4 + 1}"


def _quarter_dates(label: str) -> tuple[str, str]:
    year, q = parse_quarter(label)
    start = date(year, 3 * q - 2, 1)
    end = date(year + (q == 4), 1 if q == 4 else 3 * q + 1, 1)
    return start.isoformat(), end.isoformat()


def label_covers(label: str, focus: str) -> bool:
    """True if a quarter label (single, range, or comma list) includes focus."""
    fy, fq = parse_quarter(focus)
    for part in str(label).split(","):
        part = part.strip()
        if not part:
            continue
        m = QUARTER_RE.match(part)
        if m and (int(m.group(1)), int(m.group(2))) == (fy, fq):
            return True
        m = RANGE_RE.match(part)
        if m and int(m.group(1)) == fy and int(m.group(2)) <= fq <= int(m.group(3)):
            return True
    return False


def finding_involves_quarter(finding, focus: str) -> bool:
    """True if a finding is about spending in the focus quarter.

    Checks the finding's quarter label, the comma list some detectors keep
    in ``extra["quarters"]`` / ``extra["active_quarters"]``, and any
    ``*_date`` values in ``extra`` (detector J records dates, not quarters).
    """
    if finding.quarter and label_covers(finding.quarter, focus):
        return True
    extra = finding.extra or {}
    for key in ("quarters", "active_quarters"):
        if extra.get(key) and label_covers(extra[key], focus):
            return True
    start, end = _quarter_dates(focus)
    for key, value in extra.items():
        if key.endswith("date") and isinstance(value, str) and start <= value[:10] < end:
            return True
    return False
