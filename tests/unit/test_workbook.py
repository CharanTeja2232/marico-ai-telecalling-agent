"""Workbook reading, row conversion and quality findings: no database needed."""

import datetime as dt

import pytest

from salesagent.config import load_business_rules, settings
from salesagent.db import models as m
from salesagent.db.ingest import WorkbookError, read_workbook
from salesagent.db.quality import quality_report


def test_row_counts(rows):
    counts = {t: len(r) for t, r in rows.items()}
    assert counts == {m.Distributor: 10, m.Retailer: 100, m.RetailerPreference: 100, m.Product: 20,
                      m.PurchaseHistory: 1000, m.DistributorInventory: 200, m.CallScenario: 19}


def test_rows_are_typed(rows):
    product = next(r for r in rows[m.Product] if r["sku_id"] == "P007")
    assert (product["pack_qty"], product["pack_uom"], product["selling_unit"]) == (5, "l", "5-litre pack")
    assert str(product["billing_price_inr"]) == "820"
    pref = next(r for r in rows[m.RetailerPreference] if r["retailer_id"] == "R001")
    assert pref["do_not_call"] is True and pref["window_start"] == dt.time(15)


def test_missing_column_fails_loudly(tmp_path, sheets):
    broken = {k: v.copy() for k, v in sheets.items()}
    broken["Product_Master"] = broken["Product_Master"].drop(columns=["Distributor_Billing_Price_INR"])
    path = tmp_path / "broken.xlsx"
    import pandas as pd
    with pd.ExcelWriter(path) as w:
        for name, df in broken.items():
            df.to_excel(w, sheet_name=name, index=False)
    with pytest.raises(WorkbookError, match="Distributor_Billing_Price_INR"):
        read_workbook(path)


def test_quality_report_finds_known_quirks(sheets, rules):
    findings = {f.title: f for f in quality_report(sheets, rules)}
    assert "R001 Sharma Traders" in findings["Do-not-call retailers"].evidence
    assert "R025" in findings["Do-not-call retailers"].evidence and "R082" in findings["Do-not-call retailers"].evidence
    assert "20 names are shared" in findings["Retailer names are not unique"].evidence
    assert "Assamese (5)" in findings["Preferred languages and voice coverage"].evidence
    assert "13/13 already buy Saffola Oats" in findings["Cross-sell flags often contradict purchase history"].evidence
    assert "test scenarios: README 20, actual 19" in findings["README counts disagree with the data"].evidence
    assert "1000/1000 rows" in findings["Data is anchored to one reference date"].evidence


def test_thresholds_come_from_config(sheets, rules, tmp_path):
    """Changing the YAML changes the output (plan Phase 1/3: no hard-coded thresholds)."""
    text = settings().business_rules_path.read_text().replace("cover_ratio: 1.0", "cover_ratio: 2.0")
    alt = tmp_path / "rules.yaml"
    alt.write_text(text)
    due = lambda r: next(f for f in quality_report(sheets, r) if f.title == "How many SKUs are due").evidence
    assert "508/1000" in due(rules)
    assert "508/1000" not in due(load_business_rules(alt))
