"""LLM adapter: one small interface, so tests use a scripted fake and the provider can change.

`OpenAICompatibleClient` talks to Sarvam's OpenAI-compatible chat API (ADR-003):
`sarvam-105b-conversations` is served on /v1, other Sarvam models on /v2.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Protocol

import openai


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMClient(Protocol):
    def complete(self, messages: list[dict], tools: list[dict] | None) -> LLMResponse: ...


class OpenAICompatibleClient:
    def __init__(self, *, api_key: str, model: str, base_url: str | None = None, timeout: float = 30.0,
                 max_retries: int = 3):
        version = "v1" if model == "sarvam-105b-conversations" else "v2"
        self.model = model
        self._client = openai.OpenAI(api_key=api_key, base_url=base_url or f"https://api.sarvam.ai/{version}",
                                     default_headers={"api-subscription-key": api_key}, timeout=timeout,
                                     max_retries=0)
        self._retries = max_retries

    def complete(self, messages: list[dict], tools: list[dict] | None) -> LLMResponse:
        kwargs = {"model": self.model, "messages": messages}
        if tools:
            kwargs["tools"] = tools
        for attempt in range(self._retries + 1):
            try:
                msg = self._client.chat.completions.create(**kwargs).choices[0].message
                break
            except (openai.RateLimitError, openai.APIConnectionError, openai.APITimeoutError,
                    openai.InternalServerError):
                if attempt == self._retries:
                    raise
                time.sleep(2 * 2 ** attempt)  # Phase 0 saw 429s; back off 2, 4, 8 s
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_json": tc.function.arguments}
            calls.append(ToolCall(tc.id, tc.function.name, args if isinstance(args, dict) else {}))
        return LLMResponse(text=(msg.content or "").strip(), tool_calls=calls)
