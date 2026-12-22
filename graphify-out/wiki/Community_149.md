# Community 149

> 21 nodes · cohesion 0.18

## Key Concepts

- **D()** (17 connections) — `aios/governance/arvo/financial.py`
- **financial.py** (12 connections) — `aios/governance/arvo/financial.py`
- **money()** (10 connections) — `aios/governance/arvo/financial.py`
- **arvo_financial_impact()** (9 connections) — `aios/dashboard/app.py`
- **deal_audit.py** (9 connections) — `aios/governance/arvo/deal_audit.py`
- **sum_amounts()** (7 connections) — `aios/governance/arvo/financial.py`
- **audit_deal()** (5 connections) — `aios/governance/arvo/deal_audit.py`
- **parse_ai_risks()** (4 connections) — `aios/governance/arvo/deal_audit.py`
- **calc_proposal_total()** (4 connections) — `aios/governance/arvo/financial.py`
- **Decimal** (4 connections)
- **materiality()** (3 connections) — `aios/governance/arvo/deal_audit.py`
- **calc_discount_exposure()** (3 connections) — `aios/governance/arvo/financial.py`
- **ARVO financial impact (absorbed from ARVO /financial-impact).** (1 connections) — `aios/dashboard/app.py`
- **ARVO-absorbed DealAuditService + MaterialityService. AI interprets; Python…** (1 connections) — `aios/governance/arvo/deal_audit.py`
- **Parse LLM JSON into validated risks. Invalid output yields no risks, never…** (1 connections) — `aios/governance/arvo/deal_audit.py`
- **Receive AI-extracted output + calculate deterministic exposure.** (1 connections) — `aios/governance/arvo/deal_audit.py`
- **ARVO-absorbed FinancialCalculationService. Decimal, never float. Python…** (1 connections) — `aios/governance/arvo/financial.py`
- **Round half-up to `places` and render plain decimal string.** (1 connections) — `aios/governance/arvo/financial.py`
- **items: [{quantity, unit_price, discount_pct}] → (gross, net) Decimal strings.** (1 connections) — `aios/governance/arvo/financial.py`
- **Sum VARCHAR money columns in Python, not SQL (works on SQLite + Postgres).** (1 connections) — `aios/governance/arvo/financial.py`
- **Coerce anything to Decimal, or 0 on invalid input.** (1 connections) — `aios/governance/arvo/financial.py`

## Relationships

- [Community 684](Community_684.md) (8 shared connections)
- [Community 9](Community_9.md) (6 shared connections)
- [Community 515](Community_515.md) (4 shared connections)
- [Community 217](Community_217.md) (2 shared connections)
- [Community 435](Community_435.md) (1 shared connections)
- [Community 382](Community_382.md) (1 shared connections)

## Source Files

- `aios/dashboard/app.py`
- `aios/governance/arvo/deal_audit.py`
- `aios/governance/arvo/financial.py`

## Audit Trail

- EXTRACTED: 59 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*