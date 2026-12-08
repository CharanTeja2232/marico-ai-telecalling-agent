from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from salesagent.config import business_rules, settings
from salesagent.db.ingest import read_workbook, reseed, to_rows
from salesagent.domain.clock import IST

# Business "now" for tests: the data's as-of date, late morning (inside calling hours).
NOW = dt.datetime(2026, 11, 20, 11, 0, tzinfo=IST)


@pytest.fixture(scope="session")
def sheets():
    return read_workbook(settings().resolved_workbook_path())


@pytest.fixture(scope="session")
def rows(sheets):
    return to_rows(sheets)


@pytest.fixture(scope="session")
def rules():
    return business_rules()


@pytest.fixture(scope="session")
def test_engine():
    """The separate salesagent_test database. Fails loudly (not skips) if Postgres is down,
    so a missing database can never look like a passing suite."""
    engine = create_engine(settings().test_database_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as e:
        pytest.fail(f"Test database unreachable ({settings().test_database_url}). Run: docker compose up -d\n{e}")
    yield engine
    engine.dispose()


@pytest.fixture
def db(test_engine, rows):
    """A freshly reseeded test database for each test."""
    reseed(test_engine, rows)
    return test_engine


@pytest.fixture
def factory(db):
    return sessionmaker(db, expire_on_commit=False)


@pytest.fixture
def now():
    return NOW
