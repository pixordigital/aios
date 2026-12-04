"""Lead-lifecycle mission templates (Batch 5.3).

Data-only templates mapped to the six lead-lifecycle stages: qualify, engage,
follow-up, appointment, opportunity, retain. Consumed by org packs / mission
creation; steps are declarative mission task specs (task + success criteria).
"""

from __future__ import annotations

LEAD_LIFECYCLE_TEMPLATES: list[dict] = [
    {
        "slug": "qualify",
        "name": "Qualify lead",
        "description": "Discovery + qualification for inbound or outbound lead.",
        "steps": [
            {"task": "qualify", "success_criteria": "lead qualification score computed and persisted"},
            {"task": "log_qualification", "success_criteria": "qualification reason persisted on deal"},
        ],
    },
    {
        "slug": "engage",
        "name": "Engage lead",
        "description": "First contact / conversation turn handling before qualification.",
        "steps": [
            {"task": "engage", "success_criteria": "first response delivered and interaction recorded"},
        ],
    },
    {
        "slug": "follow_up",
        "name": "Follow-up",
        "description": "No-response / stalled lead follow-up cadence.",
        "steps": [
            {"task": "follow_up", "success_criteria": "follow-up action executed within dedupe window"},
        ],
    },
    {
        "slug": "appointment",
        "name": "Appointment",
        "description": "Schedule qualified lead appointment via calendar adapter.",
        "steps": [
            {"task": "book_appointment", "success_criteria": "appointment booked with lead confirmation"},
        ],
    },
    {
        "slug": "opportunity",
        "name": "Opportunity",
        "description": "Move qualified lead to opportunity pipeline stage.",
        "steps": [
            {"task": "move_to_opportunity", "success_criteria": "deal stage changed to opportunity"},
        ],
    },
    {
        "slug": "retain",
        "name": "Retain",
        "description": "Post-close / churn-risk retention engagement.",
        "steps": [
            {"task": "retain", "success_criteria": "retention action executed and interaction recorded"},
        ],
    },
]


def get_lead_lifecycle_template(slug: str) -> dict | None:
    key = str(slug or "").strip()
    for template in LEAD_LIFECYCLE_TEMPLATES:
        if str(template.get("slug") or "") == key:
            return template
    return None


def lead_lifecycle_template_names() -> list[str]:
    return [str(t.get("slug") or "") for t in LEAD_LIFECYCLE_TEMPLATES if t.get("slug")]


__all__ = [
    "LEAD_LIFECYCLE_TEMPLATES",
    "get_lead_lifecycle_template",
    "lead_lifecycle_template_names",
]
