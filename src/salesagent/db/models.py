"""Database schema (build-plan §3).

Reference tables mirror the workbook sheets. Application tables hold what calls
produce; Phase 2 onward writes to them. Invariants that protect money and
consent are enforced here as constraints as well as in code, so a bug in the
application cannot store, say, negative stock or a duplicate order.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Money = Numeric(12, 2)


class Base(DeclarativeBase):
    pass


def _now() -> Mapped[dt.datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


# =========================================================================== reference data


class Distributor(Base):
    __tablename__ = "distributors"
    distributor_id: Mapped[str] = mapped_column(String(10), primary_key=True)


class Retailer(Base):
    __tablename__ = "retailers"
    retailer_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(Text)  # not unique: 20 names are shared
    city: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    preferred_language: Mapped[str] = mapped_column(Text)
    outlet_type: Mapped[str] = mapped_column(Text)
    segment: Mapped[str] = mapped_column(Text)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"), index=True)
    contact_id: Mapped[str] = mapped_column(Text, unique=True)  # identity is by contact, never by name
    est_monthly_sales_inr: Mapped[int] = mapped_column(Integer)


class RetailerPreference(Base):
    __tablename__ = "retailer_preferences"
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), primary_key=True)
    window_start: Mapped[dt.time] = mapped_column(Time)
    window_end: Mapped[dt.time] = mapped_column(Time)
    preferred_language: Mapped[str] = mapped_column(Text)
    preferred_brands: Mapped[list[str]] = mapped_column(ARRAY(Text))
    purchase_frequency_days: Mapped[int] = mapped_column(Integer)
    typical_order_value_inr: Mapped[Decimal] = mapped_column(Money)
    cross_sell_flag: Mapped[str] = mapped_column(Text)
    do_not_call: Mapped[bool] = mapped_column()
    dnc_updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    dnc_source: Mapped[str] = mapped_column(Text, default="workbook")  # 'workbook' or 'call:<session_id>'

    __table_args__ = (CheckConstraint("window_start < window_end", name="ck_window_order"),)


class Product(Base):
    __tablename__ = "products"
    sku_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    brand: Mapped[str] = mapped_column(Text)
    product_name: Mapped[str] = mapped_column(Text)
    pack_size_label: Mapped[str] = mapped_column(Text)  # as in the workbook, e.g. "500 ml"
    pack_qty: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    pack_uom: Mapped[str] = mapped_column(String(4))  # ml, l, g, kg
    category: Mapped[str] = mapped_column(Text)
    mrp_inr: Mapped[Decimal] = mapped_column(Money)
    billing_price_inr: Mapped[Decimal] = mapped_column(Money)  # the only price used for order value
    selling_unit: Mapped[str] = mapped_column(Text)
    moq_units: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        CheckConstraint("billing_price_inr > 0 AND mrp_inr >= billing_price_inr", name="ck_prices"),
        CheckConstraint("moq_units >= 1", name="ck_moq"),
        CheckConstraint("pack_uom IN ('ml', 'l', 'g', 'kg')", name="ck_pack_uom"),
    )


class PurchaseHistory(Base):
    """One summary row per retailer and SKU (not a transaction log, despite the workbook's Transaction_ID)."""

    __tablename__ = "purchase_history"
    txn_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    order_date: Mapped[dt.date] = mapped_column(Date)
    last_qty: Mapped[int] = mapped_column(Integer)
    prev_qty: Mapped[int] = mapped_column(Integer)
    avg_monthly_qty: Mapped[int] = mapped_column(Integer)
    days_since_last_order: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        UniqueConstraint("retailer_id", "sku_id", name="uq_history_retailer_sku"),
        CheckConstraint("last_qty >= 0 AND prev_qty >= 0 AND avg_monthly_qty >= 0", name="ck_history_qty"),
    )


class DistributorInventory(Base):
    __tablename__ = "distributor_inventory"
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"), primary_key=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"), primary_key=True)
    available_units: Mapped[int] = mapped_column(Integer)
    stock_status: Mapped[str] = mapped_column(Text)
    snapshot_date: Mapped[dt.date] = mapped_column(Date)

    __table_args__ = (CheckConstraint("available_units >= 0", name="ck_stock_non_negative"),)


class CallScenario(Base):
    __tablename__ = "call_scenarios"
    scenario_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    setup: Mapped[str] = mapped_column(Text)
    expected: Mapped[str] = mapped_column(Text)
    pass_criteria: Mapped[str] = mapped_column(Text)


REFERENCE_TABLES = [Distributor, Retailer, RetailerPreference, Product, PurchaseHistory,
                    DistributorInventory, CallScenario]


# =========================================================================== application data


class CallBrief(Base):
    __tablename__ = "call_briefs"
    brief_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    as_of_date: Mapped[dt.date] = mapped_column(Date)
    rules_version: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[dt.datetime] = _now()


class CallSession(Base):
    __tablename__ = "call_sessions"
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    brief_id: Mapped[int | None] = mapped_column(ForeignKey("call_briefs.brief_id"))
    mode: Mapped[str] = mapped_column(Text)  # text / voice / sim
    stage: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    state: Mapped[dict] = mapped_column(JSONB, default=dict)
    state_version: Mapped[int] = mapped_column(Integer, default=0)  # optimistic concurrency (§9a)
    outcome: Mapped[str | None] = mapped_column(Text)
    llm_model: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[dt.datetime] = _now()
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (CheckConstraint("mode IN ('text', 'voice', 'sim')", name="ck_session_mode"),)


class CallEvent(Base):
    __tablename__ = "call_events"
    event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("call_sessions.session_id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    ts: Mapped[dt.datetime] = _now()
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    latency_ms: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (UniqueConstraint("session_id", "seq", name="uq_event_seq"),)


class Order(Base):
    __tablename__ = "orders"
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("call_sessions.session_id"))
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"))
    idempotency_key: Mapped[str] = mapped_column(Text, unique=True)  # session_id:cart_version
    cart_version: Mapped[int] = mapped_column(Integer)
    order_value_inr: Mapped[Decimal] = mapped_column(Money)
    status: Mapped[str] = mapped_column(Text, default="CONFIRMED")
    confirmed_at: Mapped[dt.datetime] = _now()
    confirmation_text: Mapped[str] = mapped_column(Text)  # the retailer's own words (ADR-006)
    language: Mapped[str] = mapped_column(Text)
    # Outbox for OMS submission (ADR-010)
    oms_status: Mapped[str] = mapped_column(Text, default="PENDING")
    oms_payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    oms_attempts: Mapped[int] = mapped_column(Integer, default=0)
    oms_next_retry_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    oms_last_error: Mapped[str | None] = mapped_column(Text)
    oms_reference: Mapped[str | None] = mapped_column(Text)  # the OMS's id once accepted

    __table_args__ = (
        CheckConstraint("order_value_inr > 0", name="ck_order_value"),
        CheckConstraint("status IN ('CONFIRMED', 'SUBMITTED', 'ACCEPTED', 'PARTIAL', 'REJECTED')",
                        name="ck_order_status"),
        CheckConstraint("oms_status IN ('PENDING', 'RETRY', 'SUBMITTED', 'FAILED')", name="ck_oms_status"),
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.order_id"), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    quantity: Mapped[int] = mapped_column(Integer)
    selling_unit: Mapped[str] = mapped_column(Text)
    unit_price_inr: Mapped[Decimal] = mapped_column(Money)  # captured at commit
    line_value_inr: Mapped[Decimal] = mapped_column(Money)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_item_qty"),
        CheckConstraint("line_value_inr = quantity * unit_price_inr", name="ck_item_value"),
        UniqueConstraint("order_id", "sku_id", name="uq_item_sku"),
    )


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"))
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    delta: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.order_id"))
    ts: Mapped[dt.datetime] = _now()


class Callback(Base):
    __tablename__ = "callbacks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("call_sessions.session_id"))
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    due_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    assignee: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="PENDING")

    __table_args__ = (
        CheckConstraint("assignee IN ('ai', 'human')", name="ck_callback_assignee"),
        CheckConstraint("status IN ('PENDING', 'DONE', 'CANCELLED')", name="ck_callback_status"),
        # One pending callback per call (Phase 0 L6); enforced even under concurrent requests.
        Index("uq_callback_pending_per_session", "session_id", unique=True,
              postgresql_where=text("status = 'PENDING'")),
    )


class Case(Base):
    __tablename__ = "cases"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("call_sessions.session_id"))
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    type: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    sku_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    needs_human: Mapped[bool] = mapped_column(default=False)
    verified_party: Mapped[bool] = mapped_column(default=True)
    status: Mapped[str] = mapped_column(Text, default="OPEN")
    created_at: Mapped[dt.datetime] = _now()

    __table_args__ = (
        CheckConstraint("type IN ('complaint', 'human_request', 'discount_request', 'market_insight', 'other')",
                        name="ck_case_type"),
    )


class ContactSuppression(Base):
    """A DNC request from an unverified person: no automated calls to the contact until reviewed (ADR-009)."""

    __tablename__ = "contact_suppressions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    contact_id: Mapped[str] = mapped_column(Text, index=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("call_sessions.session_id"))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending_review")
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('pending_review', 'confirmed_dnc', 'released')", name="ck_suppression_status"),
        Index("uq_suppression_pending_per_contact", "contact_id", unique=True,
              postgresql_where=text("status = 'pending_review'")),
    )
