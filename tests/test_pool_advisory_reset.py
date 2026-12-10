"""Pool reset must release session advisory locks (cron leader election).

Session locks survive COMMIT and return-to-pool; a failed explicit unlock
(or a process killed mid-tick) leaked the cron lock onto an idle pooled
backend — 3 deploy orphans on 2026-12-10, each needing a manual
pg_terminate_backend. The pool "reset" hook unlocks on every return.
"""

import inspect

import aios.db.engine as engine_mod


class _Cursor:
    def __init__(self, fail=False):
        self.fail = fail
        self.executed = []
        self.closed = False

    def execute(self, sql):
        if self.fail:
            raise RuntimeError("connection dead")
        self.executed.append(sql)

    def close(self):
        self.closed = True


class _Conn:
    def __init__(self, fail=False):
        self.cur = _Cursor(fail)

    def cursor(self):
        return self.cur


def test_release_session_locks_unlocks_all_and_closes_cursor():
    conn = _Conn()
    # Pool "reset" event passes (dbapi_conn, record, reset_expired).
    engine_mod._release_session_locks(conn, object(), True)
    assert conn.cur.executed == ["SELECT pg_advisory_unlock_all()"]
    assert conn.cur.closed


def test_release_session_locks_never_raises():
    # A dead connection on the return path must not break pool checkin;
    # pool_pre_ping discards it on next checkout instead.
    engine_mod._release_session_locks(_Conn(fail=True))


def test_reset_hook_registered_for_postgres_pool():
    src = inspect.getsource(engine_mod)
    assert 'listens_for(engine.sync_engine.pool, "reset")' in src
    assert "_release_session_locks" in src
