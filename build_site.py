#!/usr/bin/env python3
"""Generate the GitHub Pages site data: the file manifest and trend aggregates.

- output/files.json: one entry per quarter, for the downloads table.
- output/aggregates/*.json: small precomputed summaries for trends.html.
- output/aggregates/quarters/*.json: one "Quarter in Review" per quarter, for quarter.html.
"""

import json
import re
from pathlib import Path

import pandas as pd

from quarter_review import add_vendors, build_quarter_reviews
from office_profiles import build_office_profiles
from vendor_market import build_vendor_markets

OUTPUT_DIR = Path("output")
MANIFEST_PATH = OUTPUT_DIR / "files.json"
AGGREGATES_DIR = OUTPUT_DIR / "aggregates"

# Outreach channels for trends.html, checked in order: a row takes the first
# channel it matches. Matching is on member-office rows only.
#   "description": exact description code (after stripping " QTY - n")
#   "description_prefix": description code starts with any of these
#   "category": spending category
OUTREACH_CHANNELS: list[tuple[str, dict]] = [
    ("Advertising", {"description": "ADVERTISEMENTS"}),
    # Town halls got their own code in 2021Q4. Before that they were inside a
    # combined phone code of about the same size, so both count here
    # (trends.html footnotes that the older figures include other phone charges).
    ("Telephone town halls", {"description_prefix": (
        "FRANKABLE TELECOM/TELETOWNHALL", "TELECOMSRV/EQ/TOLL CHARGE",
    )}),
    ("Franked mail", {"category": "FRANKED MAIL"}),
    ("Printing and mailers", {"category": "PRINTING AND REPRODUCTION"}),
]

# line_items.json keeps description codes that start or stop during the data,
# with at least this many rows and this much spending. Staff pay codes are job
# titles, not spending lines, so they are left out unless they match
# LINE_ITEM_STAFF_CODES (e.g. the paid intern program).
LINE_ITEM_MIN_ROWS = 50
LINE_ITEM_MIN_TOTAL = 200_000
LINE_ITEM_STAFF_CODES = re.compile(r"PAID INTERN")

AGGREGATE_COLUMNS = [
    "quarter_label", "transaction_date", "category", "description",
    "amount", "is_member", "party", "data_source",
    "bioguide_id", "member_name", "state", "vendor_name", "vendor_id", "organization", "district",
]

# Repo root, where anomaly_<QUARTER>_leads.csv files live
REPO_DIR = Path(__file__).parent

# Quarter label -> Congress number
def _quarter_to_congress(year: int) -> int:
    return ((year - 1789) // 2) + 1


def build_manifest() -> None:
    if not OUTPUT_DIR.exists():
        print("No output/ directory found. Run the pipeline first.")
        return

    csv_files = sorted(OUTPUT_DIR.glob("*.csv"))
    if not csv_files:
        print("No CSV files found in output/.")
        return

    # Group by quarter label (e.g., "2024Q3")
    quarters: dict[str, dict] = {}

    for path in csv_files:
        match = re.match(r"^(\d{4})Q(\d)-(detail|summary)\.csv$", path.name)
        if not match:
            continue

        year, qtr, file_type = int(match.group(1)), int(match.group(2)), match.group(3)
        label = f"{year}Q{qtr}"
        size_bytes = path.stat().st_size

        if label not in quarters:
            quarters[label] = {
                "year": year,
                "quarter": qtr,
                "congress": _quarter_to_congress(year),
            }

        quarters[label][file_type] = {
            "filename": path.name,
            "size_bytes": size_bytes,
        }

    # Sort by year descending, then quarter descending (newest first)
    manifest = sorted(
        quarters.values(),
        key=lambda q: (q["year"], q["quarter"]),
        reverse=True,
    )

    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Wrote {len(manifest)} quarters to {MANIFEST_PATH}")


def _clean_description(desc: pd.Series) -> pd.Series:
    """Strip quantity suffixes like ' QTY - 12' so one code isn't split in many."""
    return desc.fillna("").str.upper().str.replace(r"\s+QTY - [\d.]+$", "", regex=True).str.strip()


def assign_channels(df: pd.DataFrame) -> pd.Series:
    """Return the outreach channel for each row, or None, per OUTREACH_CHANNELS."""
    channel = pd.Series(None, index=df.index, dtype="object")
    for name, rule in OUTREACH_CHANNELS:
        if "description" in rule:
            hit = df["description_clean"] == rule["description"]
        elif "description_prefix" in rule:
            hit = df["description_clean"].str.startswith(tuple(rule["description_prefix"]))
        else:
            hit = df["category"] == rule["category"]
        channel = channel.mask(channel.isna() & hit, name)
    return channel


def _load_member_detail(output_dir: Path) -> pd.DataFrame:
    frames = []
    for path in sorted(output_dir.glob("*-detail.csv")):
        if not re.match(r"^\d{4}Q\d-detail\.csv$", path.name):
            continue
        frames.append(pd.read_csv(
            path,
            usecols=lambda c: c in AGGREGATE_COLUMNS,
            dtype={
                "description": "string", "is_member": "string", "vendor_name": "string",
                "vendor_id": "string", "member_name": "string", "bioguide_id": "string",
                "district": "string",
            },
            low_memory=False,
        ))
    if not frames:
        return pd.DataFrame(columns=AGGREGATE_COLUMNS)
    df = pd.concat(frames, ignore_index=True)
    for col in AGGREGATE_COLUMNS:
        if col not in df.columns:
            df[col] = pd.Series(pd.NA, index=df.index, dtype="string")
    df = df[df["is_member"].str.lower() == "true"].copy()
    df["description_clean"] = _clean_description(df["description"])
    df["party"] = df["party"].fillna("")
    return df


def _records(df: pd.DataFrame) -> list[dict]:
    out = df.copy()
    if "amount" in out:
        out["amount"] = out["amount"].round(2)
    return out.to_dict(orient="records")


def _write(dest: Path, name: str, data) -> None:
    (dest / name).write_text(json.dumps(data, separators=(",", ":")) + "\n")


def _quarter_key(label: str) -> int:
    return int(label[:4]) * 10 + int(label[-1])


def _line_items(df: pd.DataFrame, quarters: list[str]) -> list[dict]:
    """Description codes that first appear after, or last appear before, the data's edges."""
    staff = df["category"] == "PERSONNEL COMPENSATION"
    keep = df["description_clean"].ne("") & (
        ~staff | df["description_clean"].str.contains(LINE_ITEM_STAFF_CODES)
    )
    rows = df[keep].copy()
    rows["qkey"] = rows["quarter_label"].map(_quarter_key)
    codes = rows.groupby("description_clean").agg(
        first=("qkey", "min"),
        last=("qkey", "max"),
        rows=("amount", "size"),
        total=("amount", "sum"),
        category=("category", lambda c: c.mode().iat[0]),
    )
    start, end = _quarter_key(quarters[0]), _quarter_key(quarters[-1])
    codes = codes[
        (codes["rows"] >= LINE_ITEM_MIN_ROWS)
        & (codes["total"] >= LINE_ITEM_MIN_TOTAL)
        & ((codes["first"] > start) | (codes["last"] < end))
    ].reset_index()
    return [
        {
            "description": r.description_clean,
            "category": r.category,
            "first_quarter": f"{r.first // 10}Q{r.first % 10}",
            "last_quarter": f"{r.last // 10}Q{r.last % 10}",
            "rows": int(r.rows),
            "total": round(float(r.total), 2),
        }
        for r in codes.sort_values(["first", "description_clean"]).itertuples()
    ]


def build_aggregates(
    output_dir: Path | None = None, dest: Path | None = None, leads_dir: Path | None = None,
) -> None:
    """Write small JSON summaries of member-office spending for trends.html and quarter.html."""
    output_dir = output_dir or OUTPUT_DIR
    dest = dest or (output_dir / "aggregates")
    df = _load_member_detail(output_dir)
    if df.empty:
        print("No detail CSVs found; skipping aggregates.")
        return
    dest.mkdir(parents=True, exist_ok=True)
    quarters = sorted(df["quarter_label"].unique())

    # Spending by quarter, category and party
    by_cat = (
        df.groupby(["quarter_label", "category", "party"], observed=True)["amount"]
        .sum().reset_index().rename(columns={"quarter_label": "quarter"})
    )
    _write(dest, "by_quarter_category.json", _records(by_cat))

    # Outreach spending by quarter and channel (every quarter x channel present)
    df["channel"] = assign_channels(df)
    ch = df[df["channel"].notna()]
    grid = pd.MultiIndex.from_product(
        [quarters, [name for name, _ in OUTREACH_CHANNELS]], names=["quarter", "channel"]
    )
    by_channel = (
        ch.groupby(["quarter_label", "channel"])["amount"].sum()
        .rename_axis(["quarter", "channel"]).reindex(grid, fill_value=0.0).reset_index()
    )
    _write(dest, "outreach_channels.json", _records(by_channel))

    # Monthly outreach spending, by payment date (accounts payable rows carry dates)
    dated = ch[ch["data_source"] == "AP"].copy()
    dated["month"] = pd.to_datetime(dated["transaction_date"], errors="coerce").dt.strftime("%Y-%m")
    first_year = int(quarters[0][:4])
    dated = dated[dated["month"].notna() & (dated["month"] >= f"{first_year}-01")]
    monthly = dated.groupby(["month", "channel"])["amount"].sum().reset_index()
    _write(dest, "monthly_outreach.json", _records(monthly))

    # Line items (description codes) that start or stop during the data
    _write(dest, "line_items.json", {
        "first_quarter": quarters[0],
        "last_quarter": quarters[-1],
        "codes": _line_items(df, quarters),
    })

    # Vendor market share by year (cleaned vendor names, shared with the quarter reviews)
    df = add_vendors(df)
    _write(dest, "vendor_markets.json", build_vendor_markets(df, quarters))

    print(f"Wrote aggregates for {len(quarters)} quarters to {dest}")

    # One "Quarter in Review" file per quarter, for quarter.html
    build_quarter_reviews(df, quarters, dest / "quarters", leads_dir=leads_dir or REPO_DIR)

    # One profile per office, for office.html
    build_office_profiles(df, quarters, dest / "offices", leads_dir=leads_dir or REPO_DIR)


if __name__ == "__main__":
    build_manifest()
    build_aggregates()
