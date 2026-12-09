"""ARVO absorbed pages registered + templates + actual render."""
from types import SimpleNamespace
from pathlib import Path

import pytest

from aios.dashboard import app as app_mod
from aios.db.models import Organization
from aios.governance.arvo.models import Finding

ARVO_PAGES = [
    "/dashboard/arvo/control-center",
    "/dashboard/arvo/findings",
    "/dashboard/arvo/evidence",
    "/dashboard/arvo/financial-impact",
]
ARVO_TEMPLATES = ["control_center.html", "findings.html", "evidence.html", "financial_impact.html"]


def _routes() -> set[str]:
    from aios.main import app
    return set(app.openapi()["paths"].keys())


@pytest.mark.parametrize("path", ARVO_PAGES)
def test_route_registered(path):
    assert path in _routes(), _routes()


@pytest.mark.parametrize("name", ARVO_TEMPLATES)
def test_template_exists(name):
    base = Path(app_mod.__file__).parent / "templates" / "arvo"
    assert (base / name).exists(), name


@pytest.mark.asyncio
async def test_findings_actual_render_with_data(test_session, monkeypatch):
    org = Organization(id="org-arvo-render", name="ARVO", slug="arvo-render", extra_data={})
    test_session.add(org)
    test_session.add(Finding(
        id="finding-render-1", org_id=org.id, kind="DISCOUNT", title="Discount leak RENDER CHECK",
        exposure_amount="123.45", currency="BRL", confidence="HIGH", status="DETECTED",
        severity="HIGH", evidence_pack={}, provenance={"business_trace_id": "trace-render-1"},
    ))
    await test_session.commit()

    async def _org(_req): return org.id
    monkeypatch.setattr(app_mod, "_org_filter", _org)
    req = SimpleNamespace(
        state=SimpleNamespace(user_id=None, user_email=None, is_superadmin=False, org_id=org.id),
        cookies={}, url=SimpleNamespace(scheme="http", path="/dashboard/arvo/findings"), headers={},
    )
    html = await app_mod.arvo_findings(req)
    assert "Discount leak RENDER CHECK" in html
    assert "trace-render-1" in html
