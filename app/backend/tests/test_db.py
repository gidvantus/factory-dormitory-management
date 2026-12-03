"""Выдача сессии на запрос: `get_db` закрывает её всегда."""

from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session

from app import db as db_module


class FakeSession:
    """Сессия-пустышка: проверяется только закрытие, база не нужна."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def use_fake_session(monkeypatch: pytest.MonkeyPatch) -> FakeSession:
    session = FakeSession()
    monkeypatch.setattr(db_module, "SessionLocal", lambda: session)
    return session


def test_get_db_yields_session_and_closes_it_after_the_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = use_fake_session(monkeypatch)

    dependency: Iterator[Session] = db_module.get_db()  # type: ignore[assignment]
    assert next(dependency) is session
    assert session.closed is False

    with pytest.raises(StopIteration):
        next(dependency)
    assert session.closed is True


def test_get_db_closes_session_when_the_request_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = use_fake_session(monkeypatch)
    dependency = db_module.get_db()
    next(dependency)

    with pytest.raises(RuntimeError, match="обработчик упал"):
        dependency.throw(RuntimeError("обработчик упал"))
    assert session.closed is True
