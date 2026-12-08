"""Load the synthetic workbook into Postgres.

    python -m salesagent.db.ingest            # load reference data (refuses if call data exists)
    python -m salesagent.db.ingest --reseed   # dev reset: drop every table, recreate, load
    python -m salesagent.db.ingest --report docs/data-quality.md

The whole load is one transaction: either every sheet is in, or none is.
Parsing and validation are pure functions so they can be unit-tested without
a database.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, func, insert, select
from sqlalchemy.orm import Session

from salesagent.config import business_rules, settings
from salesagent.db import models as m
from salesagent.db.session import engine as make_engine

# Columns the code relies on, per sheet. A renamed or missing column fails loudly here
# rather than as a confusing error deep in the agent.
EXPECTED_COLUMNS: dict[str, list[str]] = {
    "Retailer_Master": ["Retailer_ID", "Retailer_Name", "City", "State", "Preferred_Language", "Outlet_Type",
                        "Retailer_Segment", "Distributor_ID", "Synthetic_Contact_ID", "Estimated_Monthly_Sales_INR"],
    "Product_Master": ["SKU_ID", "Brand", "Product_Name", "Pack_Size", "Category", "MRP_INR",
                       "Distributor_Billing_Price_INR", "Selling_Unit", "MOQ_Units"],
    "Purchase_History": ["Transaction_ID", "Retailer_ID", "SKU_ID", "Order_Date", "Last_Order_Quantity_Units",
                         "Previous_Order_Quantity_Units", "Average_Monthly_Quantity_Units", "Days_Since_Last_Order"],
    "Distributor_Inventory": ["Distributor_ID", "SKU_ID", "Available_Stock_Units", "Stock_Status", "Last_Updated"],
    "Retailer_Preferences": ["Retailer_ID", "Preferred_Calling_Window", "Preferred_Language", "Preferred_Brands",
                             "Purchase_Frequency_Days", "Typical_Order_Value_INR", "Cross_Sell_Opportunity",
                             "Do_Not_Call_Flag"],
    "Call_Scenarios": ["Scenario_ID", "Scenario_Name", "Retailer_Statement_or_Setup", "Expected_Agent_Behaviour",
                       "Pass_Criteria"],
}


class WorkbookError(ValueError):
    pass


# --------------------------------------------------------------------------- parsing

_UOM = {"ml": "ml", "millilitre": "ml", "l": "l", "litre": "l", "liter": "l", "g": "g", "gm": "g",
        "gram": "g", "kg": "kg"}


def parse_pack_size(label: str) -> tuple[Decimal, str]:
    """'500 ml' -> (500, 'ml'); '1 litre' -> (1, 'l'); '340 g' -> (340, 'g')."""
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+)\s*", str(label))
    if not match or match.group(2).lower() not in _UOM:
        raise WorkbookError(f"Unrecognised pack size: {label!r}")
    return Decimal(match.group(1)), _UOM[match.group(2).lower()]


def parse_window(text: str) -> tuple[dt.time, dt.time]:
    """'15:00-17:00' -> (15:00, 17:00)."""
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", str(text))
    if not match:
        raise WorkbookError(f"Unrecognised calling window: {text!r}")
    h1, m1, h2, m2 = map(int, match.groups())
    start, end = dt.time(h1, m1), dt.time(h2, m2)
    if start >= end:
        raise WorkbookError(f"Calling window ends before it starts: {text!r}")
    return start, end


def parse_brands(text: str) -> list[str]:
    """'Set Wet, Nihar, Saffola' -> ['Set Wet', 'Nihar', 'Saffola']."""
    return [b.strip() for b in str(text).split(",") if b.strip()]


def parse_yes_no(value: str) -> bool:
    v = str(value).strip().lower()
    if v not in ("yes", "no"):
        raise WorkbookError(f"Expected Yes or No, got {value!r}")
    return v == "yes"


def _date(value) -> dt.date:
    return pd.Timestamp(value).date()


# --------------------------------------------------------------------------- reading


def read_workbook(path: Path) -> dict[str, pd.DataFrame]:
    sheets = pd.read_excel(path, sheet_name=None)
    missing_sheets = [s for s in EXPECTED_COLUMNS if s not in sheets]
    if missing_sheets:
        raise WorkbookError(f"Workbook is missing sheets: {missing_sheets}")
    for sheet, cols in EXPECTED_COLUMNS.items():
        missing = [c for c in cols if c not in sheets[sheet].columns]
        if missing:
            raise WorkbookError(f"Sheet {sheet} is missing columns: {missing}")
    return sheets


def to_rows(sheets: dict[str, pd.DataFrame]) -> dict[type[m.Base], list[dict]]:
    """Convert sheets into insert-ready rows, one list per table, in dependency order."""
    rm, pm, ph = sheets["Retailer_Master"], sheets["Product_Master"], sheets["Purchase_History"]
    inv, pref, cs = sheets["Distributor_Inventory"], sheets["Retailer_Preferences"], sheets["Call_Scenarios"]

    distributors = sorted(set(rm.Distributor_ID) | set(inv.Distributor_ID))
    products = []
    for r in pm.itertuples():
        qty, uom = parse_pack_size(r.Pack_Size)
        products.append(dict(sku_id=r.SKU_ID, brand=r.Brand, product_name=r.Product_Name, pack_size_label=r.Pack_Size,
                             pack_qty=qty, pack_uom=uom, category=r.Category, mrp_inr=Decimal(str(r.MRP_INR)),
                             billing_price_inr=Decimal(str(r.Distributor_Billing_Price_INR)),
                             selling_unit=r.Selling_Unit, moq_units=int(r.MOQ_Units)))
    preferences = []
    for r in pref.itertuples():
        start, end = parse_window(r.Preferred_Calling_Window)
        preferences.append(dict(retailer_id=r.Retailer_ID, window_start=start, window_end=end,
                                preferred_language=r.Preferred_Language,
                                preferred_brands=parse_brands(r.Preferred_Brands),
                                purchase_frequency_days=int(r.Purchase_Frequency_Days),
                                typical_order_value_inr=Decimal(str(r.Typical_Order_Value_INR)),
                                cross_sell_flag=r.Cross_Sell_Opportunity, do_not_call=parse_yes_no(r.Do_Not_Call_Flag),
                                dnc_source="workbook"))
    return {
        m.Distributor: [dict(distributor_id=d) for d in distributors],
        m.Retailer: [dict(retailer_id=r.Retailer_ID, name=r.Retailer_Name, city=r.City, state=r.State,
                          preferred_language=r.Preferred_Language, outlet_type=r.Outlet_Type,
                          segment=r.Retailer_Segment, distributor_id=r.Distributor_ID,
                          contact_id=r.Synthetic_Contact_ID, est_monthly_sales_inr=int(r.Estimated_Monthly_Sales_INR))
                     for r in rm.itertuples()],
        m.RetailerPreference: preferences,
        m.Product: products,
        m.PurchaseHistory: [dict(txn_id=r.Transaction_ID, retailer_id=r.Retailer_ID, sku_id=r.SKU_ID,
                                 order_date=_date(r.Order_Date), last_qty=int(r.Last_Order_Quantity_Units),
                                 prev_qty=int(r.Previous_Order_Quantity_Units),
                                 avg_monthly_qty=int(r.Average_Monthly_Quantity_Units),
                                 days_since_last_order=int(r.Days_Since_Last_Order))
                            for r in ph.itertuples()],
        m.DistributorInventory: [dict(distributor_id=r.Distributor_ID, sku_id=r.SKU_ID,
                                      available_units=int(r.Available_Stock_Units), stock_status=r.Stock_Status,
                                      snapshot_date=_date(r.Last_Updated))
                                 for r in inv.itertuples()],
        m.CallScenario: [dict(scenario_id=r.Scenario_ID, name=r.Scenario_Name, setup=r.Retailer_Statement_or_Setup,
                              expected=r.Expected_Agent_Behaviour, pass_criteria=r.Pass_Criteria)
                         for r in cs.itertuples()],
    }


# --------------------------------------------------------------------------- loading

APPLICATION_TABLES = [m.CallEvent, m.OrderItem, m.InventoryMovement, m.Order, m.Callback, m.Case,
                      m.ContactSuppression, m.CallSession, m.CallBrief]


def load(engine: Engine, rows: dict[type[m.Base], list[dict]]) -> dict[str, int]:
    """Replace all reference data in one transaction. Refuses if any call data exists,
    because deleting reference rows under live orders would break history."""
    m.Base.metadata.create_all(engine)
    with Session(engine) as s, s.begin():
        for table in APPLICATION_TABLES:
            if s.scalar(select(func.count()).select_from(table)):
                raise WorkbookError(f"{table.__tablename__} has rows; use --reseed to reset a dev database")
        for table in reversed(list(rows)):
            s.query(table).delete()
        for table, table_rows in rows.items():
            if table_rows:
                s.execute(insert(table), table_rows)
    return {t.__tablename__: len(r) for t, r in rows.items()}


def reseed(engine: Engine, rows: dict[type[m.Base], list[dict]]) -> dict[str, int]:
    """Development reset: drop every table, recreate the schema, load the workbook."""
    m.Base.metadata.drop_all(engine)
    return load(engine, rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reseed", action="store_true", help="drop and recreate every table first (dev only)")
    ap.add_argument("--report", type=Path, help="also write the data-quality report (markdown) to this path")
    ap.add_argument("--database-url", help="override DATABASE_URL")
    args = ap.parse_args(argv)

    from salesagent.db.quality import quality_report, render_markdown

    path = settings().resolved_workbook_path()
    sheets = read_workbook(path)
    rows = to_rows(sheets)
    engine = make_engine(args.database_url)
    counts = (reseed if args.reseed else load)(engine, rows)
    print(f"Loaded {path.name} into {engine.url.render_as_string(hide_password=True)}")
    for table, n in counts.items():
        print(f"  {table:24} {n:5}")
    findings = quality_report(sheets, business_rules())
    print(f"\nData quality: {len(findings)} findings")
    for f in findings:
        print(f"  - {f.title}: {f.evidence}")
    if args.report:
        args.report.write_text(render_markdown(findings, path.name, business_rules().as_of_date))
        print(f"\nReport written to {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
