# Community 195

> 29 nodes · cohesion 0.12

## Key Concepts

- **KnowledgeRecord** (53 connections) — `aios/governance/knowledge.py`
- **rag.py** (26 connections) — `aios/core/rag.py`
- **search_knowledge_records()** (23 connections) — `aios/core/rag.py`
- **_embed()** (22 connections) — `aios/core/memory.py`
- **store_knowledge_vectors()** (10 connections) — `aios/core/rag.py`
- **knowledge_citation()** (8 connections) — `aios/governance/knowledge.py`
- **_vector_candidates()** (7 connections) — `aios/core/rag.py`
- **test_rag_session_reuse.py** (6 connections) — `tests/test_rag_session_reuse.py`
- **_acl_conditions()** (5 connections) — `aios/core/rag.py`
- **knowledge_text_score()** (5 connections) — `aios/governance/knowledge.py`
- **test_resolve_granted_record_ids_reuses_supplied_db()** (5 connections) — `tests/test_rag_session_reuse.py`
- **_knowledge_hit()** (4 connections) — `aios/core/rag.py`
- **_bow_embed()** (3 connections) — `aios/core/memory.py`
- **_load_sentence_transformer()** (3 connections) — `aios/core/memory.py`
- **_vec_literal()** (3 connections) — `aios/core/rag.py`
- **test_search_knowledge_records_sql_acl_pushdown()** (3 connections) — `tests/test_knowledge_access.py`
- **test_search_knowledge_records_term_prefilter()** (3 connections) — `tests/test_knowledge_access.py`
- **datetime** (2 connections)
- **no_new_session()** (1 connections) — `tests/test_rag_session_reuse.py`
- **Try loading sentence-transformers. Returns None if not installed.** (1 connections) — `aios/core/memory.py`
- **Bag-of-ngrams embedding — no deps, captures semantic signal better than SHA256.…** (1 connections) — `aios/core/memory.py`
- **Get embedding vector for text. Uses sentence-transformers if available, else…** (1 connections) — `aios/core/memory.py`
- **Best-effort pgvector store; never changes governed ACL or ingest result.** (1 connections) — `aios/core/rag.py`
- **ANN candidates re-filtered through the same ACL as the lexical path.** (1 connections) — `aios/core/rag.py`
- **Permission-filtered search over KnowledgeRecords. KnowledgeRecord is source of…** (1 connections) — `aios/core/rag.py`
- *... and 4 more nodes in this community*

## Relationships

- [Community 335](Community_335.md) (21 shared connections)
- [Community 495](Community_495.md) (16 shared connections)
- [Community 219](Community_219.md) (9 shared connections)
- [Community 457](Community_457.md) (8 shared connections)
- [Community 165](Community_165.md) (7 shared connections)
- [Community 197](Community_197.md) (4 shared connections)
- [Community 200](Community_200.md) (4 shared connections)
- [Community 684](Community_684.md) (4 shared connections)
- [Community 16](Community_16.md) (3 shared connections)
- [Community 354](Community_354.md) (3 shared connections)
- [Community 9](Community_9.md) (3 shared connections)
- [Community 123](Community_123.md) (3 shared connections)

## Source Files

- `aios/core/memory.py`
- `aios/core/rag.py`
- `aios/governance/knowledge.py`
- `tests/test_knowledge_access.py`
- `tests/test_rag_session_reuse.py`

## Audit Trail

- EXTRACTED: 141 (91%)
- INFERRED: 14 (9%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*