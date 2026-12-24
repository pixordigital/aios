"""Cutover guard: expected head tracks code head unless explicitly pinned.

Regression: DEFAULT_HEAD was hardcoded to a stale revision (e1f2a3b4c5d6),
so the guard failed against any newer single head even when the DB was at
head. Default must follow code_head(); a pin still fails closed on mismatch.
No live DB: read_db/socket are stubbed.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "cutover_supabase_main_db", ROOT / "scripts" / "cutover_supabase_main_db.py"
)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod  # dataclasses resolve cls.__module__ via sys.modules
spec.loader.exec_module(mod)

FAKE_DSN = "postgresql+asyncpg://postgres:pw-secret@aios-supabase-db-8778:5432/aios"
NEW_HEAD = "brandnewhead1"  # deliberately != any historical hardcoded head


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _stub_live(monkeypatch, db_version):
    monkeypatch.setenv("AIOS_SUPABASE_DATABASE_URL", FAKE_DSN)
    monkeypatch.delenv("AIOS_CUTOVER_EXPECTED_HEAD", raising=False)
    monkeypatch.setattr(mod, "code_head", lambda: NEW_HEAD)
    monkeypatch.setattr(mod.socket, "create_connection", lambda *a, **k: _Conn())

    async def fake_read_db(dsn, schema, secrets):
        return {
            "usage": True,
            "create": True,
            "vector": True,
            "versions": {"alembic_version_aios": db_version},
        }

    monkeypatch.setattr(mod, "read_db", fake_read_db)


def test_evaluate_versions_head_and_pre():
    assert (
        mod.evaluate_versions({"alembic_version_aios": NEW_HEAD}, "pre000000000", NEW_HEAD, [])
        == "head"
    )
    assert (
        mod.evaluate_versions({"alembic_version_aios": "pre000000000"}, "pre000000000", NEW_HEAD, [])
        == "pre"
    )


def test_evaluate_versions_stale_legacy_at_head_fails():
    with pytest.raises(mod.GuardFailure):
        mod.evaluate_versions(
            {"alembic_version_aios": NEW_HEAD, "alembic_version": "pre000000000"},
            "pre000000000",
            NEW_HEAD,
            [],
        )


def test_main_defaults_to_code_head(monkeypatch, capsys):
    _stub_live(monkeypatch, NEW_HEAD)
    monkeypatch.setattr(sys, "argv", ["cutover_supabase_main_db.py"])
    assert mod.main() == 0
    out = capsys.readouterr().out
    assert f"code head: {NEW_HEAD}" in out
    assert "already at head" in out
    assert "pw-secret" not in out


def test_main_pinned_head_mismatch_fails_closed(monkeypatch, capsys):
    _stub_live(monkeypatch, NEW_HEAD)
    monkeypatch.setattr(
        sys, "argv", ["cutover_supabase_main_db.py", "--expected-head", "e1f2a3b4c5d6"]
    )
    assert mod.main() == 1
    assert "pw-secret" not in capsys.readouterr().err


def test_parse_dsn_redacted_hides_password():
    assert "pw-secret" not in mod.parse_dsn(FAKE_DSN).redacted()
