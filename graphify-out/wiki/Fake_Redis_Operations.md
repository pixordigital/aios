# Fake Redis Operations

> 24 nodes · cohesion 0.08

## Key Concepts

- **_FakeRedis** (14 connections) — `tests/test_whatsapp_guard_shared.py`
- **_Pipe** (8 connections) — `tests/test_whatsapp_guard_shared.py`
- **shared()** (3 connections) — `tests/test_whatsapp_guard_shared.py`
- **.eval()** (3 connections) — `tests/test_whatsapp_guard_shared.py`
- **.pipeline()** (2 connections) — `tests/test_whatsapp_guard_shared.py`
- **count()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.get()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.__init__()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.sadd()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.set()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.sismember()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.srem()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.zadd()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.zcount()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.zremrangebyscore()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.execute()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.expire()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.__init__()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.sadd()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.set()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **.zadd()** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **fixture** (1 connections)
- **Only the surface the shared guard touches.** (1 connections) — `tests/test_whatsapp_guard_shared.py`
- **Mirror of the Lua body in aios/core/whatsapp_guard.py. Same check-then-add…** (1 connections) — `tests/test_whatsapp_guard_shared.py`

## Relationships

- [Community 156](Community_156.md) (3 shared connections)

## Source Files

- `tests/test_whatsapp_guard_shared.py`

## Audit Trail

- EXTRACTED: 26 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*