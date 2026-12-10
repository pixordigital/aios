"""Standing scoped pre-approvals for agent tool calls (founder-stored policy)."""

from aios.core.approval import apply_standing_preapproval
from aios.core.approval_evidence import verify_and_consume_approval


async def test_name_scoped_preapproved_action(test_db_session, test_org, test_user):
    test_org.extra_data = {
        "security_policy": {
            "preapproved_actions": ["calculator"],
            "updated_by": test_user.id,
        }
    }
    await test_db_session.commit()

    action_id = await apply_standing_preapproval(
        test_db_session, org_id=test_org.id, agent_id="", conversation_id="",
        tool_name="calculator", args={"expression": "1+1"}, requested_by=test_user.id,
    )
    assert action_id

    evidence = await verify_and_consume_approval(
        test_db_session, org_id=test_org.id, approval_action_id=action_id,
        expected_tool_name="calculator",
        args_match=lambda stored: {k: v for k, v in stored.items() if k != "_requested_by"}
        == {"expression": "1+1"},
        proof_args={"expression": "1+1"},
    )
    assert evidence.ok, evidence.reason
    assert evidence.proof is not None
    await test_db_session.commit()


async def test_match_scoped_approval_requires_args_match(test_db_session, test_org, test_user):
    test_org.extra_data = {
        "security_policy": {
            "approvals": [
                {
                    "action": "send_email",
                    "approved": True,
                    "id": "scope-1",
                    "match": {"to": ["a@example.com"]},
                }
            ],
            "updated_by": test_user.id,
        }
    }
    await test_db_session.commit()

    assert await apply_standing_preapproval(
        test_db_session, org_id=test_org.id, agent_id="", conversation_id="",
        tool_name="send_email", args={"to": ["a@example.com"], "subject": "hi"},
    )
    assert not await apply_standing_preapproval(
        test_db_session, org_id=test_org.id, agent_id="", conversation_id="",
        tool_name="send_email", args={"to": ["evil@example.com"], "subject": "hi"},
    )


async def test_requires_human_provenance(test_db_session, test_org):
    test_org.extra_data = {"security_policy": {"preapproved_actions": ["calculator"]}}
    await test_db_session.commit()
    assert not await apply_standing_preapproval(
        test_db_session, org_id=test_org.id, agent_id="", conversation_id="",
        tool_name="calculator", args={},
    )


async def test_unrelated_tool_not_matched(test_db_session, test_org, test_user):
    test_org.extra_data = {
        "security_policy": {"preapproved_actions": ["calculator"], "updated_by": test_user.id}
    }
    await test_db_session.commit()
    assert not await apply_standing_preapproval(
        test_db_session, org_id=test_org.id, agent_id="", conversation_id="",
        tool_name="send_email", args={},
    )


async def test_agent_uses_standing_preapproval(test_db_session, test_org, test_user, monkeypatch):
    from aios.core.agent import AgentRuntime
    from aios.db.models import Agent, Conversation

    agent = Agent(
        org_id=test_org.id, name="t", status="active", tools=["calculator"],
        llm_config={"model": "x"}, governance_config={"autonomy": "ask_tools"},
    )
    test_db_session.add(agent)
    await test_db_session.commit()
    await test_db_session.refresh(agent)

    conv = Conversation(org_id=test_org.id, channel="test", external_id="x", agent_id=agent.id)
    test_db_session.add(conv)
    await test_db_session.commit()
    await test_db_session.refresh(conv)

    runtime = AgentRuntime(agent)
    runtime.MAX_ITERATIONS = 4

    calls = {"llm": 0}

    async def _fake_stream(messages, model, temperature, max_tokens, tools=None):
        calls["llm"] += 1
        if calls["llm"] == 1:
            yield {
                "type": "tool_call",
                "tool_calls": [
                    {
                        "id": "1",
                        "type": "function",
                        "function": {"name": "calculator", "arguments": '{"expression": "1+1"}'},
                    }
                ],
            }
            yield {"type": "done"}
        else:
            yield {"type": "token", "content": "done"}
            yield {"type": "done"}

    monkeypatch.setattr(runtime, "_llm_chat_stream", _fake_stream)

    seen = {}

    async def _fake_standing(db, *, org_id, agent_id, conversation_id, tool_name, args, requested_by=""):
        seen.update(
            org_id=org_id, agent_id=agent_id, conversation_id=conversation_id,
            tool_name=tool_name, args=args, requested_by=requested_by,
        )
        return "standing-1"

    monkeypatch.setattr("aios.core.approval.apply_standing_preapproval", _fake_standing)

    async def _fake_verify(db, **kwargs):
        seen["verify_kwargs"] = kwargs
        from types import SimpleNamespace

        return SimpleNamespace(ok=True, reason="", proof=object())

    monkeypatch.setattr("aios.core.approval_evidence.verify_and_consume_approval", _fake_verify)

    executed = {}

    async def _fake_exec(name, args, **kwargs):
        executed.update(name=name, args=args, kwargs=kwargs)
        return "2"

    monkeypatch.setattr(runtime.tool_engine, "execute", _fake_exec)

    out = await runtime.run(conv.id, "calc", test_db_session)
    assert out
    assert seen["org_id"] == test_org.id
    assert seen["agent_id"] == agent.id
    assert seen["conversation_id"] == conv.id
    assert seen["tool_name"] == "calculator"
    assert seen["args"] == {"expression": "1+1"}
    assert executed["name"] == "calculator"
    verify_kwargs = seen["verify_kwargs"]
    assert verify_kwargs["approval_action_id"] == "standing-1"
    assert verify_kwargs["expected_tool_name"] == "calculator"


def test_agent_tool_preapproval_normalization_keeps_scope():
    from aios.api.security import _normalized_agent_tool_preapprovals

    rec = _normalized_agent_tool_preapprovals(
        [{"tool_name": "calculator", "match": {"expression": "1+1"}, "id": "calc-1"}]
    )[0]
    assert rec["kind"] == "agent_tool"
    assert rec["action"] == "calculator"
    assert rec["approved"] is True
    assert rec["match"] == {"expression": "1+1"}
    assert rec["id"] == "calc-1"


async def test_agent_tool_preapprovals_api_founder_scope(auth_client, test_org, test_user, test_db_session):
    test_org.extra_data = {**(test_org.extra_data or {}), "founder_user_id": test_user.id}
    await test_db_session.commit()

    resp = await auth_client.put(
        "/api/security/preapprovals/agent-tools",
        json={
            "approvals": [
                {
                    "tool_name": "send_email",
                    "match": {"to": ["a@example.com"]},
                    "id": "scope-1",
                }
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    approvals = resp.json()["approvals"]
    agent_rules = [r for r in approvals if r.get("kind") == "agent_tool"]
    assert len(agent_rules) == 1
    assert agent_rules[0]["action"] == "send_email"
    assert agent_rules[0]["match"] == {"to": ["a@example.com"]}

    match_id = await apply_standing_preapproval(
        test_db_session, org_id=test_org.id, agent_id="", conversation_id="",
        tool_name="send_email", args={"to": ["a@example.com"], "subject": "x"},
    )
    assert match_id
    assert not await apply_standing_preapproval(
        test_db_session, org_id=test_org.id, agent_id="", conversation_id="",
        tool_name="send_email", args={"to": ["evil@example.com"], "subject": "x"},
    )


async def test_agent_discards_minted_standing_approval_when_verification_fails(
    test_db_session, test_org, test_user, monkeypatch
):
    from sqlalchemy import select

    from aios.core.agent import AgentRuntime
    from aios.db.models import Agent, Conversation, PendingAction

    agent = Agent(
        org_id=test_org.id, name="t", status="active", tools=["calculator"],
        llm_config={"model": "x"}, governance_config={"autonomy": "ask_tools"},
    )
    test_db_session.add(agent)
    await test_db_session.commit()
    await test_db_session.refresh(agent)
    conv = Conversation(org_id=test_org.id, channel="test", external_id="x2", agent_id=agent.id)
    test_db_session.add(conv)
    await test_db_session.commit()
    await test_db_session.refresh(conv)

    test_org.extra_data = {
        "security_policy": {"preapproved_actions": ["calculator"], "updated_by": test_user.id}
    }
    await test_db_session.commit()

    runtime = AgentRuntime(agent)
    runtime.MAX_ITERATIONS = 4
    calls = {"n": 0}

    async def _fake_stream(messages, model, temperature, max_tokens, tools=None):
        calls["n"] += 1
        if calls["n"] == 1:
            yield {"type": "tool_call", "tool_calls": [{"id": "1", "type": "function",
                   "function": {"name": "calculator", "arguments": '{"expression":"1+1"}'}}]}
            yield {"type": "done"}
        else:
            yield {"type": "done"}

    monkeypatch.setattr(runtime, "_llm_chat_stream", _fake_stream)

    async def _reject_verify(db, **kwargs):
        from types import SimpleNamespace
        return SimpleNamespace(ok=False, reason="forced verification failure", proof=None)

    monkeypatch.setattr("aios.core.approval_evidence.verify_and_consume_approval", _reject_verify)

    async def _fake_exec(name, args, **kwargs):
        raise AssertionError("must not execute when verification fails")

    monkeypatch.setattr(runtime.tool_engine, "execute", _fake_exec)

    await runtime.run(conv.id, "calc", test_db_session)

    leftovers = (
        await test_db_session.execute(
            select(PendingAction).where(
                PendingAction.org_id == test_org.id,
                PendingAction.tool_name == "calculator",
            )
        )
    ).scalars().all()
    assert not [r for r in leftovers if r.id != ""], leftovers
