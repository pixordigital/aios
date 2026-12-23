---
type: "query"
date: "2026-12-23T14:23:54.252581+00:00"
question: "databases able to have phones for remaining leads records without phone"
contributor: "graphify"
outcome: "useful"
source_nodes: ["_discover_candidates", "_wa_check"]
---

# Q: databases able to have phones for remaining leads records without phone

## Answer

Tested against 25 pending roots: OpenCNPJ = Receita mirror (zero gain, 4/4 identical). PJ parents by exact name: no validated phones. Own sites found via web (TECHNE lp.construtoratechne.com.br wa.me 558394026980; Grupo GP grupoguedespereira.com.br wa.me 5583988906056 covering GERAN/GGP/GGP YACHT/GUEDES PEREIRA) but both 403 to container httpx (WAF). Google Maps phone = cadastral (belonging evidence only). cnpj.ia.br/Oportunidados contatos_extras is only CNPJ-keyed non-Receita contacts base (Free 10 full/mo, Starter R9 2500 full) — untested, needs owner key. Casa dos Dados marginal. Apify needs token (absent). Cheapest validation for existing cadastrais remains Evolution wa-check after QR reconnect.

## Outcome

- Signal: useful

## Source Nodes

- _discover_candidates
- _wa_check