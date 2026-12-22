# Community 353

> 11 nodes · cohesion 0.18

## Key Concepts

- **health_ready()** (7 connections) — `aios/main.py`
- **health()** (4 connections) — `aios/main.py`
- **api_route** (4 connections)
- **_channels_health()** (3 connections) — `aios/main.py`
- **health_live()** (3 connections) — `aios/main.py`
- **service_worker()** (3 connections) — `aios/main.py`
- **Lightweight liveness — process is alive and responding.** (1 connections) — `aios/main.py`
- **Telegram poll liveness for readiness: ok | starting | down | unknown. A dead…** (1 connections) — `aios/main.py`
- **Readiness — DB, migrations and Redis are checked honestly. Redis falls back to…** (1 connections) — `aios/main.py`
- **Overall status. `ready` reflects DB + migrations, not a hardcoded True.** (1 connections) — `aios/main.py`
- **Service worker at root so it can control /dashboard/ scope.** (1 connections) — `aios/main.py`

## Relationships

- [Community 279](Community_279.md) (5 shared connections)
- [Community 14](Community_14.md) (3 shared connections)
- [Community 164](Community_164.md) (1 shared connections)

## Source Files

- `aios/main.py`

## Audit Trail

- EXTRACTED: 19 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*