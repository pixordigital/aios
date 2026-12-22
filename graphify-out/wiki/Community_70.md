# Community 70

> 38 nodes · cohesion 0.09

## Key Concepts

- **tracing.py** (39 connections) — `aios/core/tracing.py`
- **redact_pii()** (16 connections) — `aios/core/pii.py`
- **test_pii_redaction.py** (13 connections) — `tests/test_pii_redaction.py`
- **redact_pii_obj()** (10 connections) — `aios/core/pii.py`
- **emit_usage_event()** (9 connections) — `aios/core/tracing.py`
- **end_span()** (9 connections) — `aios/core/tracing.py`
- **TraceSpan** (7 connections) — `aios/core/tracing.py`
- **start_span()** (7 connections) — `aios/core/tracing.py`
- **_log_span_event()** (7 connections) — `aios/core/tracing.py`
- **_metric_upsert_stmt()** (6 connections) — `aios/core/tracing.py`
- **_persist_span()** (5 connections) — `aios/core/tracing.py`
- **flush_metrics()** (4 connections) — `aios/core/tracing.py`
- **_maybe_flush_metrics()** (4 connections) — `aios/core/tracing.py`
- **_maybe_otel_export()** (4 connections) — `aios/core/tracing.py`
- **new_trace_id()** (4 connections) — `aios/core/tracing.py`
- **test_no_catastrophic_backtracking()** (4 connections) — `tests/test_pii_redaction.py`
- **test_pii_is_redacted()** (4 connections) — `tests/test_pii_redaction.py`
- **test_non_pii_is_not_destroyed()** (3 connections) — `tests/test_pii_redaction.py`
- **test_metric_snapshot_logged_not_written()** (2 connections) — `tests/test_metrics_logging.py`
- **_leaks()** (2 connections) — `tests/test_pii_redaction.py`
- **test_empty_and_non_string()** (2 connections) — `tests/test_pii_redaction.py`
- **test_mixed_message_with_several_fields()** (2 connections) — `tests/test_pii_redaction.py`
- **test_redact_obj_recurses()** (2 connections) — `tests/test_pii_redaction.py`
- **get_trace()** (1 connections) — `aios/core/tracing.py`
- **reset_metrics()** (1 connections) — `aios/core/tracing.py`
- *... and 13 more nodes in this community*

## Relationships

- [Community 364](Community_364.md) (7 shared connections)
- [Community 658](Community_658.md) (6 shared connections)
- [Community 459](Community_459.md) (4 shared connections)
- [Community 226](Community_226.md) (4 shared connections)
- [Community 354](Community_354.md) (3 shared connections)
- [Community 290](Community_290.md) (3 shared connections)
- [Community 217](Community_217.md) (3 shared connections)
- [Community 497](Community_497.md) (2 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 49](Community_49.md) (2 shared connections)
- [Community 130](Community_130.md) (2 shared connections)
- [Community 176](Community_176.md) (2 shared connections)

## Source Files

- `aios/core/pii.py`
- `aios/core/tracing.py`
- `tests/test_metrics_logging.py`
- `tests/test_pii_redaction.py`

## Audit Trail

- EXTRACTED: 113 (98%)
- INFERRED: 2 (2%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*