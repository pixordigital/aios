---
type: "query"
date: "2026-12-23T21:43:10.443644+00:00"
question: "How does Leads prospecting search, enrich, and validate leads?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["leads_prospect", "_seed_prospect_deals", "br_enrich_leads_job", "BrEnrichTool"]
---

# Q: How does Leads prospecting search, enrich, and validate leads?

## Answer

Dashboard /dashboard/leads/prospect calls _seed_prospect_deals using public company data; br_enrich_leads_job chunks five deals per invocation and writes contacts to CRM; BrEnrichTool uses Receita/BrasilAPI, site discovery/crawl, deterministic contact extraction, SMTP inference, website matching, and Evolution WhatsApp checks. Current gaps: progress is derived by batch counts, no persisted per-field evidence/validation lifecycle, broad retry/force behavior; website/email/phone validations are mixed and opaque in UI.

## Outcome

- Signal: useful

## Source Nodes

- leads_prospect
- _seed_prospect_deals
- br_enrich_leads_job
- BrEnrichTool