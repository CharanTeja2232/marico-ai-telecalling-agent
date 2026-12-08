"""Business-rule failures as values the agent can act on."""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    """A rule refused an action. `code` is stable (the LLM and tests rely on it);
    `hints` carry what the agent needs to recover, e.g. available_units."""

    def __init__(self, code: str, message: str, **hints: Any):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.hints = hints

    def to_result(self) -> dict[str, Any]:
        return {"ok": False, "error": self.code, "message": self.message, **self.hints}
