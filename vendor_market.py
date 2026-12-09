"""Vendor market share by year, for the vendor chart on trends.html.

build_site.build_aggregates() calls build_vendor_markets() with member-office
detail rows that already carry `canonical_vendor` and `channel`. It writes
output/aggregates/vendor_markets.json: for each market, the yearly total and,
for every vendor that ranked in the top VENDORS_PER_YEAR in any year, its
spending and the number of offices it was paid by each year.

Two markets are defined, both from spending codes:

- Outreach: the four outreach channels (advertising, telephone town halls,
  franked mail, printing and mailers). Payees that are carriers or government
  offices rather than outreach firms are left out (see NOT_OUTREACH_FIRMS):
  before late 2021 the town hall code also held ordinary phone bills, and
  postage goes to the Postal Service.
- Office technology: technology service contracts and web, hosting and email
  services. Constituent-mail (CRM) systems and IT support firms both bill here.
"""

import re

import pandas as pd

from anomaly.vendors import is_member_reimbursement

VENDORS_PER_YEAR = 10

MARKETS = [
    {
        "id": "outreach",
        "name": "Outreach firms",
        "note": "Advertising, telephone town halls, franked mail and printing. "
                "Postage, phone carriers and government printers are left out.",
    },
    {
        "id": "technology",
        "name": "Office technology",
        "note": "Technology service contracts and web, hosting and email services, "
                "where constituent-mail systems and IT support are billed.",
    },
]

TECHNOLOGY_CODES = frozenset({"TECHNOLOGY SERVICE CONTRACTS", "WEB DEV HST EMAIL & RLTD SERV"})

# Carriers, card programs and government payees that bill under outreach codes
NOT_OUTREACH_FIRMS = re.compile(
    r"^(?:UNITED STATES POSTAL SERVICE|US POSTAL|USPS|PUBLIC PRINTER|GOVERNMENT PUBLISHING|"
    r"GENERAL SERVICES ADMIN|GSA |VERIZON|VZWRLSS|AT ?& ?T|ATT |SPRINT|T-?MOBILE|COMCAST|"
    r"CENTURYLINK|FRONTIER COMMUNICATIONS|SPECTRUM|CHARTER COMM|COX COMM|WINDSTREAM|RING$|"
    r"PROCOMM)"
)

# Card-program payees: the merchant is not reliably identifiable, in either market
CARD_PROGRAMS = re.compile(r"^(?:CITI PCARD|CITIBANK)")

# Spellings and successor names of the same firm, after cleaning
VENDOR_ALIASES = {
    "FIRESIDE 21": "FIRESIDE21",
    "INDIGOV": "INDIGOVERN",
    "LEIDOS": "LEIDOS DIGITAL SOLUTIONS",
    # Leidos took over Lockheed Martin's government IT business in 2016
    "LOCKHEED MARTIN DESKTOP SOLUTIONS": "LEIDOS DIGITAL SOLUTIONS",
    "CDW GOVERNMENT INC C O ISM IN": "CDW GOVERNMENT",
    "THE FRANKING": "THE FRANKING GROUP",
    "ADOBE ADOBE": "ADOBE",
}

# Display names where title case gets it wrong
DISPLAY_NAMES = {
    "FIRESIDE21": "Fireside21",
    "ICONSTITUENT": "iConstituent",
    "INDIGOVERN": "Indigov",
    "THE AEJ GROUP": "The AEJ Group",
    "ARTICLE I COMMUNCATIONS": "Article I Communications",
    "KAP FRANKED": "KAP Franked",
    "TDM COMMUNICATIONS": "TDM Communications",
    "CCS": "CCS",
    "ONMESSAGE": "OnMessage",
    "IHEART MEDIA ENTERTAINMENT": "iHeartMedia",
    "IHEARTMEDIA": "iHeartMedia",
    "FISCALNOTE": "FiscalNote",
    "BEACON IT SERVICES": "Beacon IT Services",
    "GSL SOLUTIONS": "GSL Solutions",
    "I360": "i360",
    "45PRESS": "45Press",
    "CDW GOVERNMENT": "CDW Government",
    "US CAPITOL HISTORICAL SOCIETY": "U.S. Capitol Historical Society",
    "DCS CONGRESSIONAL": "DCS Congressional",
}

_SMALL_WORDS = {"and", "of", "the", "for", "in", "on", "a", "an", "&"}


def display_name(vendor: str) -> str:
    if vendor in DISPLAY_NAMES:
        return DISPLAY_NAMES[vendor]
    words = vendor.lower().split()
    return " ".join(
        w if i and w in _SMALL_WORDS else w[:1].upper() + w[1:] for i, w in enumerate(words)
    )


def _market_rows(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    vendor = df["canonical_vendor"].astype("string").fillna("").replace(VENDOR_ALIASES)
    base = df.assign(vendor=vendor)
    base = base[
        (base["data_source"] == "AP")
        & (base["vendor"] != "")
        & ~base["vendor"].map(is_member_reimbursement)
        & ~base["vendor"].str.contains(CARD_PROGRAMS)
    ]
    outreach = base[base["channel"].notna() & ~base["vendor"].str.contains(NOT_OUTREACH_FIRMS)]
    technology = base[base["description_clean"].isin(TECHNOLOGY_CODES)]
    return {"outreach": outreach, "technology": technology}


def _money(x: float) -> float:
    return round(float(x), 2)


def build_vendor_markets(df: pd.DataFrame, quarters: list[str]) -> dict:
    """Return the vendor_markets.json payload."""
    years = sorted({q[:4] for q in quarters})
    quarters_per_year = {y: sum(q.startswith(y) for q in quarters) for y in years}
    rows_by_market = _market_rows(df)

    markets = []
    for spec in MARKETS:
        rows = rows_by_market[spec["id"]].assign(year=lambda d: d["quarter_label"].str[:4])
        by_vy = rows.groupby(["vendor", "year"]).agg(
            amount=("amount", "sum"), offices=("bioguide_id", "nunique"),
        ).reset_index()
        by_vy = by_vy[by_vy["amount"] > 0]
        # Rank within each year; keep every vendor that made the top list in some year
        by_vy["rank"] = by_vy.groupby("year")["amount"].rank(ascending=False, method="first").astype(int)
        keep = set(by_vy.loc[by_vy["rank"] <= VENDORS_PER_YEAR, "vendor"])
        totals = rows.groupby("year")["amount"].sum()
        offices = rows.groupby("year")["bioguide_id"].nunique()

        vendors = []
        for vendor, g in by_vy[by_vy["vendor"].isin(keep)].groupby("vendor"):
            g = g.set_index("year")
            vendors.append({
                "vendor": vendor,
                "name": display_name(vendor),
                "total": _money(g["amount"].sum()),
                "years": {
                    y: {"amount": _money(r.amount), "offices": int(r.offices), "rank": int(r["rank"])}
                    for y, r in g.iterrows()
                },
            })
        vendors.sort(key=lambda v: -v["total"])
        markets.append({
            **spec,
            "totals": {y: _money(totals.get(y, 0.0)) for y in years},
            "offices": {y: int(offices.get(y, 0)) for y in years},
            "vendors": vendors,
        })

    return {
        "years": years,
        "quarters_per_year": quarters_per_year,
        "vendors_per_year": VENDORS_PER_YEAR,
        "markets": markets,
    }
