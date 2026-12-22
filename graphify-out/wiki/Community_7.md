# Community 7

> 14 nodes · cohesion 0.14

## Key Concepts

- **AgentTelemetry** (9 connections) — `aios/core/telemetry.py`
- **.flush_to_db()** (4 connections) — `aios/core/telemetry.py`
- **.record()** (3 connections) — `aios/core/telemetry.py`
- **.get_all_agents_summary()** (2 connections) — `aios/core/telemetry.py`
- **.get_metrics_for_agent()** (2 connections) — `aios/core/telemetry.py`
- **.get_org_summary()** (2 connections) — `aios/core/telemetry.py`
- **_current_hour()** (2 connections) — `aios/core/telemetry.py`
- **.__init__()** (1 connections) — `aios/core/telemetry.py`
- **Get per-agent summary for an org.** (1 connections) — `aios/core/telemetry.py`
- **Write accumulated metrics to DB.** (1 connections) — `aios/core/telemetry.py`
- **Track per-agent metrics in-memory, flush to DB periodically.** (1 connections) — `aios/core/telemetry.py`
- **Record a metric data point for an agent.** (1 connections) — `aios/core/telemetry.py`
- **Get recent metrics for an agent.** (1 connections) — `aios/core/telemetry.py`
- **Get aggregated metrics for an org.** (1 connections) — `aios/core/telemetry.py`

## Relationships

- [Community 658](Community_658.md) (3 shared connections)
- [Community 435](Community_435.md) (1 shared connections)
- [Community 70](Community_70.md) (1 shared connections)

## Source Files

- `aios/core/telemetry.py`

## Audit Trail

- EXTRACTED: 17 (94%)
- INFERRED: 1 (6%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*