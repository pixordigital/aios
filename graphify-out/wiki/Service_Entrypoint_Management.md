# Service Entrypoint Management

> 5 nodes · cohesion 0.70

## Key Concepts

- **entrypoint.sh** (4 connections) — `deploy/entrypoint.sh`
- **entrypoint.sh script** (4 connections) — `deploy/entrypoint.sh`
- **alembic_locked()** (2 connections) — `deploy/entrypoint.sh`
- **wait_for_postgres()** (2 connections) — `deploy/entrypoint.sh`
- **wait_for_redis()** (2 connections) — `deploy/entrypoint.sh`

## Relationships

- No strong cross-community connections detected

## Source Files

- `deploy/entrypoint.sh`

## Audit Trail

- EXTRACTED: 7 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*