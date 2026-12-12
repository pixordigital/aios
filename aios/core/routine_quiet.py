"""Quiet routine runs (OpenBot pattern, AIOS implementation).

A reactive/scheduled run that finds nothing to do can end with an exact
quiet token instead of a filler report. The token must be the WHOLE
answer: a marker inside a longer reply is a real report and stays
visible. Quiet runs publish no completion event, so downstream
automations and humans are not woken by a no-op.
"""

QUIET_TOKENS = ("[[no-update]]", "[SILENT]")

QUIET_INSTRUCTION = (
    "If nothing needs action or reporting, reply with exactly "
    "[[no-update]] and nothing else — a quiet run ends silently."
)


def is_quiet_result(text: object) -> bool:
    """True only when the whole (stripped) answer is a quiet token."""
    if not isinstance(text, str):
        return False
    return text.strip() in QUIET_TOKENS


def strip_quiet_outputs(outputs: dict) -> dict:
    """Replace quiet-token node outputs with "" (keys stay present)."""
    if not isinstance(outputs, dict):
        return outputs
    return {
        key: ("" if is_quiet_result(value) else value)
        for key, value in outputs.items()
    }
