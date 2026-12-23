---
type: "query"
date: "2026-12-23T08:56:44.691440+00:00"
question: "revalidar todos os records do menu leads usando as skills e apis do ultimo commit"
contributor: "graphify"
outcome: "useful"
source_nodes: ["_revalidate_seed_leads", "br_enrich_leads_job", "pendingwork_archive"]
---

# Q: revalidar todos os records do menu leads usando as skills e apis do ultimo commit

## Answer

Pipeline completo em prod: (1) br_enrich_leads_job force=True enfileirado via docker exec para os 2 batches (construtoras-pb-20261222-2047: 40 deals, -2048: 20) — usa as skills do último commit (map_site/_crawl_site/_llm_extract_contacts/web_extract); worker host processou 12 chunks de 5, 60/60 enriched_at 2026-12-23; cobertura inalterada email=60 phone=20 site=20. (2) _revalidate_seed_leads estrita: checked=60, cleared/replaced=0 — 60/60 conformes. Contato: docker exec container app + redis arq; worker é processo host python3 -m aios.tasks.worker.

## Outcome

- Signal: useful

## Source Nodes

- _revalidate_seed_leads
- br_enrich_leads_job
- pendingwork_archive