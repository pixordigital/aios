# Privacy Testing

> 28 nodes · cohesion 0.07

## Key Concepts

- **test_privacy_dsar_scaffold.py** (6 connections) — `tests/test_privacy_dsar_scaffold.py`
- **TestConsentLawfulBasisScaffold** (4 connections) — `tests/test_privacy_dsar_scaffold.py`
- **TestDSARErasureScaffold** (4 connections) — `tests/test_privacy_dsar_scaffold.py`
- **TestDSARExportScaffold** (4 connections) — `tests/test_privacy_dsar_scaffold.py`
- **TestRetentionScaffold** (3 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_consent_receipt_model_exists()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_evaluate_processing_enforced_at_data_boundaries()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_processing_activity_approval_requires_human_review()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_erasure_covers_derived_data()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_erasure_respects_legal_hold()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_subject_scoped_erasure_or_anonymization_exists()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_export_excludes_secrets_and_credentials()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_export_manifest_includes_scope_and_truncation()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_subject_scoped_export_endpoint_exists()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_retention_policy_defined_per_category()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **.test_retention_purge_job_dry_run()** (2 connections) — `tests/test_privacy_dsar_scaffold.py`
- **DSAR/privacy scaffold tests. Status: scaffold only. These mark expected…** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: subject-scoped export, not only org-wide GET /api/org/export.** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: manifest has systems checked, UTC timestamp, truncation/redaction,…** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: tokens/secrets/hashed credentials never exported in plaintext.** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: subject-level DSAR erasure/anonymization; org-wide delete is not…** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: legal hold blocks deletion and records reason/evidence.** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: messages, CRM, transcripts, docs, RAG chunks, embeddings, caches,…** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: approved retention schedule per PII category.** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- **Expected: dry-run report before any purge; tenant-scoped, audited.** (1 connections) — `tests/test_privacy_dsar_scaffold.py`
- *... and 3 more nodes in this community*

## Relationships

- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `tests/test_privacy_dsar_scaffold.py`

## Audit Trail

- EXTRACTED: 28 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*