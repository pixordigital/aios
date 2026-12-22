# Health Check Configuration

> 8 nodes · cohesion 0.46

## Key Concepts

- **healthcheck** (6 connections) — `docker-compose.yml`
- **healthcheck** (5 connections) — `docker-compose.yml`
- **healthcheck** (5 connections) — `docker-compose.yml`
- **interval** (3 connections) — `docker-compose.yml`
- **retries** (3 connections) — `docker-compose.yml`
- **test** (3 connections) — `docker-compose.yml`
- **timeout** (3 connections) — `docker-compose.yml`
- **start_period** (1 connections) — `docker-compose.yml`

## Relationships

- [Postgres Database Setup](Postgres_Database_Setup.md) (1 shared connections)
- [Redis Configuration](Redis_Configuration.md) (1 shared connections)
- [Worker Configuration Management](Worker_Configuration_Management.md) (1 shared connections)

## Source Files

- `docker-compose.yml`

## Audit Trail

- EXTRACTED: 16 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*