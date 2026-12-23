---
type: "query"
date: "2026-12-22T22:48:30.125509+00:00"
question: "backend db security implemented working"
contributor: "graphify"
outcome: "useful"
source_nodes: ["get_current_user", "verify_org_access_async", "SQLQueryTool", "apply_rls_org_context", "rls_scaffold_optional", "test_security.py", "test_security_api.py", "test_security_operations.py", "test_security_audit.py", "test_rls_context.py"]
---

# Q: backend db security implemented working

## Answer

Backend security: JWT/cookie auth, org scoping, governed response authority, SQL tool org-scope guard, webhook HMAC validation, secret encryption. DB security: optional Postgres RLS scaffold (AIOS_APPLY_RLS_SCAFFOLD=1), app-level org filters, RLS context wiring. Tests: 148 passed (test_security, test_security_api, test_security_operations, test_security_audit, test_rls_context, test_backend_health).

## Outcome

- Signal: useful

## Source Nodes

- get_current_user
- verify_org_access_async
- SQLQueryTool
- apply_rls_org_context
- rls_scaffold_optional
- test_security.py
- test_security_api.py
- test_security_operations.py
- test_security_audit.py
- test_rls_context.py
- test_backend_health.py