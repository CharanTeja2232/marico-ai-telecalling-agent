"""Deterministic business services. No LLM, no Pipecat.

Convention: functions take a SQLAlchemy Session and never commit; the caller owns
the transaction (one tool call = one transaction). The exceptions are
`sessions.update_state` and `oms.process_outbox`, which open their own
transactions because they must retry or hold per-row locks.
"""
