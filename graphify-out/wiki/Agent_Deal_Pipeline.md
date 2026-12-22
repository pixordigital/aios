# Agent Deal Pipeline

> 12 nodes · cohesion 0.21

## Key Concepts

- **AI CRM Kanban Page** (10 connections) — `aios/dashboard/templates/crm.html`
- **Deal Detail Modal** (5 connections) — `aios/dashboard/templates/crm_deal_detail.html`
- **Built-in Agent Tools Catalog** (4 connections) — `website/index.html`
- **Per-Pipeline Custom Fields Definition (C9)** (3 connections) — `aios/dashboard/templates/crm_custom_fields.html`
- **Agent-Operated Deal Pipeline (6 stages)** (3 connections) — `aios/dashboard/templates/crm.html`
- **Custom Fields Stored In deal.extra_data JSON** (2 connections) — `aios/dashboard/templates/crm_custom_fields.html`
- **Google Calendar Scheduling Integration** (2 connections) — `aios/dashboard/templates/dashboard.html`
- **Deal Comments And Notes (C7)** (1 connections) — `aios/dashboard/templates/crm_deal_detail.html`
- **Deal Win Probability And Close Forecast (C10)** (1 connections) — `aios/dashboard/templates/crm_deal_detail.html`
- **Duplicate Deal Merge (C8)** (1 connections) — `aios/dashboard/templates/crm.html`
- **HubSpot One-Click Sync** (1 connections) — `aios/dashboard/templates/crm.html`
- **Per-Pipeline Conversion Statistics** (1 connections) — `aios/dashboard/templates/crm.html`

## Relationships

- [Deal Desk Governance](Deal_Desk_Governance.md) (4 shared connections)
- [HITL Queue Management](HITL_Queue_Management.md) (1 shared connections)
- [Dashboard Home Features](Dashboard_Home_Features.md) (1 shared connections)

## Source Files

- `aios/dashboard/templates/crm.html`
- `aios/dashboard/templates/crm_custom_fields.html`
- `aios/dashboard/templates/crm_deal_detail.html`
- `aios/dashboard/templates/dashboard.html`
- `website/index.html`

## Audit Trail

- EXTRACTED: 15 (75%)
- INFERRED: 5 (25%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*