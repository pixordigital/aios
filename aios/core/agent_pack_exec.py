"""Preview-only exec planning for agent pack CLI contracts.

Operator supplies exact bin/args/cwd/env/timeout as local JSON; no command comes
from a bundle. No subprocess, no writes, no network promise. Real exec stays
blocked until exact CLI contract + second approver are supplied.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aios.core.agent_pack import AgentPackValidationError

ExecTarget = Literal["openclaw", "openbot"]
EXEC_TARGETS: tuple[str, ...] = ("openclaw", "openbot")
BLOCKED_REASON = "EXEC_CONTRACT_REQUIRED"
NETWORK_POLICY = "unspecified/not_promised"
_SHELL_METACHARS = (
    ";", "&", "|", "`", "$", "\n", "\r", "\t", "\0",
    "<", ">", "(", ")", "{", "}", "*", "?", "!", "\\", "'", '"',
)


class ExecConsent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    actor: str = Field(min_length=1, max_length=255)
    bundle_hash: str = Field(min_length=1, max_length=128)
    plan_hash: str = Field(min_length=1, max_length=128)
    exec_plan_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    target: ExecTarget
    target_root: str = Field(min_length=1)
    timestamp: str = Field(min_length=1, max_length=64)
    consent_phrase: str = Field(min_length=1, max_length=255)


def _reject(message: str, *, field: str) -> None:
    raise AgentPackValidationError(message, field=field)


def _absolute_string(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value:
        _reject("must be a non-empty absolute path string", field=field)
    _check_argv(value, field=field)
    path = Path(value)
    if not path.is_absolute():
        _reject("must be an absolute path; relative paths rejected", field=field)
    if ".." in path.parts:
        _reject("must be canonical absolute path; .. rejected", field=field)
    try:
        resolved = path.resolve(strict=False)
        resolved_parent = path.parent.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        _reject(f"cannot resolve path: {exc}", field=field)
    if path.parent != resolved.parent and resolved_parent != resolved.parent:
        _reject("must be canonical absolute path; escaping symlinks rejected", field=field)
    return value


def _check_argv(value: str, *, field: str) -> None:
    for char in _SHELL_METACHARS:
        if char in value:
            _reject(f"shell metacharacter {char!r} rejected in argv", field=field)


def validate_exec_contract(payload: Any, *, target: str | None = None) -> dict[str, Any]:
    """Validate operator JSON only; no defaults, no bundle input, no execution."""
    if not isinstance(payload, dict):
        _reject("exec contract must be a JSON object", field="exec_contract")

    contract_target = payload.get("target")
    if contract_target not in EXEC_TARGETS:
        _reject("target must be one of openclaw, openbot", field="target")
    if target is not None and contract_target != target:
        _reject(
            f"target mismatch: contract={contract_target} requested={target}",
            field="target",
        )

    bin_path = _absolute_string(payload.get("bin"), field="bin")
    _check_argv(bin_path, field="bin")

    args = payload.get("args")
    if not isinstance(args, list) or not args:
        _reject("args must be a non-empty list of strings", field="args")
    if not all(isinstance(arg, str) and arg for arg in args):
        _reject("args must be a non-empty list of strings", field="args")
    for index, arg in enumerate(args):
        _check_argv(arg, field=f"args[{index}]")

    cwd = _absolute_string(payload.get("cwd"), field="cwd")

    env = payload.get("env")
    if not isinstance(env, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in env.items()
    ):
        _reject("env must be an object of string keys and string values", field="env")

    timeout = payload.get("timeout")
    if type(timeout) is not int or timeout <= 0:
        _reject("timeout must be a positive integer", field="timeout")

    return {
        "target": contract_target,
        "bin": bin_path,
        "args": list(args),
        "cwd": cwd,
        "env": dict(env),
        "timeout": timeout,
    }


def load_exec_contract(path: str | Path, *, target: str | None = None) -> dict[str, Any]:
    """Read operator-supplied contract from an absolute local path; no writes."""
    contract_path = Path(_absolute_string(str(path), field="exec_contract"))
    try:
        raw = contract_path.read_text(encoding="utf-8")
    except OSError as exc:
        _reject(f"cannot read exec contract: {exc}", field="exec_contract")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        _reject(f"invalid exec contract JSON: {exc}", field="exec_contract")
    return validate_exec_contract(payload, target=target)


def exec_plan_hash(contract: dict[str, Any]) -> str:
    """Hash canonical normalized contract; env values excluded (redacted)."""
    payload = {
        "target": contract["target"],
        "bin": contract["bin"],
        "args": list(contract["args"]),
        "cwd": contract["cwd"],
        "env_keys": sorted(contract["env"]),
        "timeout": contract["timeout"],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def exec_preview(contract: dict[str, Any]) -> dict[str, Any]:
    """Preview-only payload; never executable, never promises network policy."""
    return {
        "target": contract["target"],
        "executable": False,
        "exec_plan_hash": exec_plan_hash(contract),
        "required_consent_fields": list(ExecConsent.model_fields),
        "argv": [contract["bin"], *contract["args"]],
        "cwd": contract["cwd"],
        "env_keys": sorted(contract["env"]),
        "timeout": contract["timeout"],
        "network_policy": NETWORK_POLICY,
        "blocked_reason": BLOCKED_REASON,
    }
