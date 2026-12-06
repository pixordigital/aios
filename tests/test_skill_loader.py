"""Skill loader: directory-form SKILL.md, YAML frontmatter, and agent-pack round-trip."""

from pathlib import Path

from aios.core.skill_loader import SkillLoader


def test_reads_directory_skill_md(tmp_path: Path):
    skill_dir = tmp_path / "skills" / "demo"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: demo\n"
        "description: Demo skill for testing\n"
        "tags: [demo, test]\n"
        "---\n"
        "# Demo\n\nDo demo things.\n"
    )
    loader = SkillLoader(str(tmp_path))
    files, _ = loader.find_skill_files(str(tmp_path))
    assert (tmp_path / "skills" / "demo" / "SKILL.md") in files
    skills = loader.load_skills(str(tmp_path))
    assert len(skills) == 1
    skill = skills[0]
    assert skill.name == "demo"
    assert skill.description == "Demo skill for testing"
    assert skill.tags == ["demo", "test"]
    assert "Do demo things." in skill.content
    assert skill.source_file == "skills/demo/SKILL.md"


def test_agent_pack_roundtrip(tmp_path: Path):
    from tests.test_agent_pack_export import _manifest
    from aios.core.agent_pack_export import export_agent_pack

    manifest = _manifest()
    out = tmp_path / "pack"
    export_agent_pack(manifest, target="claude_code", output_dir=out)

    loader = SkillLoader(str(out))
    skills = loader.load_skills(str(out))
    names = [s.name for s in skills]
    assert "sales-sdr" in names
    skill = next(s for s in skills if s.name == "sales-sdr")
    assert skill.source_file == ".claude/skills/sales-sdr/SKILL.md"
    assert skill.description


def test_flat_markdown_still_heading_split(tmp_path: Path):
    (tmp_path / "skills.md").write_text(
        "# Section A\n\nalpha content\n\n## Section B\n\nbeta content\n"
    )
    loader = SkillLoader(str(tmp_path))
    skills = loader.load_skills(str(tmp_path))
    names = [s.name for s in skills]
    assert "# Section A" in names
    assert "## Section B" in names


def test_directory_skill_subfiles_loaded(tmp_path: Path):
    skill_dir = tmp_path / "skills" / "demo"
    (skill_dir / "references").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill\n---\n# Demo\n"
    )
    (skill_dir / "references" / "guide.md").write_text("# Guide\n\nguide body\n")
    loader = SkillLoader(str(tmp_path))
    skills = loader.load_skills(str(tmp_path))
    by_name = {s.name: s for s in skills}
    assert "demo" in by_name
    guide = next(s for s in skills if s.source_file.endswith("guide.md"))
    assert "guide body" in guide.content
