# Community 270

> 22 nodes · cohesion 0.15

## Key Concepts

- **service.py** (11 connections) — `aios/core/whatsapp/service.py`
- **dashboard_data.py** (10 connections) — `aios/core/whatsapp/anti_ban/dashboard_data.py`
- **anti_ban/__init__.py** (9 connections) — `aios/core/whatsapp/anti_ban/__init__.py`
- **human_delay()** (7 connections) — `aios/core/whatsapp/anti_ban/human_simulator.py`
- **risk_score()** (6 connections) — `aios/core/whatsapp/anti_ban/ban_detector.py`
- **ban_detector.py** (6 connections) — `aios/core/whatsapp/anti_ban/ban_detector.py`
- **human_simulator.py** (6 connections) — `aios/core/whatsapp/anti_ban/human_simulator.py`
- **daily_limit()** (5 connections) — `aios/core/whatsapp/anti_ban/connection_warmer.py`
- **connection_warmer.py** (5 connections) — `aios/core/whatsapp/anti_ban/connection_warmer.py`
- **soak.py** (5 connections) — `deploy/chaos/soak.py`
- **random** (5 connections)
- **health_monitor.py** (4 connections) — `aios/core/whatsapp/anti_ban/health_monitor.py`
- **is_allowed()** (3 connections) — `aios/core/whatsapp/anti_ban/connection_warmer.py`
- **org_report()** (3 connections) — `aios/core/whatsapp/anti_ban/dashboard_data.py`
- **should_quarantine()** (2 connections) — `aios/core/whatsapp/anti_ban/ban_detector.py`
- **typing_duration()** (2 connections) — `aios/core/whatsapp/anti_ban/human_simulator.py`
- **soak()** (2 connections) — `deploy/chaos/soak.py`
- **Warmup conservador por instância: 5→10→20→40→80→150→300 msgs/dia por semana.** (1 connections) — `aios/core/whatsapp/anti_ban/connection_warmer.py`
- **Per-instance ban-risk report for the dashboard.** (1 connections) — `aios/core/whatsapp/anti_ban/dashboard_data.py`
- **Worst-case rollup across instances — what the page header shows.** (1 connections) — `aios/core/whatsapp/anti_ban/dashboard_data.py`
- **Delay log-normal simulando humano: score alto = mais rápido.** (1 connections) — `aios/core/whatsapp/anti_ban/human_simulator.py`
- **k6 / chaos stub: baseline 100 inst, 10k msg/min** (1 connections) — `deploy/chaos/soak.py`

## Relationships

- [Community 217](Community_217.md) (5 shared connections)
- [Community 327](Community_327.md) (4 shared connections)
- [Community 163](Community_163.md) (4 shared connections)
- [Community 483](Community_483.md) (3 shared connections)
- [Community 561](Community_561.md) (3 shared connections)
- [Community 226](Community_226.md) (3 shared connections)
- [Community 445](Community_445.md) (2 shared connections)
- [Community 360](Community_360.md) (1 shared connections)
- [Community 550](Community_550.md) (1 shared connections)
- [Community 90](Community_90.md) (1 shared connections)
- [Community 24](Community_24.md) (1 shared connections)

## Source Files

- `aios/core/whatsapp/anti_ban/__init__.py`
- `aios/core/whatsapp/anti_ban/ban_detector.py`
- `aios/core/whatsapp/anti_ban/connection_warmer.py`
- `aios/core/whatsapp/anti_ban/dashboard_data.py`
- `aios/core/whatsapp/anti_ban/health_monitor.py`
- `aios/core/whatsapp/anti_ban/human_simulator.py`
- `aios/core/whatsapp/service.py`
- `deploy/chaos/soak.py`

## Audit Trail

- EXTRACTED: 62 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*