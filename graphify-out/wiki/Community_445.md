# Community 445

> 21 nodes · cohesion 0.15

## Key Concepts

- **score_from_events()** (20 connections) — `aios/core/whatsapp/anti_ban/risk.py`
- **TestScoring** (13 connections) — `tests/test_ban_risk.py`
- **risk.py** (6 connections) — `aios/core/whatsapp/anti_ban/risk.py`
- **RiskReport** (3 connections) — `aios/core/whatsapp/anti_ban/risk.py`
- **.test_one_429_is_noise()** (3 connections) — `tests/test_ban_risk.py`
- **.test_one_repeating_signal_never_quarantines()** (3 connections) — `tests/test_ban_risk.py`
- **.test_advice_ordered_by_severity()** (2 connections) — `tests/test_ban_risk.py`
- **.test_ban_signal_is_max_weight()** (2 connections) — `tests/test_ban_risk.py`
- **.test_corroborating_signals_quarantine()** (2 connections) — `tests/test_ban_risk.py`
- **.test_disconnected_counts()** (2 connections) — `tests/test_ban_risk.py`
- **.test_every_driver_has_advice()** (2 connections) — `tests/test_ban_risk.py`
- **.test_no_signals_is_green()** (2 connections) — `tests/test_ban_risk.py`
- **.test_score_is_capped()** (2 connections) — `tests/test_ban_risk.py`
- **.test_sustained_429_scores_up()** (2 connections) — `tests/test_ban_risk.py`
- **.test_velocity_above_warmup_cap_adds_risk()** (2 connections) — `tests/test_ban_risk.py`
- **.test_velocity_at_cap_is_not_a_violation()** (2 connections) — `tests/test_ban_risk.py`
- **.as_dict()** (1 connections) — `aios/core/whatsapp/anti_ban/risk.py`
- **Ban-risk scoring from real Evolution signals. The previous implementation was a…** (1 connections) — `aios/core/whatsapp/anti_ban/risk.py`
- **Build a report from event counts in a lookback window. counts: {"http_403": n,…** (1 connections) — `aios/core/whatsapp/anti_ban/risk.py`
- **A single rate limit happens. It should not red-alert the number.** (1 connections) — `tests/test_ban_risk.py`
- **Repetition of one signal alone must not trip the quarantine. Design choice: a…** (1 connections) — `tests/test_ban_risk.py`

## Relationships

- [Community 360](Community_360.md) (4 shared connections)
- [Community 270](Community_270.md) (2 shared connections)
- [Community 327](Community_327.md) (1 shared connections)
- [Community 418](Community_418.md) (1 shared connections)
- [Rubric Evaluation](Rubric_Evaluation.md) (1 shared connections)

## Source Files

- `aios/core/whatsapp/anti_ban/risk.py`
- `tests/test_ban_risk.py`

## Audit Trail

- EXTRACTED: 41 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*