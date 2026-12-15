"""Backend health: a wedged (invalid-transaction) session must recover via rollback."""

from aios.db.backends.sqlalchemy_backend import SQLAlchemyBackend


class _FakeSession:
    def __init__(self, fail_first: int):
        self.fail_first = fail_first
        self.calls = 0
        self.rollbacks = 0

    async def execute(self, stmt):
        self.calls += 1
        if self.calls <= self.fail_first:
            raise RuntimeError("Can't reconnect until invalid transaction is rolled back")
        return None

    async def rollback(self):
        self.rollbacks += 1


async def _fake_sess(self):
    return self._session


async def test_health_recovers_after_rollback(monkeypatch):
    fake = _FakeSession(fail_first=1)
    backend = SQLAlchemyBackend(session=fake)
    monkeypatch.setattr(SQLAlchemyBackend, "_sess", _fake_sess)
    assert await backend.health() is True
    assert fake.rollbacks == 1
    assert await backend.health() is True


async def test_health_stays_false_when_db_really_down(monkeypatch):
    fake = _FakeSession(fail_first=99)
    backend = SQLAlchemyBackend(session=fake)
    monkeypatch.setattr(SQLAlchemyBackend, "_sess", _fake_sess)
    assert await backend.health() is False
    assert fake.rollbacks == 1
