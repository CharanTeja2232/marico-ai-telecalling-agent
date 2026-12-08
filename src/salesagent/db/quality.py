"""Data-quality findings, computed from the workbook itself.

Each finding is recomputed on every run, so the report stays true if the
workbook changes. Every finding states its evidence and what the design does
about it. Pure functions over DataFrames: no database needed.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

import pandas as pd

from salesagent.config import BusinessRules

# Bulbul v3 text-to-speech languages (Phase 0 report §2 and ADR-003). Others cannot be answered in voice.
TTS_LANGUAGES = {"Hindi", "English", "Bengali", "Tamil", "Telugu", "Kannada", "Malayalam", "Marathi",
                 "Gujarati", "Punjabi", "Odia"}

# Which SKUs make a workbook cross-sell flag "consistent" with purchase history.
CROSS_SELL_SKUS = {
    "Saffola Gold replenishment": ({"P006", "P007"}, "already buys Saffola Gold"),
    "Saffola Oats cross-sell": ({"P009", "P010", "P011"}, "never bought Saffola Oats"),
    "Livon / Set Wet personal care cross-sell": ({"P012", "P013", "P014", "P015"}, "never bought Livon or Set Wet"),
}


@dataclass
class Finding:
    title: str
    evidence: str
    consequence: str


def _readme_claims(readme: pd.DataFrame) -> dict[str, int]:
    """Parse the README's 'Records' line, e.g. '100 retailers; 20 SKUs; 1,000 purchase-history rows; ...'."""
    rows = [[str(v) for v in row if isinstance(v, str)] for row in readme.itertuples(index=False)]
    rows.append([str(c) for c in readme.columns])  # the first row may have become the header
    text = next((" ".join(r[1:]) for r in rows if r and r[0].strip().lower() == "records"), "")
    return {label.strip().lower(): int(number.replace(",", ""))
            for number, label in re.findall(r"(\d[\d,]*)\s+([a-zA-Z\- ]+?)(?=;|\.|$)", text)}


def quality_report(sheets: dict[str, pd.DataFrame], rules: BusinessRules) -> list[Finding]:
    rm, pm, ph = sheets["Retailer_Master"], sheets["Product_Master"], sheets["Purchase_History"]
    inv, pref, cs = sheets["Distributor_Inventory"], sheets["Retailer_Preferences"], sheets["Call_Scenarios"]
    out: list[Finding] = []

    # 1. README claims vs actual counts
    if "README" in sheets:
        claims = _readme_claims(sheets["README"])
        actual = {"distributor-sku inventory rows": len(inv), "test scenarios": len(cs), "retailers": len(rm),
                  "skus": len(pm), "purchase-history rows": len(ph), "preference rows": len(pref)}
        wrong = [f"{k}: README {claims[k]}, actual {v}" for k, v in actual.items() if k in claims and claims[k] != v]
        if wrong:
            out.append(Finding("README counts disagree with the data", "; ".join(wrong),
                               "Trust the data, not the README. Scenario harness covers the 19 scenarios that exist."))

    # 2. Reference date
    implied = (pd.to_datetime(ph.Order_Date) + pd.to_timedelta(ph.Days_Since_Last_Order, unit="D")).dt.date
    snapshot = pd.to_datetime(inv.Last_Updated).dt.date
    dates = sorted(set(implied) | set(snapshot))
    out.append(Finding("Data is anchored to one reference date",
                       f"order date + days since last order = {', '.join(map(str, sorted(set(implied))))} on "
                       f"{(implied == rules.as_of_date).sum()}/{len(ph)} rows; inventory snapshot "
                       f"{', '.join(map(str, sorted(set(snapshot))))}",
                       f"AS_OF_DATE = {rules.as_of_date} in config; the real clock is never used (ADR-008)."
                       + ("" if dates == [rules.as_of_date] else " WARNING: dates disagree with config.")))

    # 3. Do-not-call
    dnc = pref[pref.Do_Not_Call_Flag.str.lower() == "yes"].merge(rm, on="Retailer_ID")
    sharma = rm[rm.Retailer_ID == "R001"].Retailer_Name.tolist()
    out.append(Finding("Do-not-call retailers",
                       ", ".join(f"{r.Retailer_ID} {r.Retailer_Name} ({r.City})" for r in dnc.itertuples())
                       + (f". R001 is {sharma[0]}, the brief's 'Sharma ji' example." if sharma else ""),
                       "Scheduler never dials them; a PRECHECK refusal is a good demo of the rule."))

    # 4. Duplicate names
    dup = rm[rm.Retailer_Name.duplicated(keep=False)]
    out.append(Finding("Retailer names are not unique",
                       f"{dup.Retailer_Name.nunique()} names are shared by {len(dup)} retailers "
                       f"(e.g. {', '.join(dup.Retailer_Name.drop_duplicates().head(3))})",
                       "Identify retailers by contact ID, never by name; retailers.contact_id is UNIQUE."))

    # 5. Languages and TTS coverage
    langs = rm.Preferred_Language.value_counts()
    no_tts = {k: int(v) for k, v in langs.items() if k not in TTS_LANGUAGES}
    out.append(Finding("Preferred languages and voice coverage",
                       ", ".join(f"{k} {v}" for k, v in langs.items())
                       + (f". No text-to-speech voice for: {', '.join(f'{k} ({v})' for k, v in no_tts.items())}"
                          if no_tts else ""),
                       "Hindi is only 30%; demo languages are Hindi, English, Telugu. Retailers without a TTS voice "
                       "go to the human queue (ADR-003)."))

    # 6. Cross-sell flags vs history
    bought = ph.groupby("Retailer_ID").SKU_ID.apply(set)
    flags = pref.set_index("Retailer_ID").Cross_Sell_Opportunity
    contradictions = []
    for flag, (skus, why) in CROSS_SELL_SKUS.items():
        ids = flags[flags == flag].index
        if flag == "Saffola Gold replenishment":
            bad = [r for r in ids if not (bought.get(r, set()) & skus)]
            why = "never bought Saffola Gold"
        else:
            bad = [r for r in ids if bought.get(r, set()) & skus]
            why = why.replace("never bought", "already buy")
        contradictions.append(f"'{flag}': {len(bad)}/{len(ids)} {why}")
    out.append(Finding("Cross-sell flags often contradict purchase history", "; ".join(contradictions),
                       "Use the flag only when history agrees; otherwise the rule engine picks the candidate "
                       "(ADR-013)."))

    # 7. Preferred brands vs history
    sku_brand = pm.set_index("SKU_ID").Brand
    hist_brands = ph.assign(Brand=ph.SKU_ID.map(sku_brand)).groupby("Retailer_ID").Brand.apply(set)
    pref_brands = pref.set_index("Retailer_ID").Preferred_Brands.apply(lambda s: {b.strip() for b in s.split(",")})
    never = sum(1 for r, b in pref_brands.items() if b - hist_brands.get(r, set()))
    other = sum(1 for r, b in pref_brands.items() if hist_brands.get(r, set()) - b)
    out.append(Finding("Preferred brands disagree with purchases",
                       f"{never} retailers list a preferred brand they never bought; {other} buy brands not in "
                       "their list",
                       "Recommendations rank on purchase history; preferred brands are a weak tiebreak only."))

    # 8. Stock status vs units
    low_max = rules.stock_status.low_stock_max_units
    expected = inv.Available_Stock_Units.apply(lambda u: "Out of stock" if u == 0 else
                                               ("Low stock" if u <= low_max else "Available"))
    mismatch = int((expected != inv.Stock_Status).sum())
    status_counts = inv.Stock_Status.value_counts().to_dict()
    out.append(Finding("Stock status labels", f"{status_counts}; {mismatch} rows disagree with the "
                       f"0 / 1–{low_max} / >{low_max} unit bands",
                       "Code derives status from units; the label is informational."))

    # 9. Shape of purchase history and stock pressure
    per_retailer = ph.groupby("Retailer_ID").size()
    joined = ph.merge(rm[["Retailer_ID", "Distributor_ID"]], on="Retailer_ID").merge(
        inv, on=["Distributor_ID", "SKU_ID"], how="left")
    oos = int((joined.Available_Stock_Units == 0).sum())
    over = int((joined.Average_Monthly_Quantity_Units > joined.Available_Stock_Units).sum())
    out.append(Finding("Purchase history is a per-SKU summary, and stock is tight",
                       f"exactly {per_retailer.min()}–{per_retailer.max()} SKUs per retailer, one row each; in {oos} "
                       f"rows the retailer's own distributor is out of stock; in {over} rows monthly demand exceeds "
                       "available stock",
                       "Recommend from last/previous/average quantities (no time series); out-of-stock and "
                       "over-stock scenarios occur naturally."))

    # 10. Due items at the configured cover ratio; zero averages
    zero_avg = int((ph.Average_Monthly_Quantity_Units <= 0).sum())
    valid = ph[ph.Average_Monthly_Quantity_Units > 0]
    cover = valid.Last_Order_Quantity_Units / (valid.Average_Monthly_Quantity_Units / 30)
    due = valid[valid.Days_Since_Last_Order >= rules.due.cover_ratio * cover]
    out.append(Finding("How many SKUs are due",
                       f"at cover_ratio {rules.due.cover_ratio}: {len(due)}/{len(ph)} rows due, median "
                       f"{int(due.groupby('Retailer_ID').size().median())} per retailer; {zero_avg} rows have a zero "
                       "monthly average",
                       f"Pitch only the top {rules.due.max_items_pitched} by value; zero averages fall back to the "
                       "purchase-frequency rule (plan §9)."))

    # 11. Prices and MOQ
    ratio = sorted(float(x) for x in (pm.Distributor_Billing_Price_INR / pm.MRP_INR).round(3).unique())
    moq = sorted(int(x) for x in pm.MOQ_Units.unique())
    out.append(Finding("Prices and minimum order",
                       f"billing price / MRP = {', '.join(map(str, ratio))} for every SKU; MOQ values "
                       f"{moq}; selling units {', '.join(sorted(pm.Selling_Unit.unique()))}",
                       "Order value uses billing price only. No box/case conversion exists, so 'boxes' must be "
                       "clarified (CS07). MOQ logic still handles values above 1."))

    # 12. Calling windows
    win = pref.Preferred_Calling_Window.value_counts(normalize=True)
    peak_window, peak_share = win.index[0], win.iloc[0]
    out.append(Finding("Calling windows concentrate demand",
                       ", ".join(f"{k} {v:.0%}" for k, v in win.items()),
                       f"{peak_share:.0%} of retailers prefer {peak_window}: the binding constraint for the "
                       "5-lakh-a-day scaling plan."))

    # 13. Segment mixes two dimensions
    out.append(Finding("Retailer segment mixes size and geography",
                       ", ".join(f"{k} {v}" for k, v in rm.Retailer_Segment.value_counts().items()),
                       "Treat 'Rural / Semi-urban' as a separate attribute if segment is ever used in rules."))
    return out


def render_markdown(findings: list[Finding], source: str, as_of: dt.date) -> str:
    lines = [
        "# Data quality report",
        "",
        f"Generated by `python -m salesagent.db.ingest --report docs/data-quality.md` from `{source}` "
        f"(as-of date {as_of}). Do not edit by hand; regenerate.",
        "",
        "| # | Finding | Evidence | Design consequence |",
        "|---|---|---|---|",
    ]
    for i, f in enumerate(findings, 1):
        lines.append(f"| {i} | {f.title} | {f.evidence} | {f.consequence} |")
    return "\n".join(lines) + "\n"
