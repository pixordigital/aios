"""Batch 6.3/6.4: capability pack manifest validation, install, rollback."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from aios.core.capability_pack import (
    CAPABILITY_PACK_INSTALLS_KEY,
    CapabilityPackValidationError,
    capability_pack_fingerprint,
    install_capability_pack,
    rollback_capability_pack,
    validate_capability_pack,
)
from aios.governance.mission import Mission, MISSION_STATES, load_mission_tasks


def _spec(**overrides) -> dict:
    base = {
        "pack_id": "arops",
        "version": "1.0.0",
        "description": "Automotive revenue operations pilot pack",
        "missions": [
            {
                "mission_key": "ar_lead_lifecycle",
                "title": "Automotive lead lifecycle",
                "objective": "Qualify, engage and follow up automotive leads",
                "stage_contracts": ["company_research", "outbound_engage"],
            }
        ],
        "workflows": [{"workflow_id": "ar_outbound", "stages": ["outbound_engage"]}],
        "kpis": [{"key": "lead_response_time", "metric": "median_hours", "target": "24"}],
        "autonomy": {"mode": "assist", "required_for": ["*"]},
        "integrations": [
            {
                "integration": "whatsapp_evolution",
                "required": True,
                "credential_env": "WHATSAPP_EVO_API_URL",
            }
        ],
        "tests": ["tests/test_mission_orchestrator.py"],
    }
    base.update(overrides)
    return base


def test_valid_capability_pack_passes_validation():
    spec = validate_capability_pack(_spec())
    assert spec.pack_id == "arops"
    assert spec.version == "1.0.0"
    assert len(spec.missions) == 1
    assert spec.missions[0].stage_contracts == ["company_research", "outbound_engage"]


def test_fingerprint_is_stable_for_equal_specs():
    first = capability_pack_fingerprint(validate_capability_pack(_spec()))
    second = capability_pack_fingerprint(validate_capability_pack(_spec()))
    assert first == second
    assert re.fullmatch(r"[a-f0-9]{64}", first)


def test_fingerprint_changes_with_autonomy():
    without = capability_pack_fingerprint(
        validate_capability_pack(_spec(autonomy={"mode": "assist", "required_for": ["*"]}))
    )
    with_strict = capability_pack_fingerprint(
        validate_capability_pack(_spec(autonomy={"mode": "strict", "required_for": ["*"]}))
    )
    assert without != with_strict


def test_invalid_stage_contract_rejected():
    with pytest.raises(CapabilityPackValidationError):
        validate_capability_pack(_spec(missions=[{
            "mission_key": "ar_lead_lifecycle",
            "objective": "Qualify leads",
            "stage_contracts": ["Bad_Stage"],
        }]))


def test_duplicate_mission_keys_rejected():
    with pytest.raises(CapabilityPackValidationError):
        validate_capability_pack(_spec(missions=[
            {"mission_key": "dup", "objective": "First", "stage_contracts": ["a"]},
            {"mission_key": "dup", "objective": "Second", "stage_contracts": ["b"]},
        ]))


def test_missing_mission_objective_rejected():
    with pytest.raises(CapabilityPackValidationError):
        validate_capability_pack(_spec(missions=[{"mission_key": "no_objective", "stage_contracts": []}]))


@pytest.mark.asyncio
async def test_install_creates_mission_and_sets_autonomy(test_session, test_org, test_user):
    receipt = await install_capability_pack(
        test_session, _spec(), org=test_org, actor_id=test_user.id
    )
    await test_session.commit()

    assert receipt["pack_id"] == "arops"
    assert receipt["version"] == "1.0.0"
    assert len(receipt["missions_created"]) == 1
    assert receipt["missions_created"][0]["tasks"] == ["stage-0", "stage-1"]
    assert receipt["autonomy_mode"] == "assist"
    assert re.fullmatch(r"[a-f0-9]{64}", receipt["fingerprint"])


@pytest.mark.asyncio
async def test_install_records_and_rollback_cancels_mission(test_session, test_org, test_user):
    receipt = await install_capability_pack(
        test_session, _spec(), org=test_org, actor_id=test_user.id
    )
    await test_session.commit()

    installs = (
        test_org.extra_data.get(CAPABILITY_PACK_INSTALLS_KEY) or []
        if isinstance(test_org.extra_data, dict)
        else []
    )
    assert len(installs) == 1
    assert installs[0]["pack_id"] == "arops"
    assert installs[0]["version"] == "1.0.0"
    assert installs[0]["autonomy_mode"] == "assist"

    ocp = test_org.extra_data.get("ocp") or {}
    assert ocp.get("strict_default_deny") is True
    assert ocp.get("capability_pack_autonomy") == "assist"

    rollback = await rollback_capability_pack(
        test_session, test_org.slug, pack_id="arops", actor_id=test_user.id
    )
    await test_session.commit()

    assert rollback["ok"] is True
    assert rollback["missions_cancelled"] == ["ar_lead_lifecycle"]

    missions = (
        await test_session.execute(
            select(Mission).where(Mission.org_id == test_org.id)
        )
    ).scalars().all()
    assert len(missions) == 1
    assert missions[0].state == "cancelled"
    assert missions[0].state in MISSION_STATES

    installs_after = (
        test_org.extra_data.get(CAPABILITY_PACK_INSTALLS_KEY) or []
        if isinstance(test_org.extra_data, dict)
        else []
    )
    assert installs_after == []

    again = await rollback_capability_pack(test_session, test_org.slug, pack_id="arops")
    assert again["ok"] is False
