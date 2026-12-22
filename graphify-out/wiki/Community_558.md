# Community 558

> 12 nodes · cohesion 0.17

## Key Concepts

- **BackendRegistry** (9 connections) — `aios/db/backend.py`
- **init_backends()** (6 connections) — `aios/db/backend.py`
- **.active()** (3 connections) — `aios/db/backend.py`
- **.init()** (3 connections) — `aios/db/backend.py`
- **.check_failover()** (2 connections) — `aios/db/backend.py`
- **.is_failed_over()** (1 connections) — `aios/db/backend.py`
- **.close_all()** (1 connections) — `aios/db/backend.py`
- **.__init__()** (1 connections) — `aios/db/backend.py`
- **.summary()** (1 connections) — `aios/db/backend.py`
- **Initialize primary + optional replica backends. Call on startup.** (1 connections) — `aios/db/backend.py`
- **Holds primary + replica backends and handles failover.** (1 connections) — `aios/db/backend.py`
- **Check primary health. If primary down and replica exists, switch. Returns True…** (1 connections) — `aios/db/backend.py`

## Relationships

- [Community 382](Community_382.md) (3 shared connections)
- [Community 484](Community_484.md) (2 shared connections)
- [Community 495](Community_495.md) (1 shared connections)
- [Community 346](Community_346.md) (1 shared connections)
- [Community 279](Community_279.md) (1 shared connections)

## Source Files

- `aios/db/backend.py`

## Audit Trail

- EXTRACTED: 17 (89%)
- INFERRED: 2 (11%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*