"""Cost calculator: estimator anchors, WhatsApp cross-check, endpoint gate."""

import contextlib
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from aios.api.deps import COOKIE_NAME
from aios.core.cost_estimator import estimate
from aios.core.whatsapp_pricing import whatsapp_cost_for_messages


def test_light_luna_base_matches_scenario():
    r = estimate(
        clients=20, msgs_per_client=500, followup_pct=0.0, marketing_pct=0.0,
        calls_per_turn=2, input_tokens=4000, output_tokens=300,
        base_model="openai/gpt-6-luna", thinking_share=0.0, overhead_pct=0.0,
    )
    assert r["turns"] == 10_000
    assert r["llm_usd"] == pytest.approx(11, abs=1)
    assert r["wa"]["cost_usd"] == pytest.approx(7, abs=1)  # 10k service, 1k free pool


def test_heavy_thinking_mix_matches_scenario():
    r = estimate(
        clients=20, msgs_per_client=2000, followup_pct=0.0, marketing_pct=0.0,
        calls_per_turn=3, input_tokens=6000, output_tokens=300,
        base_model="openai/gpt-6-luna", thinking_model="openai/gpt-6-sol",
        thinking_share=0.10, overhead_pct=0.0,
    )
    assert r["llm_usd"] == pytest.approx(261, abs=2)


def test_wa_analytic_matches_pricing_function():
    r = estimate(clients=1, msgs_per_client=10_000, followup_pct=0.1, marketing_pct=0.0)
    msgs = (
        [{"category": "service", "inside_window": True}] * r["wa"]["service_msgs"]
        + [{"category": "utility", "inside_window": True}] * r["wa"]["utility_msgs"]
    )
    fn = whatsapp_cost_for_messages(msgs, after_oct=True)
    assert r["wa"]["cost_brl"] == pytest.approx(fn["meta_brl"], abs=0.01)


def test_estimator_validation():
    with pytest.raises(ValueError):
        estimate(base_model="nope/model")
    with pytest.raises(ValueError):
        estimate(thinking_share=1.5)
    with pytest.raises(ValueError):
        estimate(wa_provider="pigeon")


@contextlib.asynccontextmanager
async def _cookie(client, user):
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": user.id, "org": user.org_id, "type": "access", "iat": now,
         "exp": now + timedelta(minutes=60)},
        "test-secret", algorithm="HS256",
    )
    client.cookies.set(COOKIE_NAME, token)
    try:
        yield
    finally:
        client.cookies.clear()


@pytest.mark.asyncio
async def test_cost_endpoint_owner_allowed_member_denied(auth_client, test_db_session, test_org, test_user):
    from aios.db.models import OrganizationMembership

    async with _cookie(auth_client, test_user):
        denied = await auth_client.get("/dashboard/admin/cost-estimate?clients=20")
        assert denied.status_code == 403

        test_db_session.add(OrganizationMembership(user_id=test_user.id, org_id=test_org.id, role="owner"))
        await test_db_session.commit()

        ok = await auth_client.get(
            "/dashboard/admin/cost-estimate?clients=20&msgs_per_client=500&base_model=openai/gpt-6-luna"
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["total_usd"] > 0
        assert body["wa"]["provider"] == "meta"
        assert "fitting_plan" in body

        bad = await auth_client.get("/dashboard/admin/cost-estimate?base_model=nope/model")
        assert bad.status_code == 400

        page = await auth_client.get("/dashboard/admin/cost-calculator")
        assert page.status_code == 200
        assert 'id="c-msgs"' in page.text
        assert "gpt-6-luna" in page.text
