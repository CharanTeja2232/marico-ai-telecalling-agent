"""A mock distributor order-management system (OMS).

Behaves like a real one in the ways that matter for testing the outbox: it requires
an Idempotency-Key and returns the same reference for a repeated key, so retries can
never create duplicates. Failures can be scripted (e.g. two 503s, or a 422).

    mock = MockOms(script=[503, 503])   # fail twice, then accept
    app = create_app(mock)              # serve it over HTTP (FastAPI)
"""

from __future__ import annotations

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from salesagent.domain.oms import OmsResult


class MockOms:
    def __init__(self, script: list[int] | None = None):
        self.script = list(script or [])  # status codes to return before behaving normally
        self.accepted: dict[str, str] = {}  # idempotency key -> reference
        self.attempts = 0

    def handle(self, payload: dict, idempotency_key: str | None) -> tuple[int, dict]:
        self.attempts += 1
        if not idempotency_key:
            return 400, {"error": "Idempotency-Key header is required"}
        if self.script:
            code = self.script.pop(0)
            return code, {"error": f"scripted {code}"}
        if idempotency_key in self.accepted:
            return 200, {"reference": self.accepted[idempotency_key], "duplicate": True}
        if not payload.get("lines") or not payload.get("retailer_id"):
            return 422, {"error": "order needs a retailer and at least one line"}
        reference = f"OMS-{len(self.accepted) + 1:05d}"
        self.accepted[idempotency_key] = reference
        return 201, {"reference": reference}

    def submit(self, payload: dict, idempotency_key: str) -> OmsResult:
        """In-process client, for tests that don't need HTTP."""
        code, body = self.handle(payload, idempotency_key)
        return OmsResult(code, reference=body.get("reference"), error=body.get("error"))


def create_app(mock: MockOms | None = None) -> FastAPI:
    mock = mock or MockOms()
    app = FastAPI(title="Mock distributor OMS")
    app.state.mock = mock

    @app.post("/orders")
    async def receive_order(request: Request, idempotency_key: str | None = Header(default=None)):
        code, body = mock.handle(await request.json(), idempotency_key)
        return JSONResponse(body, status_code=code)

    return app
