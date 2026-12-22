# Community 176

> 24 nodes · cohesion 0.13

## Key Concepts

- **log_config.py** (17 connections) — `aios/core/log_config.py`
- **test_logging.py** (10 connections) — `tests/test_logging.py`
- **JSONFormatter** (5 connections) — `aios/core/log_config.py`
- **TextFormatter** (5 connections) — `aios/core/log_config.py`
- **_extra_fields()** (5 connections) — `aios/core/log_config.py`
- **contextvars** (5 connections)
- **_record()** (4 connections) — `tests/test_logging.py`
- **.format()** (4 connections) — `aios/core/log_config.py`
- **.format()** (4 connections) — `aios/core/log_config.py`
- **test_json_formatter_includes_ids_and_extras()** (4 connections) — `tests/test_logging.py`
- **test_text_formatter_shows_ids_and_extras()** (4 connections) — `tests/test_logging.py`
- **LogRecord** (4 connections)
- **TraceIDFilter** (3 connections) — `aios/core/log_config.py`
- **setup_logging()** (3 connections) — `aios/core/log_config.py`
- **.filter()** (3 connections) — `aios/core/log_config.py`
- **test_request_id_contextvar_default()** (1 connections) — `tests/test_logging.py`
- **LogRecord** (1 connections)
- **Logging configuration — JSON or text format with trace/request id injection.** (1 connections) — `aios/core/log_config.py`
- **Inject trace_id and request_id into every log record.** (1 connections) — `aios/core/log_config.py`
- **Non-standard fields passed through ``logger.info(..., extra={...})``.** (1 connections) — `aios/core/log_config.py`
- **Format log records as JSON lines for container ingestion.** (1 connections) — `aios/core/log_config.py`
- **Compact single-line text logs for local development.** (1 connections) — `aios/core/log_config.py`
- **Configure root logger based on settings.log_format/log_level. Call once at…** (1 connections) — `aios/core/log_config.py`
- **Structured logging fields used by the log viewer and container ingestion.** (1 connections) — `tests/test_logging.py`

## Relationships

- [Community 226](Community_226.md) (3 shared connections)
- [Community 279](Community_279.md) (2 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 217](Community_217.md) (2 shared connections)
- [Community 561](Community_561.md) (2 shared connections)
- [Community 70](Community_70.md) (2 shared connections)
- [Community 9](Community_9.md) (1 shared connections)
- [Community 20](Community_20.md) (1 shared connections)
- [Community 481](Community_481.md) (1 shared connections)
- [Community 230](Community_230.md) (1 shared connections)

## Source Files

- `aios/core/log_config.py`
- `tests/test_logging.py`

## Audit Trail

- EXTRACTED: 51 (96%)
- INFERRED: 2 (4%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*