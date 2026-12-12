"""Workflow automation boundaries: active in-org agents, tool-only nodes, retries."""

from types import SimpleNamespace

import pytest

from aios.core.workflow import WorkflowEngine, WorkflowNode, WorkflowResult


class FakeSession:
    def __init__(self, agent):
        self.agent = agent

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, model, agent_id):
        return self.agent


def _agent(**overrides):
    data = {
        "id": "a1",
        "name": "agent",
        "org_id": "o1",
        "status": "active",
        "llm_config": {"model": "openai/gpt-4o"},
        "system_prompt": "",
        "tools": [],
        "memory_config": {},
        "governance_config": {"autonomous": False},
        "extra_data": {},
    }
    data.update(overrides)
    return SimpleNamespace(**data)


async def _run_agent_node(monkeypatch, agent, shared=None):
    called = []

    class FakeRuntime:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self, conv_id, message):
            called.append(message)
            return "done"

    monkeypatch.setattr("aios.db.engine.async_session", lambda: FakeSession(agent))
    monkeypatch.setattr("aios.core.workflow.AgentRuntime", FakeRuntime)
    result = WorkflowResult()
    node = WorkflowNode(id="n1", agent_id="a1")
    out = await WorkflowEngine()._execute_node(
        node,
        "conv-1",
        {"org_id": "o1", "initial_input": "hello", **(shared or {})},
        result,
    )
    return out, called


async def test_active_in_org_agent_can_run(monkeypatch):
    result, called = await _run_agent_node(monkeypatch, _agent())

    assert result.ok(), result.errors
    assert result.outputs["n1"] == "done"
    # Agent nodes append the quiet-run instruction to the task input.
    assert len(called) == 1 and called[0].startswith("hello")


@pytest.mark.parametrize("status", ["draft", "archived", "paused", ""])
async def test_inactive_agent_cannot_run(monkeypatch, status):
    with pytest.raises(ValueError, match="not active"):
        await _run_agent_node(monkeypatch, _agent(status=status))


async def test_missing_agent_does_not_fall_back_to_synthetic_agent(monkeypatch):
    monkeypatch.setattr("aios.db.engine.async_session", lambda: FakeSession(None))
    called = []

    class FakeRuntime:
        def __init__(self, *args, **kwargs):
            called.append("constructed")

        async def run(self, conv_id, message):
            called.append("ran")
            return "done"

    monkeypatch.setattr("aios.core.workflow.AgentRuntime", FakeRuntime)
    result = WorkflowResult()
    node = WorkflowNode(id="n1", agent_id="missing")

    with pytest.raises(ValueError, match="not found"):
        await WorkflowEngine()._execute_node(node, "conv-1", {"org_id": "o1"}, result)

    assert called == []


async def test_cross_org_agent_cannot_run(monkeypatch):
    with pytest.raises(PermissionError, match="outside organization"):
        await _run_agent_node(monkeypatch, _agent(org_id="o2"))


async def test_tool_only_workflow_does_not_require_active_agent():
    result = WorkflowResult()
    node = WorkflowNode(
        id="n1",
        tool_name="calculator",
        tool_args={"expression": "2+2"},
    )

    out = await WorkflowEngine()._execute_node(node, "conv-1", {"org_id": "o1"}, result)

    assert out.ok(), out.errors
    assert out.node_status["n1"] == "done"


async def test_retry_count_is_honored(monkeypatch):
    attempts = []

    class FlakyEngine:
        def __init__(self, *args, **kwargs):
            pass

        async def execute(self, name, args_json, **kwargs):
            attempts.append(name)
            if len(attempts) < 3:
                raise RuntimeError("transient")
            return "ok"

    class FakeProvider:
        async def chat_retry(self, **kwargs):
            return {"content": ""}

    monkeypatch.setattr("aios.core.tools.ToolEngine", FlakyEngine)
    monkeypatch.setattr("aios.core.providers.get_provider", lambda model: FakeProvider())

    result = WorkflowResult()
    node = WorkflowNode(id="n1", tool_name="flaky", retry_count=2)
    out = await WorkflowEngine()._execute_node(node, "conv-1", {"org_id": "o1"}, result)

    assert out.ok(), out.errors
    assert attempts == ["flaky", "flaky", "flaky"]
    assert out.outputs["n1"] == "ok"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"type": "cron"}, "cron expression required"),
        ({"type": "cron", "cron_expr": "not-cron"}, "invalid cron"),
        ({"type": "event", "event_type": "  "}, "event_type required"),
    ],
)
async def test_invalid_trigger_configuration_is_rejected(monkeypatch, body, message):
    from fastapi import HTTPException

    from aios.api.automations import create_trigger
    from aios.db.models import Workflow

    class FakeDB:
        async def get(self, model, object_id):
            return Workflow(id=object_id, org_id="o1", name="wf")

        async def commit(self):
            raise AssertionError("invalid trigger must not be persisted")

    async def no_verify(*args, **kwargs):
        return None

    monkeypatch.setattr("aios.api.automations.verify_org_access_async", no_verify)
    user = SimpleNamespace(id="u1", role="admin")

    with pytest.raises(HTTPException, match=message):
        await create_trigger("wf1", body, db=FakeDB(), org_id="o1", user=user)


async def test_active_trigger_requires_active_workflow(test_session, test_org, monkeypatch):
    from sqlalchemy import select

    from aios.api.automations import fire_event_triggers
    from aios.db.models import AutomationTrigger, Workflow, WorkflowRun

    wf = Workflow(org_id=test_org.id, name="events", status="draft")
    test_session.add(wf)
    await test_session.flush()
    test_session.add(
        AutomationTrigger(
            workflow_id=wf.id,
            org_id=test_org.id,
            type="event",
            event_type="message.received",
            is_active=True,
        )
    )
    await test_session.commit()

    class _SessionContext:
        async def __aenter__(self):
            return test_session

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("aios.db.engine.async_session", lambda: _SessionContext())

    async def no_enqueue(*args, **kwargs):
        return None

    monkeypatch.setattr("aios.tasks.queue.enqueue_job", no_enqueue)

    await fire_event_triggers("message.received", test_org.id, {"x": 1})
    runs = (await test_session.execute(select(WorkflowRun).where(WorkflowRun.workflow_id == wf.id))).scalars().all()
    assert runs == []

    wf.status = "active"
    await test_session.commit()
    await fire_event_triggers("message.received", test_org.id, {"x": 1})
    runs = (await test_session.execute(select(WorkflowRun).where(WorkflowRun.workflow_id == wf.id))).scalars().all()
    assert len(runs) == 1


async def test_workflow_status_api_accepts_only_known_statuses():
    from fastapi import HTTPException

    from aios.api.workflows import _validate_workflow_status

    assert _validate_workflow_status("active") == "active"
    assert _validate_workflow_status("archived") == "archived"
    with pytest.raises(HTTPException, match="status"):
        _validate_workflow_status("paused")


async def test_inactive_db_tool_is_rejected(test_session, test_org):
    import json

    from aios.core.tools import ToolEngine, ToolExecutionError
    from aios.db.models import Tool

    test_session.add(
        Tool(
            org_id=test_org.id,
            name="calculator",
            description="disabled calculator",
            status="retired",
        )
    )
    await test_session.commit()

    engine = ToolEngine(["calculator"], org_id=test_org.id)
    with pytest.raises(ToolExecutionError, match="not active"):
        await engine.execute("calculator", json.dumps({"expression": "2+2"}))


async def test_revoked_credential_is_rejected(test_session, test_org):
    from datetime import datetime

    from aios.core.credential_scope import resolve_scoped_credential
    from aios.db.models import Credential

    credential = Credential(org_id=test_org.id, name="key", cred_type="bearer", data_enc="x")
    test_session.add(credential)
    await test_session.commit()

    kwargs = {"org_id": test_org.id, "agent_id": "a1", "tool_name": "http_request"}
    assert await resolve_scoped_credential(test_session, credential.id, **kwargs) is credential

    credential.status = "revoked"
    await test_session.commit()
    assert await resolve_scoped_credential(test_session, credential.id, **kwargs) is None

    credential.status = "active"
    credential.revoked_at = datetime(2026, 1, 1)
    await test_session.commit()
    assert await resolve_scoped_credential(test_session, credential.id, **kwargs) is None


async def test_workflow_reference_audit_reports_risk(test_session, test_org, second_org):
    from aios.core.workflow_audit import audit_workflow_references
    from aios.db.models import Agent, AutomationTrigger, Workflow, WorkflowNode

    active = Agent(org_id=test_org.id, name="active", status="active")
    inactive = Agent(org_id=test_org.id, name="inactive", status="draft")
    foreign = Agent(org_id=second_org.id, name="foreign", status="active")
    test_session.add_all([active, inactive, foreign])
    await test_session.flush()

    wf = Workflow(org_id=test_org.id, name="audit", status="draft")
    test_session.add(wf)
    await test_session.flush()
    test_session.add_all(
        [
            WorkflowNode(workflow_id=wf.id, agent_id=active.id),
            WorkflowNode(workflow_id=wf.id, agent_id=inactive.id),
            WorkflowNode(workflow_id=wf.id, agent_id=foreign.id),
            WorkflowNode(workflow_id=wf.id, agent_id="missing"),
            WorkflowNode(workflow_id=wf.id, tool_name="tool-that-does-not-exist"),
        ]
    )
    test_session.add(
        AutomationTrigger(workflow_id=wf.id, org_id=test_org.id, type="webhook", is_active=True)
    )
    await test_session.commit()

    issues = await audit_workflow_references(test_session, org_id=test_org.id)
    kinds = {issue["kind"] for issue in issues}

    assert {
        "agent_inactive",
        "agent_cross_org",
        "agent_missing",
        "tool_unknown",
        "workflow_not_active",
    } <= kinds
    assert all(issue["suggested_action"] for issue in issues)


async def test_all_builtin_templates_are_runnable():
    from aios.api.automations import AUTOMATION_TEMPLATES, automation_template_readiness

    for tpl_id, tpl in AUTOMATION_TEMPLATES.items():
        readiness = automation_template_readiness(tpl_id, tpl)
        assert readiness["runnable"], (tpl_id, readiness["blocked"])


async def test_template_readiness_blocks_unknown_tool_placeholder_and_env():
    from aios.api.automations import automation_template_readiness

    tpl = {
        "nodes": [
            {"label": "n", "tool_name": "no_such_tool", "tool_args": {"url": "https://api.example.com/data"}},
            {"label": "n2", "tool_name": "http_request", "tool_args": {"url": "{{env.EVO_INSTANCE}}"}},
        ]
    }
    readiness = automation_template_readiness("bad", tpl)
    assert not readiness["runnable"]
    assert any("unknown tool no_such_tool" in b for b in readiness["blocked"])
    assert any("placeholder URL" in b for b in readiness["blocked"])
    assert any("unsupported env expression" in b for b in readiness["blocked"])
