"""Operator-tunable startup knobs (worker concurrency, DB pool size).

Values are collected in the dashboard, stored in `platform_settings`, and read
by the container entrypoint before app/worker import the engine. A live process
cannot resize its ARQ semaphore or SQLAlchemy pool — the worker watcher
(aios/tasks/worker.py) exec-restarts the worker when `worker_max_jobs`
changes; pool knobs still apply on the next boot of each process.
"""

import logging

from sqlalchemy import select

from aios.config import settings
from aios.db.models import PlatformSetting

logger = logging.getLogger(__name__)

# key -> (min, max, env default, label)
RUNTIME_KNOBS: dict[str, tuple[int, int, int, str]] = {
    "worker_max_jobs": (
        1,
        64,
        settings.worker_max_jobs,
        "Jobs ARQ simultâneos por worker",
    ),
    "db_pool_size": (
        1,
        50,
        settings.db_pool_size,
        "Conexões por processo (pool)",
    ),
    "db_max_overflow": (
        0,
        50,
        settings.db_max_overflow,
        "Overflow do pool",
    ),
}


def validate_knob(key: str, raw) -> int:
    """Return a bounded int or raise ValueError with an operator-readable msg."""
    if key not in RUNTIME_KNOBS:
        raise ValueError(f"unknown runtime knob: {key}")
    low, high, _default, _label = RUNTIME_KNOBS[key]
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be an integer") from None
    if not low <= value <= high:
        raise ValueError(f"{key} must be between {low} and {high}")
    return value


async def get_saved_knobs(db) -> dict[str, int]:
    rows = (
        await db.execute(
            select(PlatformSetting).where(PlatformSetting.key.in_(list(RUNTIME_KNOBS)))
        )
    ).scalars().all()
    out: dict[str, int] = {}
    for row in rows:
        try:
            out[row.key] = validate_knob(row.key, row.value)
        except ValueError:
            logger.warning("platform_settings: ignoring invalid %s=%r", row.key, row.value)
    return out


def effective_knobs(saved: dict[str, int]) -> dict[str, int]:
    return {key: saved.get(key, spec[2]) for key, spec in RUNTIME_KNOBS.items()}


async def save_knobs(db, values: dict[str, int], updated_by: str = "") -> dict[str, int]:
    stored = await get_saved_knobs(db)
    for key, value in values.items():
        checked = validate_knob(key, value)
        row = await db.get(PlatformSetting, key)
        if row is None:
            row = PlatformSetting(key=key, value=str(checked), updated_by=updated_by)
            db.add(row)
        else:
            row.value = str(checked)
            row.updated_by = updated_by
        stored[key] = checked
    await db.commit()
    return stored
