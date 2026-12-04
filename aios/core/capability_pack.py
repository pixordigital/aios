"""Capability pack manifest: missions + workflows + KPIs + autonomy + integrations + tests.

One pack is one installable, self-validating unit. The manifest is the contract;
installation projects it into missions (which carry ICM stage contracts) and the
org autonomy policy. Caller owns commit; rollback undoes the last install.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select

from aios.db.models import Organization
from aios.governance.mission import (
    Mission,
    MissionSpec,
    MissionTaskSpec,
    create_mission,
    transition_mission,
)
from aios.governance.ocp import set_ocp_policy

PACK_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
CAPABILITY_PACK_INSTALLS_KEY = "capability_pack_installs"


class CapabilityPackValidationError(ValueError):
    """Raised when a capability pack is missing, malformed, or unsafe."""

    def __init__(self, message: str, *, pack_id: str | None = None):
        self.pack_id = pack_id
        super().__init__(f"{pack_id}: {message}" if pack_id else message)


class CapabilityPackMission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mission_key: str = Field(min_length=1, max_length=100)
    title: str = Field(default="", max_length=255)
    objective: str = Field(min_length=1, max_length=255)
    stage_contracts: list[str] = Field(default_factory=list, max_length=32)


class CapabilityPackWorkflow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(min_length=1, max_length=128)
    stages: list[str] = Field(default_factory=list, max_length=32)


class CapabilityPackKpi(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=64)
    metric: str = Field(min_length=1, max_length=64)
    target: str = Field(default="", max_length=64)


class CapabilityPackAutonomy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = Field(min_length=1, max_length=32)
    required_for: list[str] = Field(default_factory=list, max_length=128)


class CapabilityPackIntegration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration: str = Field(min_length=1, max_length=128)
    required: bool = True
    credential_env: str | None = Field(default=None, max_length=128)


class CapabilityPackSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pack_id: str = Field(pattern=PACK_ID_RE.pattern)
    version: str = Field(default="1.0.0", pattern=SEMVER_RE.pattern)
    description: str = Field(default="", max_length=2000)
    missions: list[CapabilityPackMission] = Field(min_length=1, max_length=64)
    workflows: list[CapabilityPackWorkflow] = Field(default_factory=list, max_length=64)
    kpis: list[CapabilityPackKpi] = Field(default_factory=list, max_length=128)
    autonomy: CapabilityPackAutonomy
    integrations: list[CapabilityPackIntegration] = Field(default_factory=list, max_length=128)
    tests: list[str] = Field(default_factory=list, max_length=256)

    @model_validator(mode="after")
    def _validate(self) -> "CapabilityPackSpec":
        mission_keys = [m.mission_key for m in self.missions]
        if len(mission_keys) != len(set(mission_keys)):
            raise ValueError(f"capability pack mission keys must be unique: {mission_keys}")
        workflow_ids = [w.workflow_id for w in self.workflows]
        if len(workflow_ids) != len(set(workflow_ids)):
            raise ValueError(f"capability pack workflow ids must be unique: {workflow_ids}")
        stage_refs: list[str] = [
            stage
            for mission in self.missions
            for stage in mission.stage_contracts
        ]
        for stage in stage_refs:
            if not re.match(r"^[a-z][a-z0-9_-]{1,63}$", stage or ""):
                raise ValueError(f"capability pack stage contract invalid: {stage!r}")
        return self


def capability_pack_fingerprint(spec: CapabilityPackSpec) -> str:
    """Stable SHA-256 over the canonical capability pack manifest."""
    canonical = json.dumps(
        spec.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_capability_pack(
    spec: CapabilityPackSpec | dict[str, Any] | str | Path,
) -> CapabilityPackSpec:
    """Strict capability pack validation; fail closed with a pack-scoped error."""
    validated: CapabilityPackSpec
    if isinstance(spec, CapabilityPackSpec):
        validated = spec
    elif isinstance(spec, dict):
        try:
            validated = CapabilityPackSpec.model_validate(spec)
        except ValidationError as exc:
            raise CapabilityPackValidationError(str(exc)) from exc
    elif isinstance(spec, (str, Path)):
        try:
            validated = CapabilityPackSpec.model_validate_json(Path(spec).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CapabilityPackValidationError(f"cannot load capability pack: {exc}") from exc
    else:
        raise CapabilityPackValidationError("capability pack must be a CapabilityPackSpec or mapping")
    if not validated.pack_id or not validated.version:
        raise CapabilityPackValidationError("capability pack id/version missing", pack_id=None)
    return validated


async def install_capability_pack(
    db,
    spec: CapabilityPackSpec | dict[str, Any] | str | Path,
    *,
    org: Any,
    actor_id: str,
    actor_type: str = "human",
) -> dict[str, Any]:
    """Install a validated capability pack: missions with ICM stage contracts + autonomy policy.

    No commit here: callers decide. Rollback undoes the last install of a pack.
    """
    validated = validate_capability_pack(spec)
    missions_created: list[dict[str, Any]] = []
    for mission in validated.missions:
        tasks = [
            MissionTaskSpec(
                key=f"stage-{index}",
                name=stage,
                kind="agent",
                stage_contract=stage,
            )
            for index, stage in enumerate(mission.stage_contracts)
        ]
        mission_spec = MissionSpec(
            org_slug=org.slug,
            title=mission.title or mission.mission_key,
            objective=mission.objective,
            tasks=tasks,
        )
        created = await create_mission(db, mission_spec, actor_id, org_id=org.id, actor_type=actor_type)
        missions_created.append(
            {
                "mission_key": mission.mission_key,
                "mission_id": created.id,
                "tasks": [task.key for task in tasks],
            }
        )

    org.extra_data = set_ocp_policy(org.extra_data, strict_default_deny=True)
    prior_extra = org.extra_data if isinstance(org.extra_data, dict) else {}
    ocp = dict(prior_extra.get("ocp") or {})
    prior_autonomy_mode = str(ocp.get("capability_pack_autonomy") or "")
    ocp["capability_pack_autonomy"] = validated.autonomy.mode
    extra = dict(org.extra_data or {})
    extra["ocp"] = ocp
    installs = [
        entry
        for entry in (extra.get(CAPABILITY_PACK_INSTALLS_KEY) or [])
        if isinstance(entry, dict)
    ]
    installs = [
        entry
        for entry in installs
        if not (
            str(entry.get("pack_id") or "") == validated.pack_id
            and str(entry.get("version") or "") == validated.version
        )
    ]
    installs.append(
        {
            "pack_id": validated.pack_id,
            "version": validated.version,
            "fingerprint": capability_pack_fingerprint(validated),
            "autonomy_mode": validated.autonomy.mode,
            "missions": missions_created,
            "prior_autonomy_mode": prior_autonomy_mode,
        }
    )
    org.extra_data = {**extra, CAPABILITY_PACK_INSTALLS_KEY: installs}
    fingerprint = capability_pack_fingerprint(validated)

    return {
        "pack_id": validated.pack_id,
        "version": validated.version,
        "fingerprint": fingerprint,
        "missions_created": missions_created,
        "autonomy_mode": validated.autonomy.mode,
        "kpis": len(validated.kpis),
        "integrations_required": [i.integration for i in validated.integrations],
        "tests": list(validated.tests),
    }


async def rollback_capability_pack(
    db,
    org_slug: str,
    *,
    pack_id: str,
    version: str | None = None,
    actor_id: str = "",
) -> dict[str, Any]:
    """Undo the latest install of a capability pack. Caller owns the commit."""
    org = (
        await db.execute(select(Organization).where(Organization.slug == org_slug))
    ).scalars().first()
    if org is None:
        raise ValueError(f"unknown organization slug: {org_slug!r}")

    extra = dict(org.extra_data or {})
    installs = [
        entry
        for entry in (extra.get(CAPABILITY_PACK_INSTALLS_KEY) or [])
        if isinstance(entry, dict)
    ]
    candidates = [
        entry
        for entry in installs
        if str(entry.get("pack_id") or "") == pack_id
        and (version is None or str(entry.get("version") or "") == str(version))
    ]
    if not candidates:
        return {"ok": False, "pack_id": pack_id, "reason": "no_matching_install"}
    entry = candidates[-1]

    cancelled: list[str] = []
    for mission_ref in entry.get("missions") or []:
        mission = await db.get(Mission, str(mission_ref.get("mission_id") or ""))
        if mission is None:
            continue
        try:
            transition_mission(
                mission,
                "cancelled",
                actor_type="human",
                actor_id=actor_id,
                reason=f"capability pack {pack_id} rolled back",
            )
        except Exception:
            pass
        cancelled.append(str(mission_ref.get("mission_key") or mission.id))

    ocp = dict(extra.get("ocp") or {})
    if str(entry.get("prior_autonomy_mode") or ""):
        ocp["capability_pack_autonomy"] = str(entry.get("prior_autonomy_mode"))
    else:
        ocp.pop("capability_pack_autonomy", None)
    extra["ocp"] = ocp
    extra[CAPABILITY_PACK_INSTALLS_KEY] = [e for e in installs if e is not entry]
    org.extra_data = extra

    return {
        "ok": True,
        "pack_id": pack_id,
        "version": entry.get("version"),
        "missions_cancelled": cancelled,
        "autonomy_mode": entry.get("autonomy_mode"),
    }
