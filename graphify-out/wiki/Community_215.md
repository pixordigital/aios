# Community 215

> 21 nodes · cohesion 0.17

## Key Concepts

- **test_icm_checkpoint.py** (15 connections) — `tests/test_icm_checkpoint.py`
- **bind_approval()** (9 connections) — `aios/icm/checkpoint.py`
- **record_stage_attempt()** (8 connections) — `aios/icm/checkpoint.py`
- **checkpoint.py** (8 connections) — `aios/icm/checkpoint.py`
- **invalidate_dependents()** (6 connections) — `aios/icm/checkpoint.py`
- **record_run_metrics()** (5 connections) — `aios/icm/checkpoint.py`
- **load_stage_attempts()** (4 connections) — `aios/icm/checkpoint.py`
- **Any** (4 connections)
- **test_bind_approval_rejects_artifact_version_mismatch()** (3 connections) — `tests/test_icm_checkpoint.py`
- **test_bind_approval_binds_to_artifact_version()** (2 connections) — `tests/test_icm_checkpoint.py`
- **test_bind_approval_records_fingerprint()** (2 connections) — `tests/test_icm_checkpoint.py`
- **test_invalidate_dependents_transitive()** (2 connections) — `tests/test_icm_checkpoint.py`
- **test_load_stage_attempts_reads_nested_dict()** (2 connections) — `tests/test_icm_checkpoint.py`
- **test_record_run_metrics_merges_values()** (2 connections) — `tests/test_icm_checkpoint.py`
- **test_record_stage_attempt_allows_new_fingerprint()** (2 connections) — `tests/test_icm_checkpoint.py`
- **test_record_stage_attempt_is_idempotent_for_same_fingerprint()** (2 connections) — `tests/test_icm_checkpoint.py`
- **Idempotent checkpoint helpers for ICM-X stage attempts. Stage attempts are…** (1 connections) — `aios/icm/checkpoint.py`
- **Record an attempt only once per (node, manifest fingerprint). Re-running the…** (1 connections) — `aios/icm/checkpoint.py`
- **Bind an approval decision to the exact artifact/manifest version. Fail closed:…** (1 connections) — `aios/icm/checkpoint.py`
- **Return all stages that must rerun when ``changed_stage_id`` changes.…** (1 connections) — `aios/icm/checkpoint.py`
- **Merge per-run ICM-X metrics (cost, latency, tokens, outcomes).** (1 connections) — `aios/icm/checkpoint.py`

## Relationships

- [Community 412](Community_412.md) (6 shared connections)
- [Community 71](Community_71.md) (2 shared connections)
- [Community 382](Community_382.md) (1 shared connections)

## Source Files

- `aios/icm/checkpoint.py`
- `tests/test_icm_checkpoint.py`

## Audit Trail

- EXTRACTED: 45 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*