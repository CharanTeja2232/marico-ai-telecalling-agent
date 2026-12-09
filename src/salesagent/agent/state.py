"""Everything a call needs to remember, saved to call_sessions.state after every turn.

The LLM's message history is *not* state: business facts (cart, read-back, identity,
order) live here and are put back into the prompt on every call (build-plan §5).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from salesagent.domain.cart import Cart

STAGES = ("VERIFY", "ORDER", "CONFIRM", "CLOSE", "ENDED")


class Turn(BaseModel):
    text: str
    language: str | None = None


class Readback(BaseModel):
    version: int  # the cart version it describes
    text: str  # exactly what was spoken
    prices: dict[str, str]  # sku -> unit price the retailer heard (agreed prices for commit)
    numbers: list[int]  # every number in the read-back (for the content check)
    status: str  # pending | speaking | completed | interrupted (text mode: completed when shown)
    turn_index: int  # retailer turns before it was produced; replies come after this


class PendingReconfirm(BaseModel):
    sku_id: str
    quantity: int
    raised_at_turn: int  # retailer turn count when the reconfirmation was asked for
    question: str


class CallState(BaseModel):
    stage: str = "VERIFY"
    language: str
    identity_confirmed: bool = False
    unsure_count: int = 0
    cart: Cart = Field(default_factory=Cart)
    readback: Readback | None = None
    pending_reconfirm: PendingReconfirm | None = None
    user_turns: list[Turn] = Field(default_factory=list)
    last_agent_text: str = ""  # what the agent said in its previous turn (what a "yes" refers to)
    lang_streak: tuple[str | None, int] = (None, 0)
    order_id: str | None = None
    order_value_inr: str | None = None
    outcome: str | None = None
    flags: dict[str, bool] = Field(default_factory=dict)  # busy, complaint, declined, cross_sell_offered...
    confirm_refusals: int = 0  # unclear answers to the current read-back (F8 loop breaker)
    callback_at: str | None = None  # ISO time of the callback booked in this call
    # Pitch tracking (D3): what the retailer named, what the agent brought up itself, what was turned down.
    retailer_named: list[str] = Field(default_factory=list)
    pitched: list[str] = Field(default_factory=list)
    last_offered: list[str] = Field(default_factory=list)
    declined: list[str] = Field(default_factory=list)
    # A14 ledger: requests the retailer raised that the call must not end without (kind -> their words).
    open_requests: dict[str, str] = Field(default_factory=dict)

    @property
    def last_user_text(self) -> str:
        return self.user_turns[-1].text if self.user_turns else ""
