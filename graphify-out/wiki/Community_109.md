# Community 109

> 21 nodes · cohesion 0.15

## Key Concepts

- **SQLAlchemyBackend** (57 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **._sess()** (21 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **TestArtifactOrgIsolation** (6 connections) — `tests/test_security.py`
- **.test_get_artifact_content_org_enforced()** (5 connections) — `tests/test_security.py`
- **.get()** (4 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **._apply_rls_if_needed()** (4 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **.commit()** (3 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **AsyncSession** (3 connections)
- **.delete()** (2 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **.flush()** (2 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **.health()** (2 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **.__init__()** (2 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **.refresh()** (2 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **.rollback()** (2 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **_db()** (2 connections) — `tests/test_crm_intelligence.py`
- **_fake_db_session()** (2 connections) — `tests/test_leads.py`
- **Any** (2 connections)
- **.add()** (1 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **.close()** (1 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **Delegates all calls to a dedicated AsyncSession. Works with SQLite (dev) and…** (1 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **Artifact reads must not leak across orgs.** (1 connections) — `tests/test_security.py`

## Relationships

- [Community 481](Community_481.md) (15 shared connections)
- [Community 1](Community_1.md) (7 shared connections)
- [Community 16](Community_16.md) (4 shared connections)
- [Community 9](Community_9.md) (4 shared connections)
- [Community 382](Community_382.md) (3 shared connections)
- [Community 478](Community_478.md) (2 shared connections)
- [Community 395](Community_395.md) (2 shared connections)
- [Community 238](Community_238.md) (2 shared connections)
- [Community 44](Community_44.md) (2 shared connections)
- [Community 658](Community_658.md) (2 shared connections)
- [Community 667](Community_667.md) (2 shared connections)
- [Community 42](Community_42.md) (2 shared connections)

## Source Files

- `aios/db/backends/sqlalchemy_backend.py`
- `tests/test_crm_intelligence.py`
- `tests/test_leads.py`
- `tests/test_security.py`

## Audit Trail

- EXTRACTED: 76 (81%)
- INFERRED: 18 (19%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*