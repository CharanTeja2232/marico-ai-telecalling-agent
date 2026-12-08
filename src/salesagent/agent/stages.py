"""Which tools each stage allows (build-plan §5). The stage decides what the LLM can *do*;
prompts.py decides what it can *see*."""

from __future__ import annotations

GLOBAL_TOOLS = ["schedule_callback", "log_case", "set_do_not_call", "set_language", "end_call"]
STAGE_TOOLS = {
    "VERIFY": ["confirm_identity"],
    "ORDER": ["set_cart_item", "check_item", "request_readback"],
    # request_readback here so an interrupted read-back can be repeated (Phase 0 L1)
    "CONFIRM": ["confirm_order", "set_cart_item", "check_item", "request_readback"],
    "CLOSE": [],
    "ENDED": [],
}


def allowed_tools(stage: str) -> list[str]:
    if stage == "ENDED":
        return []
    return STAGE_TOOLS[stage] + GLOBAL_TOOLS
