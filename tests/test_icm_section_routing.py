"""ICM stage Inputs table: parse, scope extraction, and adapter wiring."""

from pathlib import Path

from aios.icm.section_routing import (
    apply_stage_inputs,
    extract_sections,
    parse_inputs_table,
    scope_headings,
)
from aios.icm.workspace import load_context_files


_SAMPLE = """# Stage 02: Spec

## Inputs

| Source | File/Location | Section/Scope | Why |
|--------|--------------|---------------|-----|
| Reference | `refs/guide.md` | "Rules" and "Pitfalls" sections | partial |
| Reference | `refs/full.md` | Full file | contract format |
| Source | `../01-script/output/` | Most recent script file (full) | input to consume

## Process

1. Read inputs
"""


def test_parse_inputs_table():
    rows = parse_inputs_table(_SAMPLE)
    assert len(rows) == 3
    assert rows[0].location == "`refs/guide.md`"
    assert scope_headings(rows[0].scope) == ["Rules", "Pitfalls"]
    assert scope_headings(rows[1].scope) == []
    assert scope_headings(rows[2].scope) == []


def test_extract_sections():
    content = "# Guide\n\nintro\n\n## Rules\n\nrule one\n\n## Pitfalls\n\npit\n\n## Other\n\nother\n"
    out = extract_sections(content, ["Rules", "Pitfalls"])
    assert "rule one" in out
    assert "pit" in out
    assert "other" not in out
    assert "## Rules" in out and "## Pitfalls" in out


def test_apply_stage_inputs_scopes_file(tmp_path: Path):
    stage_dir = tmp_path / "L2" / "stages" / "s1"
    refs = stage_dir / "refs"
    refs.mkdir(parents=True)
    (stage_dir / "CONTEXT.md").write_text(_SAMPLE)
    (refs / "guide.md").write_text(
        "# Guide\n\nintro\n\n## Rules\n\nrule one\n\n## Pitfalls\n\npit\n\n## Other\n\nother\n"
    )
    (refs / "full.md").write_text("# Full\n\nfull body\n")

    layer_map = {"stage": [f"L2/stages/s1/CONTEXT.md"]}
    result = apply_stage_inputs(tmp_path, "s1", layer_map)

    stage_paths = result["stage"]
    guide_entry = ("L2/stages/s1/refs/guide.md", ["Rules", "Pitfalls"])
    full_entry = "L2/stages/s1/refs/full.md"
    assert guide_entry in stage_paths
    assert full_entry in stage_paths

    text, hashes = load_context_files(tmp_path, result, allowed_layers=["stage"])
    assert "rule one" in text
    assert "pit" in text
    assert "other" not in text
    assert "full body" in text


def test_load_context_files_accepts_scoped_entry(tmp_path: Path):
    f = tmp_path / "refs.md"
    f.write_text("# R\n\nintro\n\n## A\n\na body\n\n## B\n\nb body\n")
    text, _ = load_context_files(
        tmp_path,
        {"stage": [("refs.md", ["A"])]},
        allowed_layers=["stage"],
    )
    assert "a body" in text
    assert "b body" not in text


def test_apply_stage_inputs_dedupes_same_file(tmp_path: Path):
    stage_dir = tmp_path / "L2" / "stages" / "s1"
    stage_dir.mkdir(parents=True)
    (stage_dir / "CONTEXT.md").write_text(
        "## Inputs\n\n"
        "| Source | File/Location | Section/Scope | Why |\n"
        "|---|---|---|---|\n"
        '| R | f.md | "A" sections | x |\n'
        '| R | f.md | "B" sections | y |\n'
    )
    (stage_dir / "f.md").write_text("## A\n\na\n\n## B\n\nb\n")

    layer_map = {"stage": [f"L2/stages/s1/CONTEXT.md"]}
    result = apply_stage_inputs(tmp_path, "s1", layer_map)
    tuples = [e for e in result["stage"] if isinstance(e, tuple)]
    assert tuples == [("L2/stages/s1/f.md", ["B"])]
