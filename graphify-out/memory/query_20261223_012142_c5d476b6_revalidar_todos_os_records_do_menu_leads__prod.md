---
type: "query"
date: "2026-12-23T01:21:42.314706+00:00"
question: "revalidar todos os records do menu Leads (prod)"
contributor: "graphify"
outcome: "useful"
source_nodes: ["_revalidate_seed_leads", "pendingwork_archive"]
---

# Q: revalidar todos os records do menu Leads (prod)

## Answer

Rodado _revalidate_seed_leads via docker exec no container prod (i8piowvqwswdbp4ee6xddqre-20261222T203242): checked=60, emails/phones/websites cleared=0, replaced=0 — 60/60 records conformes. Estado final: 60 deals source=lead_finder, 60 com email, 20 com phone validado, 20 com website verificado (40 raizes sem contato validado). Entry em pendingwork-archive.md 2026-12-23.

## Outcome

- Signal: useful

## Source Nodes

- _revalidate_seed_leads
- pendingwork_archive