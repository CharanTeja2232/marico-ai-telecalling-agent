"""Talk to the agent in a terminal, as a retailer (text mode, real LLM, development database).

    python -m salesagent.agent.cli R022                      # type replies; empty line or Ctrl-D ends
    python -m salesagent.agent.cli R023 --script my_call.txt # one retailer line per line of the file
    python -m salesagent.agent.cli R022 -v                   # also show tool calls and results

At the end it prints the outcome and, if an order was placed, the record sent to the
distributor's order system. Each run writes real rows (session, events, order, stock),
so reseed the development database for a clean slate.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import select

from salesagent.agent.confirmation import LLMMeaningJudge
from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import OpenAICompatibleClient
from salesagent.config import business_rules, settings
from salesagent.db import models as m
from salesagent.db.session import session_factory
from salesagent.domain.errors import DomainError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("retailer_id")
    ap.add_argument("--script", type=Path, help="retailer lines, one per line")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    cfg = settings()
    if cfg.sarvam_api_key is None:
        print("SARVAM_API_KEY is not set in .env", file=sys.stderr)
        return 2
    llm = OpenAICompatibleClient(api_key=cfg.sarvam_api_key.get_secret_value(), model=cfg.llm_model)
    factory = session_factory()
    try:
        conv = Conversation.start(factory, llm, LLMMeaningJudge(llm), business_rules(), retailer_id=args.retailer_id)
    except DomainError as e:
        print(f"Not calling {args.retailer_id}: {e.message}", file=sys.stderr)
        return 2

    shown = 0

    def show(says):
        nonlocal shown
        if args.verbose:
            with factory() as s:
                events = s.scalars(select(m.CallEvent).where(m.CallEvent.session_id == conv.session_id)
                                   .order_by(m.CallEvent.seq)).all()
            for e in events[shown:]:
                if e.type in ("tool", "stage", "language", "error"):
                    print(f"    [{e.type}] {json.dumps(e.payload, ensure_ascii=False)[:300]}")
            shown = len(events)
        for say in says:
            print(f"AGENT ({say.source}): {say.text}")

    show(conv.opening())
    lines = args.script.read_text().splitlines() if args.script else None
    while conv.state.stage != "ENDED":
        if lines is not None:
            if not lines:
                break
            text = lines.pop(0).strip()
            print(f"RETAILER: {text}")
        else:
            try:
                text = input("RETAILER: ").strip()
            except EOFError:
                break
        if not text:
            break
        show(conv.handle(text))

    print(f"\nOutcome: {conv.state.outcome or 'not ended'}; stage {conv.state.stage}; session {conv.session_id}")
    if conv.state.order_id:
        with factory() as s:
            print(json.dumps(s.scalar(select(m.Order.oms_payload).where(m.Order.order_id == conv.state.order_id)),
                             indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
