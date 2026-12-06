"""ICM stage Inputs table parsing: file/section scoping for context loading.

Adapts the upstream ICM stage CONTEXT.md "## Inputs" table:

| Source | File/Location | Section/Scope | Why |

to a machine-loadable form: rows become (relative path, headings) entries
that `load_context_files` can use instead of whole files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass(frozen=True)
class InputRow:
    """One row of the stage CONTEXT.md Inputs table."""

    source: str
    location: str
    scope: str
    why: str


def parse_inputs_table(text: str) -> list[InputRow]:
    """Parse the markdown table under a "## Inputs" heading."""
    rows: list[InputRow] = []
    in_table = False
    header_seen = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("## "):
            if in_table and stripped != "## Inputs":
                break
            if stripped == "## Inputs":
                in_table = True
            continue
        if not in_table or not stripped:
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if not header_seen:
            if cells[:4] == ["Source", "File/Location", "Section/Scope", "Why"]:
                header_seen = True
            continue
        if set("".join(cells)) <= {"-", ":", " "}:
            continue
        if len(cells) < 4:
            continue
        rows.append(InputRow(cells[0], cells[1], cells[2], cells[3]))
    return rows


def scope_headings(scope: str) -> list[str]:
    """Extract quoted heading names from a Section/Scope cell."""
    return re.findall(r'"([^"]*)"', scope)


def extract_sections(content: str, headings: list[str]) -> str:
    """Return file content from each named heading to the next same-or-higher heading."""
    lines = content.split("\n")
    chunks: list[str] = []
    for i, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if not match or match.group(2).strip() not in headings:
            continue
        depth = len(match.group(1))
        chunk = [line]
        for nxt in lines[i + 1:]:
            nxt_match = _HEADING_RE.match(nxt)
            if nxt_match and len(nxt_match.group(1)) <= depth:
                break
            chunk.append(nxt)
        chunks.extend(chunk)
    if not chunks:
        return ""
    return "\n".join(chunks).strip("\n") + "\n"


def resolve_input_file(row: InputRow, base_dir: Path) -> Path | None:
    """Resolve a row's File/Location against the stage directory."""
    location = row.location.strip().strip("`")
    if not location or location.endswith("/"):
        return None
    path = base_dir / location
    if not path.is_file():
        return None
    return path


def apply_stage_inputs(ws_root: Path, stage_id: str, layer_map: dict) -> dict:
    """Replace whole-file layer entries with the stage CONTEXT.md Inputs table.

    Rows whose File/Location matches an existing layer entry keep that layer
    (entry becomes a (path, headings) tuple when the scope names sections).
    New files are added to the "stage" layer.
    """
    stage_dir = ws_root / "L2" / "stages" / stage_id
    ctx_path = stage_dir / "CONTEXT.md"
    if not ctx_path.is_file():
        return layer_map
    try:
        text = ctx_path.read_text(encoding="utf-8")
    except OSError:
        return layer_map
    rows = parse_inputs_table(text)
    if not rows:
        return layer_map

    result: dict[str, list] = {layer: list(paths) for layer, paths in layer_map.items()}
    for row in rows:
        path = resolve_input_file(row, stage_dir)
        if path is None:
            continue
        try:
            rel = path.relative_to(ws_root).as_posix()
        except ValueError:
            continue
        headings = scope_headings(row.scope)
        entry: object = (rel, headings) if headings else rel
        owner = "stage"
        for layer, paths in result.items():
            if rel in paths:
                owner = layer
                break
        paths = [
            e for e in result[owner]
            if not (isinstance(e, str) and e == rel)
            and not (isinstance(e, tuple) and e[0] == rel)
        ]
        paths.append(entry)
        result[owner] = paths
    return result
