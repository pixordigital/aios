# Database Dependencies

> 6 nodes · cohesion 0.40

## Key Concepts

- **postgres** (3 connections) — `docker-compose.yml`
- **depends_on** (3 connections) — `docker-compose.yml`
- **redis** (3 connections) — `docker-compose.yml`
- **depends_on** (3 connections) — `docker-compose.yml`
- **condition** (1 connections) — `docker-compose.yml`
- **condition** (1 connections) — `docker-compose.yml`

## Relationships

- [Application Configuration](Application_Configuration.md) (1 shared connections)
- [Worker Configuration Management](Worker_Configuration_Management.md) (1 shared connections)

## Source Files

- `docker-compose.yml`

## Audit Trail

- EXTRACTED: 8 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*