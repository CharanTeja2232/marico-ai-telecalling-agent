"""Configuration: environment settings (.env) and business rules (config/business_rules.yaml).

Two sources on purpose: deployment settings (database URL, API keys) differ per
environment and may be secret; business rules are reviewed, versioned policy that
the whole team should be able to read and change without touching code.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
WORKBOOK_NAME = "Marico_Synthetic_Data.xlsx"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://salesagent:salesagent@localhost:5433/salesagent"
    test_database_url: str = "postgresql+psycopg://salesagent:salesagent@localhost:5433/salesagent_test"
    eval_database_url: str = "postgresql+psycopg://salesagent:salesagent@localhost:5433/salesagent_eval"
    sarvam_api_key: SecretStr | None = None
    llm_model: str = "sarvam-105b-conversations"  # chosen in Phase 0 (ADR-003)
    workbook_path: Path | None = None
    business_rules_path: Path = ROOT / "config" / "business_rules.yaml"

    def resolved_workbook_path(self) -> Path:
        candidates = ([self.workbook_path] if self.workbook_path
                      else [ROOT / "data" / WORKBOOK_NAME, ROOT / WORKBOOK_NAME])
        for path in candidates:
            if path and path.exists():
                return path
        raise FileNotFoundError(f"Workbook not found; looked in: {', '.join(str(p) for p in candidates)}")


# --------------------------------------------------------------------------- business rules


class DueRules(BaseModel):
    cover_ratio: float
    max_items_pitched: int


class QuantityRules(BaseModel):
    cap_multiplier: float
    reconfirm_multiplier: float
    reconfirm_default_qty: int


class CrossSellRules(BaseModel):
    max_per_call: int
    only_after_core_order: bool
    skip_when: list[str]
    starter_qty: int
    adjacency: dict[str, list[str]]  # category the retailer buys -> SKUs to offer, in order


class UpsellRules(BaseModel):
    trade_up_min_monthly_qty: int


class SubstituteRules(BaseModel):
    order: list[str]


class StockStatusRules(BaseModel):
    low_stock_max_units: int


class ConversationRules(BaseModel):
    max_clarify_attempts: int
    language_switch_turns: int
    language_vote_min_words: int
    max_proactive_pitches: int
    max_confirm_refusals: int


class CallingRules(BaseModel):
    allowed_hours: tuple[dt.time, dt.time]
    max_attempts_per_day: int
    enabled_languages: list[str]


class OmsRules(BaseModel):
    retry_backoff_seconds: list[int]
    max_attempts: int


class VoiceRules(BaseModel):
    """Voice bridge thresholds (Phase 6, ADR-018). Starting values; tuned from live measurements."""
    echo_min_overlap: float
    echo_tail_s: float
    duplicate_window_s: float
    empty_turn_wait_s: float
    end_timeout_s: float
    smart_turn_stop_secs: float
    stt_model: str
    stt_mode: str
    tts_model: str
    tts_voice: str
    keyterms: list[str]


class BusinessRules(BaseModel):
    as_of_date: dt.date
    rules_version: str
    due: DueRules
    quantity: QuantityRules
    cross_sell: CrossSellRules
    upsell: UpsellRules
    substitutes: SubstituteRules
    stock_status: StockStatusRules
    conversation: ConversationRules
    calling: CallingRules
    oms: OmsRules
    voice: VoiceRules


def load_business_rules(path: Path) -> BusinessRules:
    return BusinessRules.model_validate(yaml.safe_load(path.read_text()))


@lru_cache
def settings() -> Settings:
    return Settings()


@lru_cache
def business_rules() -> BusinessRules:
    return load_business_rules(settings().business_rules_path)
