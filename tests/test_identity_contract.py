"""Identity contract (AGENTS.md) loading + skill description trigger."""

from pathlib import Path

from aios.core.memory import Extractor
from aios.core.skill_loader import SkillLoader


def test_load_identity_contract_reads_agents_md(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text(
        "# Identity\n\nAlways answer in Portuguese."
    )
    loader = SkillLoader(str(tmp_path))
    contract = loader.load_identity_contract(str(tmp_path))
    assert "Always answer in Portuguese." in contract
    assert "Identity" in contract


def test_load_identity_contract_joins_files_and_truncates(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("identity one")
    (tmp_path / "CLAUDE.md").write_text("identity two")
    loader = SkillLoader(str(tmp_path))
    contract = loader.load_identity_contract(str(tmp_path))
    assert "identity one" in contract
    assert "identity two" in contract
    short = loader.load_identity_contract(str(tmp_path), max_chars=5)
    assert "(truncated)" in short
    assert len(short) < len(contract)


def test_load_identity_contract_empty_when_no_files(tmp_path: Path):
    loader = SkillLoader(str(tmp_path))
    assert loader.load_identity_contract(str(tmp_path)) == ""


def test_get_skills_for_task_matches_description_trigger(tmp_path: Path):
    (tmp_path / "skills.md").write_text(
        "# Weekly Report\n\nGenerates the weekly sales report for the team.\n"
    )
    loader = SkillLoader(str(tmp_path))
    skills = loader.get_skills_for_task("prepare the weekly sales report", str(tmp_path))
    assert len(skills) == 1
    assert skills[0].name == "# Weekly Report"
    # No keyword in description -> no trigger
    assert loader.get_skills_for_task("deploy the service", str(tmp_path)) == []


def test_extractor_records_correction_immediately():
    ex = Extractor()
    out = ex.extract("user", "não é isso")
    assert out is not None
    assert out["type"] == "correction"
    assert "não é isso" in out["content"]
    # Non-correction without memory signal stays unextracted
    assert ex.extract("user", "que horas sao") is None


async def test_build_context_injects_identity_contract(tmp_path: Path):
    from types import SimpleNamespace

    from aios.core.agent import AgentRuntime

    (tmp_path / "AGENTS.md").write_text("# Identity\n\nAlways answer in Portuguese.")
    agent = SimpleNamespace(
        id="ay", org_id="oy", tools=[],
        llm_config={"model": "openai/gpt-4o-mini"},
        governance_config={}, name="t", system_prompt="sys",
        memory_config={}, extra_data={"project_path": str(tmp_path)},
    )
    rt = AgentRuntime(agent)
    ctx = await rt._build_context("conv-1", "hello")
    system_text = "\n\n".join(m.get("content", "") for m in ctx if m.get("role") == "system")
    assert "Identity contract:" in system_text
    assert "Always answer in Portuguese." in system_text
