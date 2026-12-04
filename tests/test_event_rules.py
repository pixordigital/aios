"""Batch 5.2: tenant-scoped revenue event rules (pure decision logic)."""

from __future__ import annotations

import pytest

from aios.core.events import EventEnvelope
from aios.governance.event_rules import (
    EventRule,
    active_rules,
    check_dedupe,
    evaluate_condition,
    reset_event_rules_dedupe,
    should_dispatch,
)


def _rule(**overrides: object) -> EventRule:
    base = dict(
        id="r1",
        org_id="org-1",
        event_type="crm.stage_changed.closed_won",
        department=None,
        policy="dispatch",
        condition={},
        priority=0,
        dedupe_window_seconds=None,
        enabled=True,
    )
    base.update(overrides)
    return EventRule(**base)  # type: ignore[arg-type]


def test_no_rules_default_dispatch():
    assert should_dispatch(event=EventEnvelope("crm.x", "org-1", {"value": 5}), rules=[]) is True


def test_ignore_policy_suppresses_dispatch():
    assert should_dispatch(event=EventEnvelope("crm.x", "org-1", {"value": 5}), rules=[_rule(policy="ignore")]) is False


def test_dispatch_policy_allows():
    assert should_dispatch(event=EventEnvelope("crm.x", "org-1", {"value": 5}), rules=[_rule(policy="dispatch")]) is True


def test_condition_min_value_filters():
    assert should_dispatch(
        event=EventEnvelope("crm.x", "org-1", {"value": 100}),
        rules=[_rule(condition={"min_value": 500})],
    ) is False
    assert should_dispatch(
        event=EventEnvelope("crm.x", "org-1", {"value": 600}),
        rules=[_rule(condition={"min_value": 500})],
    ) is True


def test_dedupe_window_suppresses_same_fact():
    reset_event_rules_dedupe()
    rule = _rule(dedupe_window_seconds=60)
    ev = EventEnvelope("crm.x", "org-1", {"value": 5}, idempotency_key="idem-1")
    assert should_dispatch(event=ev, rules=[rule]) is True
    assert should_dispatch(event=ev, rules=[rule]) is False


def test_dedupe_window_allows_different_fact():
    reset_event_rules_dedupe()
    rule = _rule(dedupe_window_seconds=60)
    ev = EventEnvelope("crm.x", "org-1", {"value": 5}, idempotency_key="idem-2")
    assert should_dispatch(event=ev, rules=[rule]) is True


def test_highest_priority_rule_wins():
    reset_event_rules_dedupe()
    ignore = _rule(event_type="crm.x", policy="ignore", priority=9)
    dispatch = _rule(event_type="crm.x", policy="dispatch", priority=1)
    assert should_dispatch(event=EventEnvelope("crm.x", "org-1", {}), rules=[dispatch, ignore]) is False


def test_active_rules_tenant_scoped_and_sorted():
    class _Row:
        def __init__(self, org_id, event_type, policy, priority, enabled=True, condition=None, dedupe_window_seconds=None):
            self.org_id = org_id
            self.event_type = event_type
            self.policy = policy
            self.priority = priority
            self.enabled = enabled
            self.condition = condition or {}
            self.dedupe_window_seconds = dedupe_window_seconds

    rows = [
        _Row("org-2", "crm.x", "dispatch", 1),
        _Row("org-1", "crm.x", "dispatch", 3),
        _Row("org-1", "crm.other", "dispatch", 9),
        _Row("org-1", "crm.x", "ignore", 2, enabled=False),
    ]
    rules = active_rules(org_id="org-1", event_type="crm.x", rows=rows)
    assert [r.policy for r in rules] == ["dispatch"]
    assert rules[0].priority == 3


def test_check_dedupe_window_respects_ttl():
    reset_event_rules_dedupe()
    key = ("org-9", "crm.x", "idem-3")
    assert check_dedupe(org_id="org-9", event_type="crm.x", idempotency_key="idem-3", window_seconds=30) is True
    assert check_dedupe(org_id="org-9", event_type="crm.x", idempotency_key="idem-3", window_seconds=30) is False
    assert check_dedupe(org_id="org-9", event_type="crm.x", idempotency_key="idem-4", window_seconds=30) is True
    reset_event_rules_dedupe()


def test_evaluate_condition_empty_allows():
    assert evaluate_condition({}, {}) is True
    assert evaluate_condition({"min_value": 10}, {"value": 10}) is True
    assert evaluate_condition({"min_value": 10}, {"value": 9}) is False
