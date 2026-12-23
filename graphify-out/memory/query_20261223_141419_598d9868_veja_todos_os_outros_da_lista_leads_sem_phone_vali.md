---
type: "query"
date: "2026-12-23T14:14:19.488343+00:00"
question: "veja todos os outros da lista leads sem phone validado"
contributor: "graphify"
outcome: "useful"
source_nodes: ["_discover_website_page", "_apply_phone_validation", "_pick_disc_email", "br_enrich_leads_job"]
---

# Q: veja todos os outros da lista leads sem phone validado

## Answer

35 pendentes diagnosticados por raiz: 24 DEAD (dominio email morto/freemail), 3 REACH_NO_MATCH (DUO/Wanderley, PORTAL/manairashopping), 1 PARENT_SITE (EMBRACO). Fixes: d46ea62 site pai aceito com phone cadastral na pagina (phone_match+extra_verified, enrich+seed); 627c91c _pick_disc_email corporativo entre varios Receita. EMBRACO validado (5583993395872). Final: 26/60 com phone validado, 34 pendentes todos com phone cadastral no banco aguardando wa-check (Evolution aios-main connecting, QR owner). Worker host retry + race uq_br_empresa_pessoa contornados com loop direto no container.

## Outcome

- Signal: useful

## Source Nodes

- _discover_website_page
- _apply_phone_validation
- _pick_disc_email
- br_enrich_leads_job