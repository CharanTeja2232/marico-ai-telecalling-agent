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
    usage: dict = field(default_factory=dict)  # prompt_tokens, completion_tokens, cached_tokens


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
                completion = self._client.chat.completions.create(**kwargs)
                msg = completion.choices[0].message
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
        u = completion.usage
        details = getattr(u, "prompt_tokens_details", None) if u else None
        usage = {"prompt_tokens": getattr(u, "prompt_tokens", 0) or 0,
                 "completion_tokens": getattr(u, "completion_tokens", 0) or 0,
                 "cached_tokens": getattr(details, "cached_tokens", 0) or 0} if u else {}
        return LLMResponse(text=(msg.content or "").strip(), tool_calls=calls, usage=usage)


class MeteredClient:
    """Counts calls and tokens of any LLMClient (for cost per call in the scenario harness)."""

    def __init__(self, inner: LLMClient):
        self.inner = inner
        self.calls = 0
        self.seconds = 0.0
        self.tokens = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}

    def complete(self, messages: list[dict], tools: list[dict] | None) -> LLMResponse:
        started = time.monotonic()
        resp = self.inner.complete(messages, tools)
        self.seconds += time.monotonic() - started
        self.calls += 1
        for k in self.tokens:
            self.tokens[k] += resp.usage.get(k, 0)
        return resp
