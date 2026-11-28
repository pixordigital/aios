"""HITL agent-pack activation projects an org_pack into a live organization."""

import copy
import hashlib
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from aios.api.agent_packs import apply_agent_pack_activation
from aios.api.auth import _hash_password
from aios.core.agent_pack import (
    _canonical_payload,
    _checksum_fingerprint,
    manifest_fingerprint,
    validate_agent_pack,
)
from aios.db.models import Agent, AgentKnowledge, AgentPack, AgentPackActivation, PendingAction, User
from aios.governance.ocp import AuthorityGrant, Department
from tests.test_agent_packs_api import _auth_client_for_user, _manifest


def _org_pack(org_slug: str, coordinator_user_id: str) -> dict:
    return {
        "org_slug": org_slug,
        "coordinator_user_id": coordinator_user_id,
        "departments": [
            {"slug": "executive-secretary", "name": "Executive secretary"},
            {"slug": "commercial", "name": "Commercial"},
        ],
        "agents": [{
            "name": "sales-sdr",
            "department": "commercial",
            "title": "SDR",
            "system_prompt": "Qualify leads.",
        }],
        "documents": [
            {"scope": "org", "title": "Company rules", "content": "No external sends without approval."},
            {"scope": "agent", "agent": "sales-sdr", "title": "Lead SOP", "content": "Qualify fit and budget."},
        ],
    }


def _manifest_with_org_pack(pack_key: str, org_pack: dict) -> dict:
    data = _manifest(pack_key=pack_key)
    data["provenance"]["checksum_sha256"] = None
    data["org_pack"] = org_pack
    m = validate_agent_pack(copy.deepcopy(data))
    data["provenance"]["checksum_sha256"] = _checksum_fingerprint(m)
    validate_agent_pack(copy.deepcopy(data))
    return data


async def _install_and_request(auth_client, db, pack_key: str, manifest: dict):
    r = await auth_client.post("/api/agent-packs/install", json={"manifest": manifest})
    assert r.status_code == 200, r.text
    out = r.json()
    r = await auth_client.post(
        f"/api/agent-packs/{out['pack']['id']}/activate",
        json={"version_id": out["version"]["id"]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    action = await db.get(PendingAction, body["approval_action"]["id"])
    activation = await db.get(AgentPackActivation, body["activation"]["id"])
    return out["pack"], out["version"], body, action, activation


async def _approve_via_hitl(approve_client_factory, action_id: str, test_org, db):
    """Second admin approves; no self-approval."""
    approver = User(
        email=f"approver-{uuid.uuid4().hex[:10]}@example.test",
        hashed_password=_hash_password("testpass123"),
        org_id=test_org.id,
        role="admin",
    )
    db.add(approver)
    await db.commit()
    await db.refresh(approver)
    client = await approve_client_factory(approver, test_org)
    r = await client.post(f"/api/approvals/{action_id}/approve")
    await client.aclose()
    return r


async def _approve_in_db(db, action_id: str, test_org):
    """Mark action approved without the HTTP post-hook; exercise apply directly."""
    approver = User(
        email=f"approver-{uuid.uuid4().hex[:10]}@example.test",
        hashed_password=_hash_password("testpass123"),
        org_id=test_org.id,
        role="admin",
    )
    db.add(approver)
    await db.commit()
    fresh = (
        await db.execute(
            select(PendingAction)
            .where(PendingAction.id == action_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    fresh.status = "approved"
    fresh.decided_by = approver.id
    fresh.decided_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
    return fresh


async def _counts(db, org_id: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for key, model in (
        ("departments", Department),
        ("agents", Agent),
        ("grants", AuthorityGrant),
        ("docs", AgentKnowledge),
    ):
        out[key] = len((await db.execute(select(model).where(model.org_id == org_id))).scalars().all())
    return out


@pytest.mark.asyncio
async def test_activation_projects_org_pack_into_org(
    test_db_session, auth_client, test_org, test_user
):
    coordinator = User(
        email=f"coord-{uuid.uuid4().hex[:10]}@example.test",
        hashed_password=_hash_password("testpass123"),
        org_id=test_org.id,
        role="admin",
    )
    test_db_session.add(coordinator)
    await test_db_session.commit()
    await test_db_session.refresh(coordinator)

    manifest = _manifest_with_org_pack(
        "project-org", _org_pack(test_org.slug, coordinator.id)
    )
    pack, version, body, action, activation = await _install_and_request(
        auth_client, test_db_session, "project-org", manifest
    )
    assert activation.status == "requested"
    assert await _counts(test_db_session, test_org.id) == {
        "departments": 0, "agents": 0, "grants": 0, "docs": 0,
    }

    r = await _approve_via_hitl(
        _auth_client_for_user, action.id, test_org, test_db_session
    )
    assert r.status_code == 200, r.text
    assert r.json()["apply"]["ok"] is True

    fresh_activation = await test_db_session.get(AgentPackActivation, activation.id)
    fresh_pack = await test_db_session.get(AgentPack, pack["id"])
    assert fresh_activation.status == "active"
    assert fresh_pack.active_version_id == version["id"]
    assert await _counts(test_db_session, test_org.id) == {
        "departments": 2, "agents": 1, "grants": 2, "docs": 2,
    }
    projection = fresh_activation.extra_data["org_pack_projection"]
    assert projection["org"] == test_org.slug
    assert projection["departments_created"] == 2
    assert projection["agents_created"] == 1
    assert projection["grants_created"] == 2
    assert projection["documents_created"] == 2


@pytest.mark.asyncio
async def test_reapplying_active_activation_does_not_duplicate_rows(
    test_db_session, auth_client, test_org
):
    manifest = _manifest_with_org_pack("project-idempotent", _org_pack(test_org.slug, None))
    pack, version, body, action, activation = await _install_and_request(
        auth_client, test_db_session, "project-idempotent", manifest
    )
    r = await _approve_via_hitl(
        _auth_client_for_user, action.id, test_org, test_db_session
    )
    assert r.status_code == 200, r.text
    assert r.json()["apply"]["ok"] is True
    before = await _counts(test_db_session, test_org.id)
    assert before["departments"] == 2

    fresh = (
        await test_db_session.execute(
            select(PendingAction)
            .where(PendingAction.id == action.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    result = await apply_agent_pack_activation(test_db_session, fresh)
    assert result["ok"] is True
    assert result["idempotent"] is True
    assert await _counts(test_db_session, test_org.id) == before
    assert (await test_db_session.get(AgentPack, pack["id"])).active_version_id == version["id"]


@pytest.mark.asyncio
async def test_org_slug_mismatch_fails_before_cas(test_db_session, auth_client, test_org):
    org_id = test_org.id
    manifest = _manifest_with_org_pack(
        "project-mismatch", _org_pack("other-org", None)
    )
    pack, version, body, action, activation = await _install_and_request(
        auth_client, test_db_session, "project-mismatch", manifest
    )
    fresh_action = await _approve_in_db(test_db_session, action.id, test_org)
    result = await apply_agent_pack_activation(test_db_session, fresh_action)
    assert result["ok"] is False
    assert result["reason"] == "org_pack_org_mismatch"

    fresh_activation = await test_db_session.get(AgentPackActivation, activation.id)
    assert fresh_activation.status == "failed"
    assert "org_pack_org_mismatch" in fresh_activation.error
    assert (await test_db_session.get(AgentPack, pack["id"])).active_version_id is None
    assert await _counts(test_db_session, org_id) == {
        "departments": 0, "agents": 0, "grants": 0, "docs": 0,
    }


@pytest.mark.asyncio
async def test_activation_without_org_pack_unchanged(
    test_db_session, auth_client, test_org
):
    pack, version, body, action, activation = await _install_and_request(
        auth_client, test_db_session, "plain-pack", _manifest(pack_key="plain-pack")
    )
    r = await _approve_via_hitl(
        _auth_client_for_user, action.id, test_org, test_db_session
    )
    assert r.status_code == 200, r.text
    assert r.json()["apply"]["ok"] is True

    fresh_activation = await test_db_session.get(AgentPackActivation, activation.id)
    assert fresh_activation.status == "active"
    assert (await test_db_session.get(AgentPack, pack["id"])).active_version_id == version["id"]
    assert "org_pack_projection" not in fresh_activation.extra_data
    assert await _counts(test_db_session, test_org.id) == {
        "departments": 0, "agents": 0, "grants": 0, "docs": 0,
    }


def test_legacy_manifest_checksum_and_fingerprint_unchanged():
    data = _manifest(pack_key="legacy-pack")
    m = validate_agent_pack(copy.deepcopy(data))

    legacy_dump = m.model_dump(mode="json")
    legacy_dump.pop("org_pack")
    expected_fingerprint = hashlib.sha256(
        _canonical_payload(legacy_dump).encode("utf-8")
    ).hexdigest()
    assert manifest_fingerprint(m) == expected_fingerprint

    for field in ("checksum_sha256", "signature"):
        legacy_dump["provenance"][field] = None
    expected_checksum = hashlib.sha256(
        _canonical_payload(legacy_dump).encode("utf-8")
    ).hexdigest()
    data["provenance"]["checksum_sha256"] = expected_checksum
    assert validate_agent_pack(copy.deepcopy(data)).provenance.checksum_sha256 == expected_checksum


@pytest.mark.asyncio
async def test_invalid_org_pack_spec_fails_closed(test_db_session, auth_client, test_org):
    org_id = test_org.id
    spec = _org_pack(test_org.slug, None)
    spec["agents"][0]["actions"] = ["task:read"]  # must include task:transition
    pack, version, body, action, activation = await _install_and_request(
        auth_client, test_db_session, "invalid-org-pack",
        _manifest_with_org_pack("invalid-org-pack", spec),
    )
    fresh_action = await _approve_in_db(test_db_session, action.id, test_org)
    result = await apply_agent_pack_activation(test_db_session, fresh_action)
    assert result["ok"] is False
    assert result["reason"] == "org_pack_projection_failed"

    fresh_activation = await test_db_session.get(AgentPackActivation, activation.id)
    assert fresh_activation.status == "failed"
    assert "org_pack_projection_failed" in fresh_activation.error
    assert (await test_db_session.get(AgentPack, pack["id"])).active_version_id is None
    assert await _counts(test_db_session, org_id) == {
        "departments": 0, "agents": 0, "grants": 0, "docs": 0,
    }
