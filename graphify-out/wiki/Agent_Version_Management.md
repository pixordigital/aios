# Agent Version Management

> 14 nodes · cohesion 0.15

## Key Concepts

- **Agents & Teams List** (6 connections) — `aios/dashboard/templates/agents.html`
- **Agent Version History Modal (GET /api/agents/{id}/versions)** (4 connections) — `aios/dashboard/templates/agent_form.html`
- **Channel Create/Edit Form** (4 connections) — `aios/dashboard/templates/channel_form.html`
- **Evolution Provider Selector (Baileys vs Meta Cloud API)** (4 connections) — `aios/dashboard/templates/channel_form.html`
- **Per-Type Credential Panels** (3 connections) — `aios/dashboard/templates/channel_form.html`
- **Agent Dry-Run Test (POST /dashboard/agents/{id}/test)** (2 connections) — `aios/dashboard/templates/agents.html`
- **Voice Agent Shortcuts (SDR / Closer / Suporte)** (2 connections) — `aios/dashboard/templates/agents.html`
- **Channel to Agent/Team Assignment** (2 connections) — `aios/dashboard/templates/channel_form.html`
- **Connection Test (POST /api/channels/test)** (2 connections) — `aios/dashboard/templates/channel_form.html`
- **Voice Provider Selector (self-hosted / ElevenLabs / Vapi / Retell / LiveKit)** (2 connections) — `aios/dashboard/templates/channel_form.html`
- **Version Diff View (unified + side-by-side fallback)** (1 connections) — `aios/dashboard/templates/agent_form.html`
- **One-Click Version Rollback (POST /api/agents/{id}/versions/{vid}/rollback)** (1 connections) — `aios/dashboard/templates/agent_form.html`
- **Sales Methodology Badges (BANT / SPIN / GPCT / DEF / H2H)** (1 connections) — `aios/dashboard/templates/agents.html`
- **Channel Save Action (POST /dashboard/channels/save)** (1 connections) — `aios/dashboard/templates/channel_form.html`

## Relationships

- [Agent Onboarding Process](Agent_Onboarding_Process.md) (4 shared connections)
- [Billing and Usage Management](Billing_and_Usage_Management.md) (1 shared connections)
- [Admin Backup and Restore](Admin_Backup_and_Restore.md) (1 shared connections)
- [Agent Health Monitoring](Agent_Health_Monitoring.md) (1 shared connections)

## Source Files

- `aios/dashboard/templates/agent_form.html`
- `aios/dashboard/templates/agents.html`
- `aios/dashboard/templates/channel_form.html`

## Audit Trail

- EXTRACTED: 16 (76%)
- INFERRED: 5 (24%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*