---
type: "query"
date: "2026-12-23T12:52:00.538931+00:00"
question: "achar e validar telefones dos records SPE sem phone (screenshot) lista inteira e novas prospeccoes"
contributor: "graphify"
outcome: "useful"
source_nodes: ["_discover_candidates", "_fetch_receita", "br_enrich_leads_job"]
---

# Q: achar e validar telefones dos records SPE sem phone (screenshot) lista inteira e novas prospeccoes

## Answer

Causa raiz nao era falta de numero: 40/40 deals sem phone ja tinham phone cadastral Receita no banco. Discovery falhava porque BrasilAPI retorna email_receita vazio e discovery nunca tentava o dominio do email cadastral. Fix d0a9650: fallback norm->empresa cache->BrContato receita + freemail fora + deadline 25s. Deploy + re-enrich 60/60: phones validados 20->25; screenshot H-STATION e LA VIE resolvidos via site pai. Restantes: dominios mortos/mismatch pai/sem dominio — validacao depende do wa-check (Evolution aios-main connecting, QR owner pendente).

## Outcome

- Signal: useful

## Source Nodes

- _discover_candidates
- _fetch_receita
- br_enrich_leads_job