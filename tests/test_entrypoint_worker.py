"""Single-container deploys must embed the ARQ worker in the entrypoint.

Prod 2026-12-10: recreated Dockerfile app had no worker service, so every
dispatched process_inbound job queued in Redis unconsumed and Telegram
replies stopped. The guard must fire for the gunicorn web command only
(the compose worker service runs the worker as its main command).
"""

import subprocess
from pathlib import Path

ENTRYPOINT = Path(__file__).resolve().parent.parent / "deploy" / "entrypoint.sh"


def test_entrypoint_is_valid_sh():
    r = subprocess.run(["sh", "-n", str(ENTRYPOINT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_entrypoint_embeds_worker_for_gunicorn_only():
    text = ENTRYPOINT.read_text()
    assert "python3 -m aios.tasks.worker &" in text
    assert '*gunicorn*)' in text
    assert "AIOS_EMBEDDED_WORKER" in text
    # Embedded launch must happen before the main command exec.
    assert text.index("aios.tasks.worker &") < text.index('exec "$@"')


def test_entrypoint_skips_postgres_wait_when_host_unresolvable():
    """External-DB deploys (Supabase bridge hostname) cannot resolve the
    compose service name from the app network; waiting 15 retries burned
    ~75s of every boot's healthcheck budget."""
    text = ENTRYPOINT.read_text()
    assert "getaddrinfo" in text
    assert "skipping wait (external DB)" in text
