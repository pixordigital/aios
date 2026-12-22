"""Billing is a commercial surface — fail-closed by default.

Default: billing_enabled=False, internal_mode=False. API router does not mount
billing; dashboard billing/proposal/trial return 404. No half-enabled
commercial flow exposed unless explicitly enabled.
"""

from aios.config import settings
from httpx import AsyncClient


class TestBillingDisabled:
    async def test_checkout_is_not_mounted(self, auth_client: AsyncClient):
        response = await auth_client.post(
            "/api/billing/create-checkout",
            json={"org_id": "test-org-id", "price_id": "price_test"},
        )
        assert response.status_code == 404

    async def test_portal_is_not_mounted(self, auth_client: AsyncClient):
        response = await auth_client.post(
            "/api/billing/create-portal", json={"org_id": "test-org-id"}
        )
        assert response.status_code == 404

    async def test_plans_endpoint_is_not_mounted(self, async_client: AsyncClient):
        response = await async_client.get("/api/billing/plans")
        assert response.status_code == 404

    async def test_usage_endpoint_is_not_mounted(self, auth_client: AsyncClient):
        response = await auth_client.get("/api/billing/usage")
        assert response.status_code == 404

    async def test_billing_page_not_exposed_by_default(self, auth_client: AsyncClient):
        response = await auth_client.get("/dashboard/billing", follow_redirects=False)
        assert response.status_code == 404

    async def test_proposal_not_exposed_by_default(self, auth_client: AsyncClient):
        response = await auth_client.get("/dashboard/proposal", follow_redirects=False)
        assert response.status_code == 404

    async def test_billing_trial_not_exposed_by_default(self, auth_client: AsyncClient):
        response = await auth_client.post("/dashboard/billing/trial", follow_redirects=False)
        assert response.status_code == 404


def test_billing_disabled_by_default():
    assert settings.billing_enabled is False


class TestBillingEnabled:
    async def test_billing_page_renders(self, async_client: AsyncClient, auth_headers: dict, monkeypatch):
        """Enabling billing must render, not 500 on an undefined template var."""
        monkeypatch.setattr(settings, "billing_enabled", True)
        async_client.cookies.set("aios_token", auth_headers["Authorization"].removeprefix("Bearer "))
        response = await async_client.get("/dashboard/billing")
        assert response.status_code == 200


def test_billing_pixor_unlimited_display():
    """Pixor org (always Ilimitado, no Stripe sub) must not render as free/starter:
    free-plan banner gated on plan, current-plan card wins over upgrade buttons,
    and the read path forces unlimited for the pixor slug."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    tpl = (root / "aios/dashboard/templates/billing.html").read_text()
    app = (root / "aios/dashboard/app.py").read_text()

    assert "not subscription_id and current_plan == 'free'" in tpl
    assert tpl.index("elif name == current_plan %}") < tpl.index("Fazer upgrade")
    assert "Incluso no Ilimitado" in tpl
    assert "Sem próxima fatura" in tpl
    assert '"unlimited" if org and is_pixor_slug(org.slug)' in app
