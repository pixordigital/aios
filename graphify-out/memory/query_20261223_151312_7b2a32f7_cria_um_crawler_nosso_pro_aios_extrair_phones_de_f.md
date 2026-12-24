---
type: "query"
date: "2026-12-23T15:13:12.222964+00:00"
question: "cria um crawler nosso pro aios extrair phones de fontes web bloqueadas"
contributor: "graphify"
outcome: "useful"
source_nodes: ["_get", "_get_browser", "_discover_candidates", "_apply_phone_validation"]
---

# Q: cria um crawler nosso pro aios extrair phones de fontes web bloqueadas

## Answer

Crawler v1 em br_enrich: _get retry com headers Chrome em 401/403/429; candidatos lp.{dominio email}; _get_browser Playwright graceful no-op (container sem browser). Domain-family acceptance: subdominio do dominio cadastral com marca+cidade = verificado (TECHNE lp virou phone 558394026980). Deploy 2b2f20d+fdb01a5; re-enrich 60/60; total 27/60 com phone validado. Grupo GP Cloudflare JS challenge segue bloqueado ate Chromium na imagem/worker.

## Outcome

- Signal: useful

## Source Nodes

- _get
- _get_browser
- _discover_candidates
- _apply_phone_validation