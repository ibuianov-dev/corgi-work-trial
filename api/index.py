"""Vercel entry point: every /api/* request is rewritten here (see /vercel.json).

The FastAPI app lives in backend/src/backend; its routes are already prefixed with /api,
so the original path reaches the right handler. Same origin as the frontend, so the
HttpOnly auth cookie is first-party and no CORS is needed.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "src"))

from backend.main import app  # noqa: E402

__all__ = ["app"]
