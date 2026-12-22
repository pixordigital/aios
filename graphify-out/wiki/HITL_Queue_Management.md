# HITL Queue Management

> 8 nodes · cohesion 0.32

## Key Concepts

- **Conversation Detail Page** (5 connections) — `aios/dashboard/templates/conversation_detail.html`
- **HITL Queue Panel** (4 connections) — `aios/dashboard/templates/control_center.html`
- **Native HITL Approvals (7-day expiry)** (4 connections) — `website/index.html`
- **CRM HITL Approvals Panel** (3 connections) — `aios/dashboard/templates/crm.html`
- **Autonomous Trials, Reflections And Learned Skills Timeline** (2 connections) — `aios/dashboard/templates/conversation_detail.html`
- **Dead Letter Queue Reprocess Panel** (2 connections) — `aios/dashboard/templates/conversation_detail.html`
- **Inline Pending Approval Widget** (2 connections) — `aios/dashboard/templates/conversation_detail.html`
- **Transcript And Message Search** (2 connections) — `aios/dashboard/templates/conversation_detail.html`

## Relationships

- [Voice Channel Configuration](Voice_Channel_Configuration.md) (2 shared connections)
- [Deal Desk Governance](Deal_Desk_Governance.md) (2 shared connections)
- [Channel Management Interface](Channel_Management_Interface.md) (1 shared connections)
- [Agent Deal Pipeline](Agent_Deal_Pipeline.md) (1 shared connections)

## Source Files

- `aios/dashboard/templates/control_center.html`
- `aios/dashboard/templates/conversation_detail.html`
- `aios/dashboard/templates/crm.html`
- `website/index.html`

## Audit Trail

- EXTRACTED: 8 (53%)
- INFERRED: 7 (47%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*