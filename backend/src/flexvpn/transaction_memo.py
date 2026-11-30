"""Repeated reads inside one read-only screen transaction, answered once (Issue #102).

Only a session inside `display_reads()` reuses values: a customer screen that assembles
several parts (Home reads the brand, texts and the customer check several times) opens one.
Everywhere else, including every financial, provider or admin path, each call reads again.

Within the scope a value is reused only in the same transaction and only until that session
flushes or rolls back (a savepoint included): a write, a commit or a rollback always reads
again. Nothing is shared between sessions, transactions or processes, so the next screen sees
a committed change (a new setting, a block) exactly as before.
"""

from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session, SessionTransaction

_STORE = "flexvpn.transaction_memo"
_SCOPE = "flexvpn.transaction_memo.scope"
_MISSING = object()


class _Memo:
    __slots__ = ("transaction", "values")

    def __init__(self, transaction: SessionTransaction) -> None:
        self.transaction = transaction
        self.values: dict[Hashable, Any] = {}


def _forget(session: Session, *_args: Any) -> None:
    session.info.pop(_STORE, None)


for _name in ("after_flush", "after_soft_rollback", "after_commit", "after_rollback"):
    event.listen(Session, _name, _forget)


@contextmanager
def display_reads(session: Session) -> Iterator[Session]:
    """Mark `session` as assembling one read-only customer screen (see the module docstring)."""
    outer = session.info.get(_SCOPE, False)
    session.info[_SCOPE] = True
    try:
        yield session
    finally:
        session.info[_SCOPE] = outer
        if not outer:
            session.info.pop(_STORE, None)


def memo[T](session: Session, key: Hashable, load: Callable[[], T]) -> T:
    """`load()` once per transaction for `key` inside `display_reads`, else every time."""
    if not session.info.get(_SCOPE):
        return load()
    store = session.info.get(_STORE)
    transaction = session.get_transaction()
    if store is not None and transaction is not None and store.transaction is transaction:
        value = store.values.get(key, _MISSING)
        if value is not _MISSING:
            return value  # type: ignore[no-any-return]
    value = load()
    transaction = session.get_transaction()  # load() may have begun it
    if transaction is None:
        return value
    store = session.info.get(_STORE)
    if store is None or store.transaction is not transaction:
        store = session.info[_STORE] = _Memo(transaction)
    store.values[key] = value
    return value
