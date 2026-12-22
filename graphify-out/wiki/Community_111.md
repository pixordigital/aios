# Community 111

> 31 nodes · cohesion 0.10

## Key Concepts

- **RagSearchTool** (17 connections) — `aios/tools/rag_search.py`
- **.run()** (12 connections) — `aios/tools/rag_search.py`
- **hybrid_search()** (9 connections) — `aios/core/rag.py`
- **fake_search()** (8 connections) — `tests/test_knowledge_access.py`
- **test_rag_search_honors_actor_resolved_scope_skips_db()** (8 connections) — `tests/test_knowledge_access.py`
- **test_rag_search_resolves_db_grants_best_effort()** (7 connections) — `tests/test_knowledge_access.py`
- **._resolve_actor_context()** (6 connections) — `aios/tools/rag_search.py`
- **test_rag_search_actor_resolved_user_only_still_resolves_scope()** (6 connections) — `tests/test_knowledge_access.py`
- **test_rag_search_db_grant_resolution_error_fails_closed()** (6 connections) — `tests/test_knowledge_access.py`
- **test_hybrid_search_no_legacy_memory_bypass_by_default()** (5 connections) — `tests/test_knowledge_access.py`
- **test_rag_search_tool_allows_injected_actor_scope()** (5 connections) — `tests/test_knowledge_access.py`
- **test_rag_search_tool_fails_closed_without_actor_context()** (5 connections) — `tests/test_knowledge_access.py`
- **test_rag_search_never_falls_back_to_an_arbitrary_org()** (5 connections) — `tests/test_tool_execution_and_guards.py`
- **test_hybrid_search_defaults_to_permissioned_knowledge()** (3 connections) — `tests/test_knowledge_access.py`
- **fake_grants()** (2 connections) — `tests/test_knowledge_access.py`
- **fake_search()** (1 connections) — `tests/test_knowledge_access.py`
- **should_not_run()** (1 connections) — `tests/test_knowledge_access.py`
- **fake_search()** (1 connections) — `tests/test_knowledge_access.py`
- **boom()** (1 connections) — `tests/test_knowledge_access.py`
- **fake_search()** (1 connections) — `tests/test_knowledge_access.py`
- **__aenter__()** (1 connections) — `tests/test_knowledge_access.py`
- **__aexit__()** (1 connections) — `tests/test_knowledge_access.py`
- **boom_grants()** (1 connections) — `tests/test_knowledge_access.py`
- **fake_search()** (1 connections) — `tests/test_knowledge_access.py`
- **fake_grants()** (1 connections) — `tests/test_knowledge_access.py`
- *... and 6 more nodes in this community*

## Relationships

- [Community 335](Community_335.md) (9 shared connections)
- [Hybrid Search](Hybrid_Search.md) (5 shared connections)
- [Community 195](Community_195.md) (3 shared connections)
- [Community 178](Community_178.md) (3 shared connections)
- [Community 226](Community_226.md) (1 shared connections)
- [Community 225](Community_225.md) (1 shared connections)
- [Community 16](Community_16.md) (1 shared connections)
- [Community 740](Community_740.md) (1 shared connections)
- [Community 1](Community_1.md) (1 shared connections)
- [Community 438](Community_438.md) (1 shared connections)
- [Community 128](Community_128.md) (1 shared connections)
- [Community 165](Community_165.md) (1 shared connections)

## Source Files

- `aios/core/rag.py`
- `aios/tools/rag_search.py`
- `tests/test_knowledge_access.py`
- `tests/test_tool_execution_and_guards.py`

## Audit Trail

- EXTRACTED: 42 (56%)
- INFERRED: 33 (44%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*