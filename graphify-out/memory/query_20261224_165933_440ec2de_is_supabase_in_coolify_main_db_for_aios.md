---
type: "query"
date: "2026-12-24T16:59:33.042242+00:00"
question: "is supabase in coolify main DB for AIOS"
contributor: "graphify"
outcome: "useful"
source_nodes: ["DatabaseBackend", "cutover_supabase_main_db"]
---

# Q: is supabase in coolify main DB for AIOS

## Answer

Yes live: app i8piow (610c399) AIOS_DATABASE_URL=postgres@aios-supabase-db-8778:5432/aios via socat to supabase-db-x7cec; supabase aios schema 121 tables 3 orgs alembic mb6a7b8c9d0e1 health db ok; standalone postgres has no aios db, evolution only

## Outcome

- Signal: useful

## Source Nodes

- DatabaseBackend
- cutover_supabase_main_db