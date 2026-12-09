"""Per-quarter "Quarter in Review" summaries for quarter.html.

build_site.build_aggregates() calls build_quarter_reviews() with the member-office
detail rows it has already loaded. For each quarter it writes
output/aggregates/quarters/<YYYYQn>.json, plus index.json listing all quarters.

Each quarter is compared with the same quarter two years earlier: the same
point in the previous election cycle, so election-year swings in mail and
advertising don't read as changes.
"""

import json
from pathlib import Path

import pandas as pd

from anomaly.config import PERSONNEL_CATEGORIES
from anomaly.vendors import add_canonical_vendor, is_member_reimbursement

# Quarters of earlier data a vendor or line item must be absent from to count as
# new; the first quarters of the data have no history, so they get no "new" lists.
MIN_HISTORY_QUARTERS = 4
NEW_VENDOR_MIN_AMOUNT = 5_000
NEW_LINE_ITEM_MIN_AMOUNT = 1_000
LINE_ITEM_CHANGE_MIN = 50_000
LIST_LENGTH = 10
LEADS_IN_REVIEW = 10

DETECTOR_LABELS = {
    "A": "Refund/reversal rate",
    "B": "Recurring negative payments",
    "C": "Category spending outlier",
    "D": "Rare category dominates",
    "E": "Rare vendor",
    "F": "Vendor concentration",
    "G": "New expensive vendor",
    "H": "Large single payment",
    "I": "Round-number payments",
    "J": "Offsetting payment pair",
    "K": "Unusual payment volume",
    "L": "Vendor shares member's name",
    "M": "Payee looks like a person",
    "N": "Pre-election outreach surge",
    "O": "Departing-member spending",
    "P": "Year-end spending spree",
}


def shift_quarter(label: str, n: int) -> str:
    idx = int(label[:4]) * 4 + int(label[-1]) - 1 + n
    return f"{idx // 4}Q{idx % 4 + 1}"


def _money(v) -> float:
    return round(float(v), 2)


def _text(v) -> str | None:
    """A JSON-safe string: missing values (None, NaN, pd.NA) and "" become None."""
    return None if v is None or pd.isna(v) or v == "" else str(v)


def add_vendors(df: pd.DataFrame) -> pd.DataFrame:
    """Add canonical_vendor, computed once per distinct (name, id) pair.

    Blank names and ids are joined on "" because missing values don't match
    each other in a merge (vendor_id is blank on most pre-2023 rows).
    """
    keys = df[["vendor_name", "vendor_id"]].astype("string").fillna("")
    # Keep each pair's row count so an id takes its most-used spelling
    pairs = keys.value_counts(dropna=False).rename("rows").reset_index()
    pairs = add_canonical_vendor(pairs.replace("", pd.NA), weight="rows")
    pairs[["vendor_name", "vendor_id"]] = pairs[["vendor_name", "vendor_id"]].astype("string").fillna("")
    canon = keys.merge(pairs, on=["vendor_name", "vendor_id"], how="left")["canonical_vendor"]
    df = df.copy()
    df["canonical_vendor"] = canon.to_numpy()
    return df


def _totals(q: pd.DataFrame, quarter: str) -> dict | None:
    """Total spending, plus office count and average from this year's budget lines.

    Statements also carry late bills against earlier years' budgets (organization
    "2015 HON. ..."), including for members who have left, so counting every
    bioguide_id would overstate the number of offices.
    """
    if q.empty:
        return None
    this_year = q[q["organization"].astype("string").str.startswith(quarter[:4]).fillna(False)]
    offices = int(this_year["bioguide_id"].nunique())
    return {
        "amount": _money(q["amount"].sum()),
        "offices": offices,
        "per_office": _money(this_year["amount"].sum() / offices) if offices else 0.0,
    }


def _categories(cur: pd.DataFrame, cmp: pd.DataFrame) -> list[dict]:
    a = cur.groupby("category")["amount"].sum()
    b = cmp.groupby("category")["amount"].sum() if not cmp.empty else pd.Series(dtype=float)
    out = []
    for cat in sorted(set(a.index) | set(b.index), key=lambda c: -abs(a.get(c, 0.0))):
        out.append({
            "category": cat,
            "amount": _money(a.get(cat, 0.0)),
            "compare_amount": _money(b.get(cat, 0.0)) if not cmp.empty else None,
        })
    return out


def _line_item_changes(cur: pd.DataFrame, cmp: pd.DataFrame) -> dict:
    """Non-staff line items with the biggest dollar changes from the comparison quarter."""
    if cmp.empty:
        return {"up": [], "down": []}
    a = cur.groupby(["description_clean", "category"])["amount"].sum()
    b = cmp.groupby(["description_clean", "category"])["amount"].sum()
    both = pd.DataFrame({"amount": a, "compare_amount": b}).fillna(0.0)
    both["change"] = both["amount"] - both["compare_amount"]
    both = both[both["change"].abs() >= LINE_ITEM_CHANGE_MIN].reset_index()

    def rows(frame):
        return [{
            "description": r.description_clean,
            "category": r.category,
            "amount": _money(r.amount),
            "compare_amount": _money(r.compare_amount),
            "status": "new" if r.compare_amount == 0 else ("ended" if r.amount == 0 else None),
        } for r in frame.itertuples()]

    return {
        "up": rows(both[both["change"] > 0].nlargest(LIST_LENGTH, "change")),
        "down": rows(both[both["change"] < 0].nsmallest(LIST_LENGTH, "change")),
    }


def _new_line_items(cur: pd.DataFrame, earlier_codes: set[str]) -> list[dict]:
    new = cur[~cur["description_clean"].isin(earlier_codes)]
    g = new.groupby(["description_clean", "category"]).agg(
        amount=("amount", "sum"), rows=("amount", "size"), offices=("bioguide_id", "nunique"),
    ).reset_index()
    g = g[g["amount"] >= NEW_LINE_ITEM_MIN_AMOUNT].nlargest(LIST_LENGTH, "amount")
    return [{
        "description": r.description_clean, "category": r.category, "amount": _money(r.amount),
        "rows": int(r.rows), "offices": int(r.offices),
    } for r in g.itertuples()]


def _new_vendors(cur: pd.DataFrame, earlier_vendors: set[str]) -> list[dict]:
    rows = cur[
        cur["canonical_vendor"].notna()
        & (cur["canonical_vendor"] != "")
        & ~cur["canonical_vendor"].isin(earlier_vendors)
        & ~cur["canonical_vendor"].map(is_member_reimbursement)
        & (cur["amount"] > 0)
    ]
    if rows.empty:
        return []
    g = rows.groupby("canonical_vendor").agg(
        amount=("amount", "sum"),
        offices=("bioguide_id", "nunique"),
        category=("category", lambda c: c.mode().iat[0]),
        names=("member_name", lambda s: sorted(set(s.dropna()))[:3]),
    ).reset_index()
    g = g[g["amount"] >= NEW_VENDOR_MIN_AMOUNT].nlargest(LIST_LENGTH, "amount")
    return [{
        "vendor": r.canonical_vendor, "category": r.category, "amount": _money(r.amount),
        "offices": int(r.offices), "sample_offices": list(r.names),
    } for r in g.itertuples()]


def _top_outreach_offices(cur: pd.DataFrame) -> list[dict]:
    ch = cur[cur["channel"].notna()]
    if ch.empty:
        return []
    by_office = ch.groupby("bioguide_id").agg(
        amount=("amount", "sum"),
        member_name=("member_name", "first"),
        party=("party", "first"),
        state=("state", "first"),
    ).nlargest(LIST_LENGTH, "amount")
    split = ch[ch["bioguide_id"].isin(by_office.index)].groupby(["bioguide_id", "channel"])["amount"].sum()
    return [{
        "bioguide_id": _text(bid),
        "member_name": _text(r.member_name),
        "party": _text(r.party),
        "state": _text(r.state),
        "amount": _money(r.amount),
        "by_channel": {ch_name: _money(v) for ch_name, v in split.loc[bid].items()},
    } for bid, r in by_office.iterrows()]


def _leads(quarter: str, leads_dir: Path) -> tuple[list[dict] | None, str | None]:
    path = leads_dir / f"anomaly_{quarter}_leads.csv"
    if not path.exists():
        return None, None
    leads = pd.read_csv(path).head(LEADS_IN_REVIEW)
    out = []
    for r in leads.itertuples():
        detectors = [d.strip() for d in str(r.detectors).split(",") if d.strip()]
        out.append({
            "rank": int(r.rank),
            "member_name": _text(r.member_name),
            "party": _text(r.party),
            "state": _text(r.state),
            "vendor_name": _text(r.vendor_name),
            "amount": _money(r.amount),
            "signals": [DETECTOR_LABELS.get(d, d) for d in detectors],
            "hook": r.hook,
        })
    return out, path.name


def build_quarter_reviews(df: pd.DataFrame, quarters: list[str], dest: Path, leads_dir: Path) -> None:
    """Write one review JSON per quarter, plus index.json.

    df: member-office detail rows with description_clean and channel columns.
    """
    dest.mkdir(parents=True, exist_ok=True)
    if "canonical_vendor" not in df.columns:
        df = add_vendors(df)
    staff_free = df[~df["category"].isin(PERSONNEL_CATEGORIES)]
    by_q = {q: g for q, g in df.groupby("quarter_label")}
    by_q_nonstaff = {q: g for q, g in staff_free.groupby("quarter_label")}
    empty = df.iloc[0:0]

    # Codes and vendors seen in each quarter, for "new" checks
    codes_by_q = {q: set(g["description_clean"]) for q, g in by_q_nonstaff.items()}
    vendors_by_q = {q: set(g["canonical_vendor"].dropna()) for q, g in by_q_nonstaff.items()}

    index = []
    seen_codes: set[str] = set()
    seen_vendors: set[str] = set()
    for i, q in enumerate(quarters):
        cur = by_q.get(q, empty)
        cur_ns = by_q_nonstaff.get(q, empty)
        compare_q = shift_quarter(q, -8)
        previous_q = shift_quarter(q, -1)
        cmp = by_q.get(compare_q, empty)
        cmp_ns = by_q_nonstaff.get(compare_q, empty)
        has_history = i >= MIN_HISTORY_QUARTERS
        leads, leads_csv = _leads(q, leads_dir)

        review = {
            "quarter": q,
            "compare_quarter": compare_q if not cmp.empty else None,
            "previous_quarter": previous_q if previous_q in by_q else None,
            "totals": _totals(cur, q),
            "compare_totals": _totals(cmp, compare_q),
            "previous_totals": _totals(by_q.get(previous_q, empty), previous_q),
            "categories": _categories(cur, cmp),
            "line_item_changes": _line_item_changes(cur_ns, cmp_ns),
            "new_line_items": _new_line_items(cur_ns, seen_codes) if has_history else None,
            "new_vendors": _new_vendors(cur_ns, seen_vendors) if has_history else None,
            "top_outreach_offices": _top_outreach_offices(cur),
            "leads": leads,
            "leads_csv": leads_csv,
        }
        (dest / f"{q}.json").write_text(json.dumps(review, separators=(",", ":")) + "\n")
        index.append({"quarter": q, "amount": review["totals"]["amount"], "has_leads": leads is not None})

        seen_codes |= codes_by_q.get(q, set())
        seen_vendors |= vendors_by_q.get(q, set())

    index.sort(key=lambda r: r["quarter"], reverse=True)
    (dest / "index.json").write_text(json.dumps(index, separators=(",", ":")) + "\n")
    print(f"Wrote {len(quarters)} quarter reviews to {dest}")
