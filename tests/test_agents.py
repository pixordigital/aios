"""Agent tests."""

from httpx import AsyncClient


class TestAgents:
    """Agent CRUD tests."""

    async def test_create_agent(self, auth_client: AsyncClient):
        """Test agent creation."""
        response = await auth_client.post(
            "/api/agents",
            json={
                "name": "Test Agent",
                "agent_type": "custom",
                "system_prompt": "You are a helpful assistant",
                "llm_config": {
                    "model": "openai/gpt-4o-mini",
                    "temperature": 0.7,
                    "max_tokens": 4096
                },
                "tools": ["web_search"],
                "memory_config": {
                    "short_term": {"max_messages": 50},
                    "long_term": {"enabled": True, "top_k": 5},
                    "episodic": {"enabled": True, "summarize_after": 10}
                }
            }
        )
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Test Agent"
        assert data["agent_type"] == "custom"
        assert "id" in data

    async def test_list_agents(self, auth_client: AsyncClient):
        """Test listing agents."""
        # Create an agent first
        await auth_client.post(
            "/api/agents",
            json={
                "name": "List Test Agent",
                "agent_type": "custom",
                "system_prompt": "Test"
            }
        )
        response = await auth_client.get("/api/agents")
        assert response.status_code == 200
        data = response.json()
        assert "items" in data
        assert isinstance(data["items"], list)
        assert len(data["items"]) >= 1

    async def test_get_agent(self, auth_client: AsyncClient):
        """Test getting a single agent."""
        # Create agent
        create_resp = await auth_client.post(
            "/api/agents",
            json={"name": "Get Test", "agent_type": "custom"}
        )
        agent_id = create_resp.json()["id"]

        response = await auth_client.get(f"/api/agents/{agent_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == agent_id
        assert data["name"] == "Get Test"

    async def test_update_agent(self, auth_client: AsyncClient):
        """Test updating an agent."""
        create_resp = await auth_client.post(
            "/api/agents",
            json={"name": "Original", "agent_type": "custom"}
        )
        agent_id = create_resp.json()["id"]

        response = await auth_client.put(
            f"/api/agents/{agent_id}",
            json={"name": "Updated Name", "llm_config": {"temperature": 0.5}}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Updated Name"
        assert data["llm_config"]["temperature"] == 0.5

    async def test_autonomy_gate_requires_contract_and_supervision(self, auth_client: AsyncClient):
        """Explicit autonomous grant needs written contract + supervised evidence."""
        resp = await auth_client.post(
            "/api/agents",
            json={"name": "No Contract", "agent_type": "custom", "governance_config": {"autonomy": "autonomous"}},
        )
        assert resp.status_code == 422

        contract = {
            "scope": "answer product questions",
            "hard_rules": "never invent limits",
            "allowed_data": "public docs",
            "irreversible_actions": "none",
            "transfer_phrase": "falo com humano",
        }
        resp = await auth_client.post(
            "/api/agents",
            json={
                "name": "Gated Agent",
                "agent_type": "custom",
                "governance_config": {
                    "autonomy": "autonomous",
                    "permission_contract": contract,
                    "supervision": {"runs_completed": 2, "approved_by": "founder"},
                },
            },
        )
        assert resp.status_code == 200

        draft = await auth_client.post(
            "/api/agents",
            json={"name": "Draft Agent", "agent_type": "custom", "governance_config": {"autonomy": "draft"}},
        )
        assert draft.status_code == 200
        draft_id = draft.json()["id"]

        resp = await auth_client.put(
            f"/api/agents/{draft_id}",
            json={"governance_config": {"autonomy": "autonomous", "permission_contract": contract}},
        )
        assert resp.status_code == 422

    async def test_delete_agent(self, auth_client: AsyncClient):
        """Test deleting an agent."""
        create_resp = await auth_client.post(
            "/api/agents",
            json={"name": "To Delete", "agent_type": "custom"}
        )
        agent_id = create_resp.json()["id"]

        response = await auth_client.delete(f"/api/agents/{agent_id}")
        assert response.status_code == 200
        assert response.json()["ok"] is True

        # Verify deleted
        get_resp = await auth_client.get(f"/api/agents/{agent_id}")
        assert get_resp.status_code == 404

    async def test_deploy_agent(self, auth_client: AsyncClient):
        """Test deploying an agent."""
        create_resp = await auth_client.post(
            "/api/agents",
            json={"name": "Deploy Test", "agent_type": "custom"}
        )
        agent_id = create_resp.json()["id"]

        response = await auth_client.post(f"/api/agents/{agent_id}/deploy")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "active"

    async def test_stop_agent(self, auth_client: AsyncClient):
        """Test stopping an agent."""
        create_resp = await auth_client.post(
            "/api/agents",
            json={"name": "Stop Test", "agent_type": "custom"}
        )
        agent_id = create_resp.json()["id"]

        # Deploy first
        await auth_client.post(f"/api/agents/{agent_id}/deploy")

        # Stop
        response = await auth_client.post(f"/api/agents/{agent_id}/stop")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "draft"

    async def test_unauthorized_access(self, async_client: AsyncClient):
        """Test that unauthenticated requests fail."""
        response = await async_client.get("/api/agents")
        assert response.status_code == 401

class TestAgentArchiveReduction:
    """DELETE soft-archives (no FK break); list excludes archived by default."""

    async def test_delete_archives_and_reduces_count(self, auth_client: AsyncClient):
        created = await auth_client.post(
            "/api/agents", json={"name": "Scratch Safe", "agent_type": "custom", "system_prompt": "x",
                                 "llm_config": {"model": "openai/gpt-4o-mini", "temperature": 0.7}}
        )
        agent_id = created.json()["id"]
        before = (await auth_client.get("/api/agents")).json()["total"]

        resp = await auth_client.delete(f"/api/agents/{agent_id}")
        assert resp.status_code == 200, resp.text
        assert resp.json().get("status") == "archived"

        after = (await auth_client.get("/api/agents")).json()
        assert after["total"] == before - 1
        assert agent_id not in {i["id"] for i in after["items"]}

        # Reversible + still present when include_archived=true; archived = no model assigned
        with_archived = (await auth_client.get("/api/agents?include_archived=true")).json()
        assert with_archived["total"] == before
        assert agent_id in {i["id"] for i in with_archived["items"]}
        archived_item = next(i for i in with_archived["items"] if i["id"] == agent_id)
        assert not (archived_item.get("llm_config") or {}).get("model")

    async def test_put_activation_requires_model(self, auth_client: AsyncClient):
        """PUT status->active is the unprobed activation path: modelless
        activation (or clearing the model of an active agent) is 422;
        assign+activate in one PUT works (owner unarchive flow)."""
        created = await auth_client.post(
            "/api/agents", json={"name": "Modelless Safe", "agent_type": "custom", "system_prompt": "x",
                                 "llm_config": {"temperature": 0.7}}
        )
        agent_id = created.json()["id"]

        blocked = await auth_client.put(f"/api/agents/{agent_id}", json={"status": "active"})
        assert blocked.status_code == 422
        item = next(i for i in (await auth_client.get("/api/agents?include_archived=true")).json()["items"]
                    if i["id"] == agent_id)
        assert item["status"] != "active"

        ok = await auth_client.put(
            f"/api/agents/{agent_id}",
            json={"status": "active", "llm_config": {"model": "openai/gpt-4o-mini"}},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "active"
        assert ok.json()["llm_config"]["model"] == "openai/gpt-4o-mini"
        assert ok.json()["llm_config"]["temperature"] == 0.7  # merge kept prior keys

        cleared = await auth_client.put(
            f"/api/agents/{agent_id}", json={"llm_config": {"model": ""}})
        assert cleared.status_code == 422

    async def test_create_agent_duplicate_name_conflicts(self, auth_client: AsyncClient):
        payload = {
            "name": "Dup Name Agent", "agent_type": "custom",
            "system_prompt": "hi",
            "llm_config": {"model": "openai/gpt-4o-mini", "temperature": 0.7, "max_tokens": 4096},
            "tools": [], "memory_config": {},
        }
        first = await auth_client.post("/api/agents", json=payload)
        assert first.status_code == 200
        second = await auth_client.post("/api/agents", json=payload)
        assert second.status_code == 409

    async def test_db_unique_org_name_constraint(self, test_db_session, test_org, second_org):
        """DB backstop (uq_agents_org_name): same name+org rejected even when
        bypassing app-layer checks; same name in another org is fine."""
        import pytest
        from sqlalchemy.exc import IntegrityError

        from aios.db.models import Agent

        org1_id, org2_id = test_org.id, second_org.id  # capture before expiry

        def _mk(org_id):
            return Agent(org_id=org_id, name="Constraint Agent", agent_type="custom",
                         llm_config={}, system_prompt="p", tools=[], status="active")

        test_db_session.add(_mk(org1_id))
        await test_db_session.commit()
        test_db_session.add(_mk(org1_id))
        with pytest.raises(IntegrityError):
            await test_db_session.commit()
        await test_db_session.rollback()
        test_db_session.add(_mk(org2_id))
        await test_db_session.commit()
