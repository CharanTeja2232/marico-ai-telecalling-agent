"""Ingestion against the real Postgres test database (docker compose up -d)."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from salesagent.db import models as m
from salesagent.db.ingest import WorkbookError, load, reseed

pytestmark = pytest.mark.db

EXPECTED = {"distributors": 10, "retailers": 100, "retailer_preferences": 100, "products": 20,
            "purchase_history": 1000, "distributor_inventory": 200, "call_scenarios": 19}


@pytest.fixture
def db(test_engine, rows):
    reseed(test_engine, rows)
    return test_engine


def test_counts(db):
    with Session(db) as s:
        got = {t.__tablename__: s.scalar(select(func.count()).select_from(t)) for t in m.REFERENCE_TABLES}
    assert got == EXPECTED


def test_types_round_trip(db):
    with Session(db) as s:
        p = s.get(m.Product, "P001")
        assert p.billing_price_inr == Decimal("176.00") and isinstance(p.billing_price_inr, Decimal)
        pref = s.get(m.RetailerPreference, "R001")
        assert pref.do_not_call and pref.preferred_brands == ["Set Wet", "Nihar", "Saffola"]


@pytest.mark.parametrize("change", [
    # each of these must be refused by the database itself, not only by application code
    lambda s: s.execute(update(m.DistributorInventory).where(m.DistributorInventory.sku_id == "P001")
                        .values(available_units=-1)),
    lambda s: s.add(m.Retailer(retailer_id="R999", name="X", city="X", state="X", preferred_language="Hindi",
                               outlet_type="Kirana", segment="Low", distributor_id="D999", contact_id="TEST-9999",
                               est_monthly_sales_inr=1)),
    lambda s: s.add(m.Retailer(retailer_id="R998", name="X", city="X", state="X", preferred_language="Hindi",
                               outlet_type="Kirana", segment="Low", distributor_id="D001", contact_id="TEST-0001",
                               est_monthly_sales_inr=1)),
    lambda s: s.add(m.PurchaseHistory(txn_id="T99999", retailer_id="R001", sku_id="P007", order_date="2026-11-01",
                                      last_qty=1, prev_qty=1, avg_monthly_qty=1, days_since_last_order=19)),
], ids=["negative-stock", "unknown-distributor", "duplicate-contact", "duplicate-retailer-sku"])
def test_constraints(db, change):
    with Session(db) as s, pytest.raises(IntegrityError):
        change(s)  # a Core UPDATE fails here; an ORM add fails at flush
        s.flush()


def test_load_refuses_when_call_data_exists(db, rows):
    with Session(db) as s, s.begin():
        s.add(m.CallSession(session_id=uuid.uuid4(), retailer_id="R022", mode="text", stage="VERIFY",
                            language="hi-IN"))
    with pytest.raises(WorkbookError, match="call_sessions has rows"):
        load(db, rows)
    reseed(db, rows)  # the explicit dev reset clears it
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(m.CallSession)) == 0


def test_reseed_restores_snapshot(db, rows):
    key = {"distributor_id": "D003", "sku_id": "P001"}
    with Session(db) as s, s.begin():
        s.execute(update(m.DistributorInventory).filter_by(**key).values(available_units=0))
    reseed(db, rows)
    with Session(db) as s:
        assert s.get(m.DistributorInventory, key).available_units == 11  # workbook value


def test_load_is_all_or_nothing(db, rows):
    """A bad row anywhere means nothing changes: the previous data survives intact."""
    bad = {t: list(r) for t, r in rows.items()}
    bad[m.CallScenario] = bad[m.CallScenario] + [dict(bad[m.CallScenario][0])]  # duplicate primary key
    with pytest.raises(IntegrityError):
        load(db, bad)
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(m.Retailer)) == 100
        assert s.scalar(select(func.count()).select_from(m.CallScenario)) == 19
