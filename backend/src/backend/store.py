"""In-memory stand-in for Postgres.

`DB.tx()` gives one store per request under a lock and rolls back every change if the
block raises, the same contract a DB transaction will give us later.
"""

import copy
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime

from backend.models import (
    Account,
    Correction,
    ExternalEvent,
    Journal,
    Order,
    Price,
    StatementVersion,
    Transfer,
    User,
)


@dataclass
class Store:
    users: dict[str, User] = field(default_factory=dict)
    accounts: dict[str, Account] = field(default_factory=dict)
    prices: list[Price] = field(default_factory=list)
    transfers: dict[str, Transfer] = field(default_factory=dict)
    orders: dict[str, Order] = field(default_factory=dict)
    events: dict[str, ExternalEvent] = field(default_factory=dict)
    event_keys: dict[tuple[str, str], str] = field(default_factory=dict)  # UNIQUE(source, external_id)
    journals: dict[str, Journal] = field(default_factory=dict)  # insertion-ordered, append-only
    statements: dict[str, StatementVersion] = field(default_factory=dict)
    corrections: dict[str, Correction] = field(default_factory=dict)
    sync_cursor: dict[str, datetime] = field(default_factory=dict)  # account_id -> last poll time
    counters: dict[str, int] = field(default_factory=dict)

    def next_id(self, prefix: str, start: int = 1) -> str:
        n = self.counters.get(prefix, start - 1) + 1
        self.counters[prefix] = n
        return f"{prefix}-{n}"

    def user_by_email(self, email: str) -> User | None:
        return next((u for u in self.users.values() if u.email == email), None)

    def account_for_user(self, user_id: str) -> Account | None:
        return next((a for a in self.accounts.values() if a.user_id == user_id), None)


class Database:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._store = Store()

    @contextmanager
    def tx(self) -> Iterator[Store]:
        with self._lock:
            snapshot = copy.deepcopy(self._store)
            try:
                yield self._store
            except BaseException:
                self._store = snapshot
                raise

    def replace(self, store: Store) -> None:
        with self._lock:
            self._store = store


DB = Database()
