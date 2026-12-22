"""Provisionamento managed: dry-run não toca no DB; slug pixor/plano inválido rejeita."""
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "provision_managed_org.py"


def _run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, timeout=60,
    )


def test_dry_run_nao_aplica():
    r = _run("--slug", "essanto", "--name", "ESSANTO", "--plan", "starter")
    assert r.returncode == 0
    assert "DRY_RUN" in r.stdout
    assert "byok=none" in r.stdout


def test_slug_pixor_rejeitado():
    r = _run("--slug", "pixor", "--name", "Pixor", "--plan", "pro")
    assert r.returncode == 2
    assert "slug_reserved" in r.stdout


def test_plano_unlimited_rejeitado():
    r = _run("--slug", "cliente-x", "--name", "X", "--plan", "unlimited")
    assert r.returncode == 2
    assert "invalid_plan" in r.stdout
