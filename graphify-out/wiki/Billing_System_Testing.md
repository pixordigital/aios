# Billing System Testing

> 16 nodes · cohesion 0.18

## Key Concepts

- **TestBillingDisabled** (8 connections) — `tests/test_billing.py`
- **AsyncClient** (8 connections)
- **test_billing.py** (6 connections) — `tests/test_billing.py`
- **.test_billing_page_renders()** (4 connections) — `tests/test_billing.py`
- **TestBillingEnabled** (2 connections) — `tests/test_billing.py`
- **.test_billing_page_not_exposed_by_default()** (2 connections) — `tests/test_billing.py`
- **.test_billing_trial_not_exposed_by_default()** (2 connections) — `tests/test_billing.py`
- **.test_checkout_is_not_mounted()** (2 connections) — `tests/test_billing.py`
- **.test_plans_endpoint_is_not_mounted()** (2 connections) — `tests/test_billing.py`
- **.test_portal_is_not_mounted()** (2 connections) — `tests/test_billing.py`
- **.test_proposal_not_exposed_by_default()** (2 connections) — `tests/test_billing.py`
- **.test_usage_endpoint_is_not_mounted()** (2 connections) — `tests/test_billing.py`
- **2026-12-21 Billing page LIGADA em prod (owner quer ver gasto de tokens) + fix 500 DEPLOYED (3083bb3)** (2 connections) — `pendingwork.md`
- **test_billing_disabled_by_default()** (1 connections) — `tests/test_billing.py`
- **Billing is a commercial surface — fail-closed by default. Default:…** (1 connections) — `tests/test_billing.py`
- **Enabling billing must render, not 500 on an undefined template var.** (1 connections) — `tests/test_billing.py`

## Relationships

- [Community 226](Community_226.md) (1 shared connections)
- [Community 364](Community_364.md) (1 shared connections)
- [Community 615](Community_615.md) (1 shared connections)

## Source Files

- `pendingwork.md`
- `tests/test_billing.py`

## Audit Trail

- EXTRACTED: 24 (96%)
- INFERRED: 1 (4%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*