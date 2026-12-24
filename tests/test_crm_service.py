"""crm_service single write path + runtime gate wiring (classify/autonomy)."""

import pytest
from sqlalchemy import select

from aios.core import crm_service
from aios.db.models import AuditLog, CrmDeal, CrmDealVersion, Organization


async def _org(session, plan=None):
    org = Organization(name="Svc Org", slug="svc-org", extra_data={"plan": plan} if plan else {})
    session.add(org)
    await session.flush()
    return org


@pytest.mark.asyncio
async def test_create_dedups_and_sets_owner(test_session):
    org = await _org(test_session)
    d1, created1 = await crm_service.create_deal(
        test_session, org.id, lead_name="Ana", lead_email="ana@x.com",
        stage="mql", value=1000, agent_id="agent-9", changed_by="agent-9")
    d2, created2 = await crm_service.create_deal(
        test_session, org.id, lead_name="Ana Clone", lead_email="ana@x.com",
        stage="prospection", value=9999, agent_id="agent-9")
    assert created1 is True and created2 is False
    assert d2.id == d1.id
    assert d1.agent_id == "agent-9"
    assert d1.lead_phone == ""  # company never lands in the phone column
    versions = (await test_session.execute(select(CrmDealVersion).where(
        CrmDealVersion.deal_id == d1.id))).scalars().all()
    assert any(v.field == "create" and v.changed_by == "agent-9" for v in versions)


@pytest.mark.asyncio
async def test_update_stage_versions_old_to_new_and_syncs_probability(test_session):
    org = await _org(test_session)
    deal, _ = await crm_service.create_deal(
        test_session, org.id, lead_name="Beto", lead_email="beto@x.com", stage="mql")
    await test_session.commit()
    updated, changed = await crm_service.update_deal(
        test_session, org.id, deal.id, stage="closed_won",
        changed_by="agent-9", actor_id="agent-9")
    assert updated.stage == "closed_won"
    assert updated.probability == 100.0
    assert changed == ["stage"]
    rows = (await test_session.execute(select(CrmDealVersion).where(
        CrmDealVersion.deal_id == deal.id, CrmDealVersion.field == "stage"))).scalars().all()
    assert len(rows) == 1
    assert rows[0].old_value == "mql" and rows[0].new_value == "closed_won"
    assert rows[0].changed_by == "agent-9"


@pytest.mark.asyncio
async def test_update_rejects_unknown_stage(test_session):
    org = await _org(test_session)
    deal, _ = await crm_service.create_deal(
        test_session, org.id, lead_name="Caio", lead_email="caio@x.com")
    with pytest.raises(ValueError):
        await crm_service.update_deal(test_session, org.id, deal.id, stage="banana")


@pytest.mark.asyncio
async def test_discount_above_plan_flags_but_executes(test_session):
    org = await _org(test_session, plan="free")  # ceiling 5%
    deal, _ = await crm_service.create_deal(
        test_session, org.id, lead_name="Duda", lead_email="duda@x.com",
        stage="opportunity", value=10000)
    await test_session.commit()
    updated, changed = await crm_service.update_deal(
        test_session, org.id, deal.id, value=7000,  # 30% drop
        changed_by="agent-9", actor_id="agent-9")
    assert updated.value == 7000 and "value" in changed  # executed, not blocked
    audits = (await test_session.execute(select(AuditLog).where(
        AuditLog.org_id == org.id, AuditLog.action == "deal_audit"))).scalars().all()
    assert len(audits) == 1
    assert audits[0].details["discount"] == 30.0
    assert audits[0].details["exposure"] > 0
    assert await crm_service.discount_alerts(test_session, org.id) == {"count": 1, "exposure": audits[0].details["exposure"]}


@pytest.mark.asyncio
async def test_merge_reassigns_interactions_to_kept(test_session):
    from aios.core.crm_intelligence import InteractionEvent

    org = await _org(test_session)
    keep, _ = await crm_service.create_deal(
        test_session, org.id, lead_name="Eva", lead_email="eva@x.com", stage="mql", value=100)
    dupe, _ = await crm_service.create_deal(
        test_session, org.id, lead_name="Eva2", lead_email="eva@x.com", stage="prospection",
        value=300, dedup=False)
    ev = InteractionEvent(org_id=org.id, deal_id=dupe.id, summary="touch")
    test_session.add(ev)
    await test_session.commit()
    result = await crm_service.merge_deals(test_session, org.id, "eva@x.com", keep_strategy="oldest")
    assert result["merged"] == 1 and result["kept_deal_id"] == keep.id
    await test_session.refresh(ev)
    assert ev.deal_id == keep.id
    kept = await test_session.get(CrmDeal, keep.id)
    assert kept.value == 300


# --- classify / autonomy gate -------------------------------------------------

def test_classify_create_below_threshold_is_free():
    from aios.core.action_policy import classify_tool_action

    d = classify_tool_action("crm_create_deal", {"value": 100}, context={"hitl_value_threshold": 5000})
    assert d.requires_approval is False
    d = classify_tool_action("crm_create_deal", {"value": 9000}, context={"hitl_value_threshold": 5000})
    assert d.requires_approval is True
    d = classify_tool_action("crm_create_deal", {"deal_stage": "closed_won"}, context={})
    assert d.requires_approval is True


def test_classify_discount_never_blocks():
    from aios.core.action_policy import classify_tool_action

    d = classify_tool_action("crm_update_deal", {"discount": 90}, context={})
    assert d.requires_approval is False
    d = classify_tool_action("crm_update_deal", {"stage": "closed_won"}, context={})
    assert d.requires_approval is True


def _runtime(level, cap, decision_level=None):
    from aios.core.agent import AgentRuntime

    rt = AgentRuntime.__new__(AgentRuntime)
    rt._hitl_tools = set()
    rt._hitl_enabled = True
    rt._hitl_value_threshold = 5000
    rt._hitl_discount_threshold = 10
    rt._autonomy_level = level
    rt._autonomy_financial_limit = cap
    rt._autonomy_decision_level = decision_level
    return rt


def test_hitl_reason_autonomy_allow_and_block():
    # L4 + cap + explicit founder authority -> close runs without a human.
    rt = _runtime(level=4, cap=50000, decision_level=3)
    assert rt._hitl_tool_reason("crm_update_deal", {"stage": "closed_won", "value": 10000}) == ""
    # L4 without explicit authority fails closed (no implied founder grant).
    rt = _runtime(level=4, cap=50000)
    assert rt._hitl_tool_reason("crm_update_deal", {"stage": "closed_won", "value": 10000}) != ""
    # Impact above cap -> approval required.
    assert rt._hitl_tool_reason("crm_update_deal", {"stage": "closed_won", "value": 999999}) != ""
    # Default prod gov (level 1, cap 0) -> approval required.
    rt = _runtime(level=1, cap=0)
    assert rt._hitl_tool_reason("crm_update_deal", {"stage": "closed_won", "value": 100}) != ""
    # Open-stage move is free at any level.
    assert rt._hitl_tool_reason("crm_update_deal", {"stage": "sql"}) == ""


@pytest.mark.asyncio
async def test_engine_autonomy_cap_is_cumulative_month_to_date(test_session):
    """L4+cap allows a close only while month-to-date CRM value by this
    agent (CrmDealVersion ledger) plus this impact stays within cap."""
    import json

    from aios.core.tools import ToolEngine, ToolExecutionError

    org = await _org(test_session)
    deal, _ = await crm_service.create_deal(
        test_session, org.id, lead_name="Fay", lead_email="fay@x.com",
        stage="mql", value=100, changed_by="agent-9")
    await test_session.commit()

    eng = ToolEngine(["crm_update_deal"], org_id=org.id, agent_id="agent-9")
    args = json.dumps({"deal_id": deal.id, "stage": "closed_won", "value": 100})
    out = await eng.execute("crm_update_deal", args, db=test_session,
                            autonomy_level=4, financial_limit_brl=5000,
                            decision_level=3,
                            hitl_value_threshold=5000)
    assert '"closed_won"' in out

    # Prior month-to-date value by this agent now exceeds the cap.
    test_session.add(CrmDealVersion(
        deal_id=deal.id, org_id=org.id, changed_by="agent-9", changed_by_type="agent",
        field="value", old_value="0", new_value="6000"))
    deal2, _ = await crm_service.create_deal(
        test_session, org.id, lead_name="Gil", lead_email="gil@x.com",
        stage="mql", value=100, changed_by="agent-9")
    await test_session.commit()

    args2 = json.dumps({"deal_id": deal2.id, "stage": "closed_won", "value": 100})
    with pytest.raises(ToolExecutionError):
        await eng.execute("crm_update_deal", args2, db=test_session,
                          autonomy_level=4, financial_limit_brl=5000,
                          hitl_value_threshold=5000)
