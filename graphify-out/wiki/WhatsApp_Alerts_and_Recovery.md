# WhatsApp Alerts and Recovery

> 10 nodes · cohesion 0.20

## Key Concepts

- **Runbook: WhatsApp Gateway** (7 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **WHATSAPP_GATEWAY_RUNBOOK.md** (2 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **WhatsApp Prometheus alerts (BanRisk, ProxyPool, MOS, LGPD)** (2 connections) — `deploy/prometheus/rules/whatsapp.yml`
- **Disaster Recovery** (1 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **Instance Quarantine (ban risk >85)** (1 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **LGPD DSR** (1 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **Proxy Pool <30%** (1 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **Vault Sealed** (1 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **Voice MOS <3.5** (1 connections) — `docs/WHATSAPP_GATEWAY_RUNBOOK.md`
- **whatsapp.yml prometheus rules** (1 connections) — `deploy/prometheus/rules/whatsapp.yml`

## Relationships

- No strong cross-community connections detected

## Source Files

- `deploy/prometheus/rules/whatsapp.yml`
- `docs/WHATSAPP_GATEWAY_RUNBOOK.md`

## Audit Trail

- EXTRACTED: 9 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*