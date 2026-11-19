"""Idempotency keys for money-moving requests (Stripe-style).

The client sends `Idempotency-Key: <uuid>` once per user action and reuses it on retries.
Inside the request's transaction, after the account lock is taken:

  - new key            → run the operation, store (key, request hash, response) with it
  - same key + request → return the stored response; nothing runs twice
  - same key, other request → 422, the key was reused for something else

A concurrent duplicate waits on the account lock, then finds the stored row and replays it.
Failed requests roll back with their key, so a retry after an error simply runs again.
"""

import hashlib
import json
from collections.abc import Callable, Sequence
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.clock import now
from backend.errors import ApiError
from backend.models import IdempotencyKey
from backend.store import Store

REPLAY_HEADER = "Idempotent-Replayed"


def require_key(key: str | None) -> str:
    if not key or not (8 <= len(key) <= 64):
        raise ApiError(
            400, "idempotency_key_required", "Send an Idempotency-Key header (8–64 chars) with this request."
        )
    return key


def _hash(endpoint: str, body: Any) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{endpoint}\n{canonical}".encode()).hexdigest()


def _dump(result: BaseModel | Sequence[BaseModel]) -> Any:
    if not isinstance(result, BaseModel):
        return [r.model_dump(mode="json", by_alias=True) for r in result]
    return result.model_dump(mode="json", by_alias=True)


def run_once(
    s: Store,
    *,
    user_id: str,
    key: str,
    endpoint: str,
    body: Any,
    operation: Callable[[], BaseModel | Sequence[BaseModel]],
    status_code: int = 200,
) -> JSONResponse:
    """Call inside the request transaction, after taking the account lock."""
    request_hash = _hash(endpoint, body)
    stored = s.session.get(IdempotencyKey, (user_id, key))
    if stored is not None:
        if stored.request_hash != request_hash:
            raise ApiError(
                422, "idempotency_key_reused", "This Idempotency-Key was already used for a different request."
            )
        return JSONResponse(stored.response, status_code=stored.status_code, headers={REPLAY_HEADER: "true"})

    response = _dump(operation())
    s.add(IdempotencyKey(user_id, key, endpoint, request_hash, status_code, response, now()))
    return JSONResponse(response, status_code=status_code)
