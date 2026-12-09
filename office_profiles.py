"""Per-office "fingerprint" profiles for office.html.

build_site.build_aggregates() calls build_office_profiles() with member-office
detail rows that already carry `canonical_vendor` and `channel`. It writes, to
output/aggregates/offices/:

- index.json: every office (member) in the data, for the search box.
- benchmarks.json: what the typical office spent, by year and by quarter.
- <bioguide_id>.json: one office's spending by quarter, its mix of spending by
  category and outreach channel each year, its top payees each year, and any
  anomaly-report story leads that involve it.

Years are calendar years of payment (the quarter a statement covers), as on the
other pages. The House doesn't publish each office's annual allowance in these
statements, so offices are compared with the median office rather than with
their own budget.

"Typical office" figures for a year use offices that served the whole year:
offices with spending against that year's budget in every quarter of the year
(the latest, partial year counts the quarters released so far). Statements also
carry late bills for members who have left, which would otherwise drag the
medians down.
"""

import json
import re
from pathlib import Path

import pandas as pd

from anomaly.config import PERSONNEL_CATEGORIES
from quarter_review import DETECTOR_LABELS

VENDORS_PER_YEAR = 5
LEADS_PATTERN = re.compile(r"^anomaly_(\d{4}Q[1-4])_leads\.csv$")


def _money(x) -> int:
    """Whole dollars: the per-office files are many, so keep them small."""
    return int(round(float(x)))


def _text(x):
    return None if x is None or pd.isna(x) or x == "" else str(x)


def _budget_year_rows(df: pd.DataFrame) -> pd.Series:
    """True for rows charged to the budget of the year they were paid in."""
    return df["organization"].astype("string").str[:4].eq(df["quarter_label"].str[:4]).fillna(False)


def full_year_offices(df: pd.DataFrame, quarters: list[str]) -> dict[str, set[str]]:
    """Offices with this-year budget spending in every released quarter of each year."""
    current = df[_budget_year_rows(df)]
    present = current.groupby("bioguide_id")["quarter_label"].unique().map(set)
    out = {}
    for year in sorted({q[:4] for q in quarters}):
        year_qs = {q for q in quarters if q.startswith(year)}
        out[year] = {b for b, qs in present.items() if year_qs <= qs}
    return out


def _benchmarks(df: pd.DataFrame, quarters: list[str], full: dict[str, set[str]]) -> dict:
    years = sorted(full)
    # Quarterly totals of offices with this-year budget lines in that quarter
    active = df[_budget_year_rows(df)][["quarter_label", "bioguide_id"]].drop_duplicates()
    q_tot = df.groupby(["quarter_label", "bioguide_id"])["amount"].sum().reset_index()
    q_tot = q_tot.merge(active, on=["quarter_label", "bioguide_id"])
    by_quarter = {
        q: {"p25": _money(g.quantile(0.25)), "median": _money(g.median()), "p75": _money(g.quantile(0.75)),
            "offices": int(len(g))}
        for q, g in q_tot.groupby("quarter_label")["amount"]
    }

    by_year = {}
    for year in years:
        rows = df[(df["year"] == year) & df["bioguide_id"].isin(full[year])]
        if rows.empty:
            continue
        totals = rows.groupby("bioguide_id")["amount"].sum()
        cats = rows.groupby(["bioguide_id", "category"])["amount"].sum().unstack(fill_value=0.0)
        shares = cats.div(totals, axis=0)
        staff = cats[[c for c in cats.columns if c in PERSONNEL_CATEGORIES]].sum(axis=1).div(totals)
        outreach = rows[rows["channel"].notna()].groupby("bioguide_id")["amount"].sum().reindex(
            totals.index, fill_value=0.0)
        by_year[year] = {
            "offices": int(len(totals)),
            "total": {"p25": _money(totals.quantile(0.25)), "median": _money(totals.median()),
                      "p75": _money(totals.quantile(0.75))},
            "staff_share": {"median": round(float(staff.median()), 4)},
            "outreach": {"p25": _money(outreach.quantile(0.25)), "median": _money(outreach.median()),
                         "p75": _money(outreach.quantile(0.75))},
            # Median office's amount and share of its spending, per category
            "categories": {
                c: {"median": _money(cats[c].median()), "median_share": round(float(shares[c].median()), 4)}
                for c in cats.columns
            },
        }
    return {
        "years": years,
        "quarters": quarters,
        "full_year_note": "Offices that served the whole year",
        "by_year": by_year,
        "by_quarter": by_quarter,
    }


def _leads_by_office(leads_dir: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for path in sorted(leads_dir.glob("anomaly_*_leads.csv")):
        m = LEADS_PATTERN.match(path.name)
        if not m:
            continue
        for r in pd.read_csv(path, dtype={"bioguide_id": "string"}).itertuples():
            if not _text(r.bioguide_id):
                continue
            out.setdefault(r.bioguide_id, []).append({
                "report": m.group(1),
                "file": path.name,
                "rank": int(r.rank),
                "vendor_name": _text(r.vendor_name),
                "amount": _money(r.amount),
                "quarters": _text(r.quarters),
                "signals": [DETECTOR_LABELS.get(d.strip(), d.strip())
                            for d in str(r.detectors).split(",") if d.strip()],
                "hook": _text(r.hook),
            })
    return out


def build_office_profiles(
    df: pd.DataFrame, quarters: list[str], dest: Path, leads_dir: Path,
) -> dict:
    """Write index.json, benchmarks.json and one file per office. Returns the index."""
    dest.mkdir(parents=True, exist_ok=True)
    df = df[df["bioguide_id"].notna() & (df["bioguide_id"] != "")].copy()
    df["year"] = df["quarter_label"].str[:4]
    full = full_year_offices(df, quarters)
    bench = _benchmarks(df, quarters, full)
    leads = _leads_by_office(leads_dir)
    last_q = quarters[-1]

    # Vectorized summaries, split by office below
    q_tot = df.groupby(["bioguide_id", "quarter_label"])["amount"].sum()
    y_cat = df.groupby(["bioguide_id", "year", "category"])["amount"].sum()
    y_tot = df.groupby(["bioguide_id", "year"])["amount"].sum()
    y_ch = {
        key: {c: _money(v) for c, v in g.droplevel([0, 1]).items()}
        for key, g in df[df["channel"].notna()].groupby(["bioguide_id", "year", "channel"])["amount"].sum()
        .groupby(level=[0, 1])
    }

    # Rank of each full-year office's total among full-year offices that year (1 = most)
    ranks = {}
    for year, offices in full.items():
        t = y_tot[y_tot.index.get_level_values("year") == year].droplevel("year")
        t = t[t.index.isin(offices)].sort_values(ascending=False)
        for i, b in enumerate(t.index, 1):
            ranks[(b, year)] = (i, len(t))

    payees = df[~df["category"].isin(PERSONNEL_CATEGORIES) & df["canonical_vendor"].fillna("").ne("")]
    # Each payee's total, labeled with the category it was mostly paid under
    by_cat = (
        payees.groupby(["bioguide_id", "year", "canonical_vendor", "category"], observed=True)["amount"]
        .sum().reset_index()
    )
    main_cat = by_cat.sort_values("amount", ascending=False).drop_duplicates(
        ["bioguide_id", "year", "canonical_vendor"])[["bioguide_id", "year", "canonical_vendor", "category"]]
    v_tot = (
        by_cat.groupby(["bioguide_id", "year", "canonical_vendor"])["amount"].sum().reset_index()
        .merge(main_cat, on=["bioguide_id", "year", "canonical_vendor"])
        .sort_values("amount", ascending=False)
    )
    v_top = v_tot[v_tot["amount"] > 0].groupby(["bioguide_id", "year"]).head(VENDORS_PER_YEAR)
    v_by_office = {b: g for b, g in v_top.groupby("bioguide_id")}

    # Latest name, party, state and district for each office
    meta = (
        df.sort_values("quarter_label")
        .groupby("bioguide_id")
        .agg(name=("member_name", "last"), party=("party", "last"), state=("state", "last"),
             district=("district", "last"), first=("quarter_label", "min"), last=("quarter_label", "max"))
    )
    # Service range: quarters with spending against that year's budget. Late bills
    # against a departed member's last budget keep arriving for years afterward.
    served = df[_budget_year_rows(df)].groupby("bioguide_id")["quarter_label"].agg(["min", "max"])
    current = set(df[(df["quarter_label"] == last_q) & _budget_year_rows(df)]["bioguide_id"])

    index = []
    for b, m in meta.iterrows():
        years = sorted(y_tot.loc[b].index)
        profile = {
            "id": b,
            "name": _text(m["name"]),
            "party": _text(m["party"]),
            "state": _text(m["state"]),
            "district": _text(m["district"]),
            "first_quarter": m["first"],
            "last_quarter": m["last"],
            "served_first": served["min"].get(b, m["first"]),
            "served_last": served["max"].get(b, m["last"]),
            "current": b in current,
            "quarters": {q: _money(v) for q, v in q_tot.loc[b].items()},
            "years": {},
            "leads": leads.get(b, []),
        }
        vendors = v_by_office.get(b)
        for y in years:
            rank = ranks.get((b, y))
            profile["years"][y] = {
                "total": _money(y_tot.loc[(b, y)]),
                "full_year": b in full.get(y, set()),
                "rank": rank[0] if rank else None,
                "ranked": rank[1] if rank else None,
                "categories": {c: _money(v) for c, v in y_cat.loc[(b, y)].items() if round(v) != 0},
                "outreach": y_ch.get((b, y), {}),
                "vendors": [] if vendors is None else [
                    {"vendor": r.canonical_vendor, "amount": _money(r.amount), "category": r.category}
                    for r in vendors[vendors["year"] == y].itertuples()
                ],
            }
        (dest / f"{b}.json").write_text(_dumps(profile))
        index.append({
            "id": b, "name": profile["name"], "party": profile["party"], "state": profile["state"],
            "district": profile["district"], "first": profile["served_first"], "last": profile["served_last"],
            "current": profile["current"], "leads": len(profile["leads"]),
        })

    index.sort(key=lambda r: (not r["current"], r["name"] or ""))
    (dest / "index.json").write_text(_dumps({"last_quarter": last_q, "offices": index}))
    (dest / "benchmarks.json").write_text(_dumps(bench))
    print(f"Wrote {len(index)} office profiles to {dest}")
    return {"offices": index}


def _dumps(data) -> str:
    return json.dumps(data, separators=(",", ":")) + "\n"
