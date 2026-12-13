"""Personal secretary template + schedule-request tools.

Template/shape/gate/validation tests run without the (concurrently built)
schedule service. The create→list→decide roundtrip needs
``aios.core.schedule_service`` and skips until it lands.
"""

import importlib.util

import pytest

CORE_SECRETARY_TOOLS = {
    "calendar_create_event", "calendar_list_events", "calendar_check_availability",
    "calendar_update_event", "calendar_cancel_event", "cal_booking",
    "personal_task_create", "personal_task_list", "personal_task_complete",
    "personal_task_snooze", "personal_task_update",
    "schedule_is_free", "schedule_agenda", "schedule_next_free",
    "schedule_list_requests", "schedule_decide_request",
    "ask_team_manager", "notify_human", "current_datetime", "web_search",
    "transcribe", "read_skill", "crm_list_deals", "crm_set_follow_up",
    "send_email", "send_whatsapp",
}


class TestTemplate:
    def test_registered(self):
        from aios.templates import TEMPLATES

        assert "personal_assistant" in TEMPLATES
        tpl = TEMPLATES["personal_assistant"]
        assert tpl["agent_type"] == "personal_assistant"
        assert "secretária" in tpl["system_prompt"]

    def test_llm_and_memory_config(self):
        from aios.templates import TEMPLATES

        tpl = TEMPLATES["personal_assistant"]
        assert tpl["llm_config"]["model"] == "openai/gpt-4o-mini"
        assert tpl["memory_config"]["short_term"]["max_messages"] == 100
        assert tpl["memory_config"]["long_term"]["enabled"] is True
        assert tpl["memory_config"]["episodic"]["enabled"] is True
        assert tpl["extra_data"] == {"auto_rag": True, "owner_only": True, "pixor_only": True}

    def test_tools_cover_secretary_and_schedule(self):
        from aios.templates import TEMPLATES

        assert CORE_SECRETARY_TOOLS <= set(TEMPLATES["personal_assistant"]["tools"])

    def test_prompt_contract(self):
        from aios.templates import TEMPLATES

        prompt = TEMPLATES["personal_assistant"]["system_prompt"]
        # echo resolved date back, ask on ambiguity, never guess
        assert "SEMPRE ecoe" in prompt
        assert "nunca chute" in prompt
        # owner-time triage flow
        assert "schedule_list_requests" in prompt
        assert "schedule_decide_request" in prompt
        assert "schedule_is_free" in prompt and "schedule_agenda" in prompt

    def test_pixor_gate(self):
        from aios.templates.personal_assistant import personal_assistant_allowed

        assert personal_assistant_allowed("pixor") is True
        assert personal_assistant_allowed("acme") is False
        assert personal_assistant_allowed("") is False

    def test_orchestrator_business_can_request_owner_time(self):
        from aios.templates import TEMPLATES

        assert "request_owner_time" in TEMPLATES["orchestrator_business"]["tools"]


class TestScheduleRequestTools:
    def test_registered_and_loadable(self):
        import aios.tools.schedule_requests  # noqa: F401
        from aios.core.tools import ToolEngine
        from aios.tools.registry import TOOL_REGISTRY

        names = ["request_owner_time", "schedule_list_requests", "schedule_decide_request"]
        for name in names:
            assert name in TOOL_REGISTRY
            assert TOOL_REGISTRY[name]["code_reference"].startswith("aios.tools.schedule_requests.")
        engine = ToolEngine(names, org_id="o", agent_id="a")
        assert not engine.missing
        assert {s["function"]["name"] for s in engine.schemas()} == set(names)

    @pytest.mark.asyncio
    async def test_request_owner_time_validation(self):
        from aios.tools.schedule_requests import RequestOwnerTimeTool

        tool = RequestOwnerTimeTool()
        tool._org_id = "org-validation"

        res = await tool.run(reason="", decision_needed="")
        assert res["ok"] is False
        assert res["missing"] == ["reason", "decision_needed"]

        res = await tool.run(reason="preciso decidir o fornecedor")
        assert res["ok"] is False
        assert res["missing"] == ["decision_needed"]

        res = await tool.run(reason="x", decision_needed="y", deadline_iso="not-a-date")
        assert res["ok"] is False
        assert "deadline" in res["error"]


@pytest.mark.asyncio
async def test_create_list_decide_roundtrip(test_org, test_session, monkeypatch):
    if importlib.util.find_spec("aios.core.schedule_service") is None:
        pytest.skip("aios.core.schedule_service not landed yet")

    from aios.core import owner_notify
    from aios.db.models import OrganizationMembership, User
    from aios.tools.schedule_requests import (
        RequestOwnerTimeTool,
        ScheduleDecideRequestTool,
        ScheduleListRequestsTool,
    )

    owner = User(email="owner@example.com", hashed_password="x", org_id=test_org.id, role="admin")
    test_session.add(owner)
    await test_session.commit()
    await test_session.refresh(owner)
    test_session.add(OrganizationMembership(user_id=owner.id, org_id=test_org.id, role="owner"))
    await test_session.commit()

    notified = []

    async def fake_deliver(org_id, text, urgency="info", **kw):
        notified.append((org_id, text, urgency))
        return {"ok": True}

    monkeypatch.setattr(owner_notify, "deliver_owner", fake_deliver)

    requester = RequestOwnerTimeTool()
    requester._org_id = test_org.id
    requester._agent_id = "orchestrator-agent"

    created = await requester.run(
        reason="precisa aprovar orçamento do fornecedor",
        decision_needed="aprovar ou recusar R$ 5k",
        duration_min=30,
    )
    assert created["ok"] is True, created
    assert created["request_id"]
    assert created["notified"] is False  # normal urgency batches into briefing

    blocker = await requester.run(
        reason="cliente grande travado",
        decision_needed="decidir desconto",
        urgency="blocker",
    )
    assert blocker["ok"] is True, blocker
    assert blocker["notified"] is True
    assert notified and notified[0][0] == test_org.id

    secretary = ScheduleListRequestsTool()
    secretary._org_id = test_org.id
    listed = await secretary.run(status="proposed")
    assert listed["ok"] is True, listed
    ids = {r["id"] for r in listed["requests"]}
    assert created["request_id"] in ids
    row = next(r for r in listed["requests"] if r["id"] == created["request_id"])
    assert row["owner_user_id"] == owner.id  # resolved via membership
    assert row["requesting_agent_id"] == "orchestrator-agent"

    decider = ScheduleDecideRequestTool()
    decider._org_id = test_org.id
    decided = await decider.run(request_id=created["request_id"], decision="accept")
    assert decided["ok"] is True, decided
    assert decided["status"] == "accepted"
    assert decided["event_id"]


@pytest.mark.asyncio
async def test_decide_slot_taken_returns_alternatives(test_org, test_session, monkeypatch):
    if importlib.util.find_spec("aios.core.schedule_service") is None:
        pytest.skip("aios.core.schedule_service not landed yet")

    from aios.core import schedule_service
    from aios.db.models import OrganizationMembership, User
    from aios.tools.schedule_requests import (
        RequestOwnerTimeTool,
        ScheduleDecideRequestTool,
    )

    owner = User(email="owner2@example.com", hashed_password="x", org_id=test_org.id, role="admin")
    test_session.add(owner)
    await test_session.commit()
    await test_session.refresh(owner)
    test_session.add(OrganizationMembership(user_id=owner.id, org_id=test_org.id, role="owner"))
    await test_session.commit()

    async def taken(*a, **kw):
        raise ValueError("slot taken")

    monkeypatch.setattr(schedule_service, "decide_schedule_request", taken)

    requester = RequestOwnerTimeTool()
    requester._org_id = test_org.id
    created = await requester.run(reason="r", decision_needed="d", duration_min=30)
    assert created["ok"] is True, created

    decider = ScheduleDecideRequestTool()
    decider._org_id = test_org.id
    res = await decider.run(request_id=created["request_id"], decision="accept")
    assert res["ok"] is False
    assert "slot taken" in res["error"]
    assert res["alternatives"], res
