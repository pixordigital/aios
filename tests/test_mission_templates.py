"""Batch 5.3: lead-lifecycle mission templates data + org pack contract."""

from __future__ import annotations

import pytest

from aios.core.mission_templates import (
    LEAD_LIFECYCLE_TEMPLATES,
    get_lead_lifecycle_template,
    lead_lifecycle_template_names,
)
from aios.core.org_pack import OrgPackSpec, OrgDepartmentSpec


def test_lead_lifecycle_template_names_sorted_set():
    names = lead_lifecycle_template_names()
    assert set(names) == {"qualify", "engage", "follow_up", "appointment", "opportunity", "retain"}
    assert len(names) == len(set(names))


def test_get_lead_lifecycle_template_lookup():
    template = get_lead_lifecycle_template("qualify")
    assert template is not None
    assert template["slug"] == "qualify"
    assert isinstance(template["steps"], list) and template["steps"]


def test_get_lead_lifecycle_template_unknown_returns_none():
    assert get_lead_lifecycle_template("does-not-exist") is None


def test_org_pack_accepts_known_mission_template():
    spec = OrgPackSpec(
        org_slug="pixor",
        departments=[OrgDepartmentSpec(slug="sales", name="Sales", mission="close")],
        mission_templates=["qualify", "engage"],
    )
    assert spec.mission_templates == ["qualify", "engage"]


def test_org_pack_rejects_unknown_mission_template():
    with pytest.raises(Exception):
        OrgPackSpec(
            org_slug="pixor",
            departments=[OrgDepartmentSpec(slug="sales", name="Sales", mission="close")],
            mission_templates=["not-a-template"],
        )


def test_lead_lifecycle_templates_have_six_stages():
    assert len(LEAD_LIFECYCLE_TEMPLATES) == 6
