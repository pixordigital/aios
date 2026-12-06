"""Print shell exports for the saved runtime knobs, for deploy/entrypoint.sh.

Stands alone on purpose: importing the app (or platform_settings, which pulls
the DB engine) would build the pool before this file has set the env it reads.
Silent no-op when the table/DSN is unavailable — env defaults stay in charge.
"""

import asyncio
import os
import sqlite3
import sys

# key -> (min, max). Kept in sync with aios/core/platform_settings.py; this
# module must not import it (see docstring).
BOUNDS = {
    "worker_max_jobs": (1, 64),
    "db_pool_size": (1, 50),
    "db_max_overflow": (0, 50),
}
TARGET_KEYS = tuple(BOUNDS)


def _dsn() -> str:
    return os.getenv("AIOS_DATABASE_URL") or os.getenv("DATABASE_URL") or ""


async def _read_postgres(dsn: str) -> dict[str, str]:
    import asyncpg
    from urllib.parse import parse_qs, urlsplit, urlunsplit

    url = dsn.replace("postgresql+asyncpg://", "postgresql://", 1).replace(
        "postgres://", "postgresql://", 1
    )
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    kwargs = {"server_settings": {"search_path": "aios, public, extensions"}}
    if ":6543" in url:  # Supavisor transaction pooler: no prepared statements
        kwargs["statement_cache_size"] = 0
    if query.get("sslmode", [""])[0] in ("require", "verify-ca", "verify-full"):
        kwargs["ssl"] = True
    conn = await asyncpg.connect(url, **kwargs)
    try:
        rows = await conn.fetch(
            "SELECT key, value FROM platform_settings WHERE key = ANY($1::text[])",
            list(TARGET_KEYS),
        )
    finally:
        await conn.close()
    return {row["key"]: row["value"] for row in rows}


def _read_sqlite(url: str) -> dict[str, str]:
    path = url.split("///", 1)[-1] if "///" in url else url.split(":", 1)[-1]
    if not path or path == ":memory:" or not os.path.exists(path):
        return {}
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute(
            f"SELECT key, value FROM platform_settings WHERE key IN ({','.join('?' * len(TARGET_KEYS))})",
            TARGET_KEYS,
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {key: value for key, value in rows}


def main() -> int:
    dsn = _dsn()
    if not dsn:
        return 0
    try:
        if dsn.startswith("sqlite"):
            rows = _read_sqlite(dsn)
        else:
            rows = asyncio.run(_read_postgres(dsn))
    except Exception as exc:  # DB down / table missing: env defaults are fine
        print(f"[platform_env] skipped: {exc}", file=sys.stderr)
        return 0

    for key in TARGET_KEYS:
        if key not in rows:
            continue
        try:
            value = int(str(rows[key]).strip())
        except (TypeError, ValueError):
            continue
        low, high = BOUNDS[key]
        if not low <= value <= high:
            continue
        print(f"export AIOS_{key.upper()}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
