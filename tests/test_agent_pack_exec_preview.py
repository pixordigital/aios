import ast
import builtins
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from aios.core.agent_pack_cli import build_parser, main as cli_main
from aios.core.agent_pack_exec import ExecConsent, exec_plan_hash

_ROOT = Path(__file__).resolve().parents[1]


def _contract(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "target": "openclaw",
        "bin": "/usr/bin/true",
        "args": ["--plan"],
        "cwd": "/tmp",
        "env": {"API_TOKEN": "super-secret-value-abc"},
        "timeout": 30,
    }
    payload.update(overrides)
    return payload


def _write_contract(tmp_path: Path, payload: dict[str, Any], name: str = "contract.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _run(contract_path: Path, target: str, *flags: str) -> int:
    return cli_main([
        "install-exec",
        "--target", target,
        "--exec-contract", str(contract_path),
        *flags,
    ])


def _snapshot(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in root.rglob("*"):
        rel = str(path.relative_to(root))
        if path.is_dir():
            out[rel] = "<dir>"
        else:
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def test_openbot_accepted_everywhere_and_in_preview(tmp_path: Path, capsys):
    build_parser().parse_args(["inspect", str(tmp_path), "--target", "openbot"])
    build_parser().parse_args([
        "export", "--manifest", str(tmp_path / "m.json"),
        "--target", "openbot", "--output", str(tmp_path / "out"),
    ])
    build_parser().parse_args([
        "install", str(tmp_path), "--target", "openbot",
    ])
    path = _write_contract(tmp_path, _contract(target="openbot"))
    assert _run(path, "openbot") == 0
    assert json.loads(capsys.readouterr().out)["target"] == "openbot"


def test_relative_bin_rejected(tmp_path: Path, capsys):
    path = _write_contract(tmp_path, _contract(bin="bin/true"))
    assert _run(path, "openclaw") == 2
    err = capsys.readouterr().err
    assert "bin" in err
    assert "absolute" in err


@pytest.mark.parametrize("char", [
    ";", "&", "|", "`", "$", "\n", "\r", "\t", "\0",
    "<", ">", "(", ")", "{", "}", "*", "?", "!", "\\", "'", '"',
])
def test_shell_metacharacter_arg_rejected(tmp_path: Path, capsys, char: str):
    path = _write_contract(tmp_path, _contract(args=[f"--flag{char}tail"]))
    assert _run(path, "openclaw") == 2
    assert "metacharacter" in capsys.readouterr().err


def test_dotdot_and_symlink_paths_rejected(tmp_path: Path, capsys):
    dotdot = _write_contract(tmp_path, _contract(bin="/tmp/../usr/bin/true"), "dotdot.json")
    assert _run(dotdot, "openclaw") == 2
    assert "canonical" in capsys.readouterr().err

    linked_bin = tmp_path / "linked-true"
    linked_bin.symlink_to("/usr/bin/true")
    linked = _write_contract(tmp_path, _contract(bin=str(linked_bin)), "linked.json")
    assert _run(linked, "openclaw") == 2
    assert "canonical" in capsys.readouterr().err

    contract_link = tmp_path / "linked-contract.json"
    contract_link.symlink_to("/etc/hostname")
    assert cli_main([
        "install-exec", "--target", "openclaw", "--exec-contract", str(contract_link),
    ]) == 2
    assert "canonical" in capsys.readouterr().err


def test_target_mismatch_rejected(tmp_path: Path, capsys):
    path = _write_contract(tmp_path, _contract(target="openclaw"))
    assert _run(path, "openbot") == 2
    assert "target mismatch" in capsys.readouterr().err


def test_confirm_exec_blocked_no_exec(tmp_path: Path, capsys):
    path = _write_contract(tmp_path, _contract())
    assert _run(path, "openclaw", "--confirm-exec") == 2
    captured = capsys.readouterr()
    assert "EXEC_CONTRACT_REQUIRED" in captured.err
    assert "second approver" in captured.err
    preview = json.loads(captured.out)
    assert preview["executable"] is False
    assert preview["blocked_reason"] == "EXEC_CONTRACT_REQUIRED"
    assert preview["network_policy"] == "unspecified/not_promised"
    assert preview["argv"] == ["/usr/bin/true", "--plan"]
    assert set(preview["required_consent_fields"]) == set(ExecConsent.model_fields)


def test_env_values_redacted(tmp_path: Path, capsys):
    path = _write_contract(tmp_path, _contract())
    assert _run(path, "openclaw") == 0
    out = capsys.readouterr().out
    assert "super-secret-value-abc" not in out
    assert json.loads(out)["env_keys"] == ["API_TOKEN"]


def test_deterministic_exec_plan_hash(tmp_path: Path, capsys):
    first = _contract()
    second = _contract(env={"API_TOKEN": "different-secret"})
    assert exec_plan_hash(first) == exec_plan_hash(second)
    assert exec_plan_hash(first) != exec_plan_hash(_contract(args=["--other"]))

    a = _write_contract(tmp_path, first, "a.json")
    b = _write_contract(tmp_path, second, "b.json")
    assert _run(a, "openclaw") == 0
    hash_a = json.loads(capsys.readouterr().out)["exec_plan_hash"]
    assert _run(b, "openclaw") == 0
    assert json.loads(capsys.readouterr().out)["exec_plan_hash"] == hash_a


def test_no_writes_in_bundle_or_record_dirs(tmp_path: Path, capsys):
    bundle = tmp_path / "bundle"
    records = tmp_path / "records"
    (bundle / "files").mkdir(parents=True)
    records.mkdir()
    (bundle / "files" / "manifest.json").write_text("{}", encoding="utf-8")
    (records / "sentinel.json").write_text("{}", encoding="utf-8")
    path = _write_contract(tmp_path, _contract())
    before_bundle, before_records = _snapshot(bundle), _snapshot(records)

    assert _run(path, "openclaw") == 0
    capsys.readouterr()
    assert _run(path, "openclaw", "--confirm-exec") == 2
    capsys.readouterr()

    assert _snapshot(bundle) == before_bundle
    assert _snapshot(records) == before_records


def test_no_subprocess_import_or_use(tmp_path: Path, monkeypatch, capsys):
    for name in ("agent_pack_cli.py", "agent_pack_exec.py"):
        tree = ast.parse((_ROOT / "aios" / "core" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(alias.name.split(".")[0] != "subprocess" for alias in node.names)
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "subprocess"
            if isinstance(node, ast.Call):
                called = node.func
                assert not (isinstance(called, ast.Name) and called.id in {"Popen", "exec", "eval"})
                assert not (isinstance(called, ast.Attribute) and called.attr in {"system", "Popen"})
                assert all(kw.arg != "shell" for kw in node.keywords)

    real_import = builtins.__import__

    def guard(name: str, *args: Any, **kwargs: Any):
        if name.split(".")[0] == "subprocess":
            raise AssertionError("subprocess import attempted")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    path = _write_contract(tmp_path, _contract())
    assert _run(path, "openclaw", "--confirm-exec") == 2
    capsys.readouterr()
