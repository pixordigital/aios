# Docker Compose Configuration

> 12 nodes · cohesion 0.17

## Key Concepts

- **volumes** (5 connections) — `docker-compose.yml`
- **aios** (4 connections) — `docker-compose.suite.yml`
- **docker-compose.yml** (4 connections) — `docker-compose.yml`
- **docker-compose.suite.yml** (2 connections) — `docker-compose.suite.yml`
- **services** (2 connections) — `docker-compose.suite.yml`
- **build** (1 connections) — `docker-compose.suite.yml`
- **env_file** (1 connections) — `docker-compose.suite.yml`
- **ports** (1 connections) — `docker-compose.suite.yml`
- **postgres-data** (1 connections) — `docker-compose.yml`
- **redis-data** (1 connections) — `docker-compose.yml`
- **seaweedfs-data** (1 connections) — `docker-compose.yml`
- **vault-data** (1 connections) — `docker-compose.yml`

## Relationships

- [Network Configuration](Network_Configuration.md) (1 shared connections)
- [Service Configuration Management](Service_Configuration_Management.md) (1 shared connections)

## Source Files

- `docker-compose.suite.yml`
- `docker-compose.yml`

## Audit Trail

- EXTRACTED: 12 (92%)
- INFERRED: 1 (8%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*