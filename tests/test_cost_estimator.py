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


def test_employee_comparison_minimum_wage():
    r = estimate(
        clients=20, msgs_per_client=500, followup_pct=0.0, calls_per_turn=2,
        input_tokens=4000, base_model="openai/gpt-6-luna", thinking_share=0.0,
        overhead_pct=0.0, employees=5,
    )
    assert r["team"]["monthly_cost_brl"] == pytest.approx(5 * 1621.0)
    assert r["team"]["equivalent_employees"] == pytest.approx(r["total_brl"] / 1621.0, abs=0.01)
    assert r["team"]["pct_of_team"] == pytest.approx(r["total_brl"] / (5 * 1621.0) * 100, abs=0.1)
    assert estimate()["team"] is None  # comparison off by default


@pytest.mark.asyncio
async def test_cost_endpoint_any_authenticated_user(auth_client, test_user):
    async with _cookie(auth_client, test_user):
        ok = await auth_client.get(
            "/dashboard/cost-estimate?clients=20&msgs_per_client=500&base_model=openai/gpt-6-luna&employees=5"
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["total_usd"] > 0
        assert body["wa"]["provider"] == "meta"
        assert "fitting_plan" in body
        assert body["team"]["monthly_cost_brl"] == pytest.approx(5 * 1621.0)

        bad = await auth_client.get("/dashboard/cost-estimate?base_model=nope/model")
        assert bad.status_code == 400

        page = await auth_client.get("/dashboard/cost-calculator")
        assert page.status_code == 200
        assert 'id="c-msgs"' in page.text
        assert 'id="c-employees"' in page.text
        assert "gpt-6-luna" in page.text
        assert "/dashboard/admin/cost-calculator" not in page.text  # no admin-tab links left

        legacy = await auth_client.get("/dashboard/admin/cost-calculator", follow_redirects=False)
        assert legacy.status_code == 302
        assert legacy.headers["location"].endswith("/dashboard/cost-calculator")
        legacy_api = await auth_client.get("/dashboard/admin/cost-estimate?clients=2", follow_redirects=False)
        assert legacy_api.status_code == 302
        assert "clients=2" in legacy_api.headers["location"]


@pytest.mark.asyncio
async def test_saved_scenarios_flow(auth_client, test_user):
    ref = {"referer": "http://test/dashboard/cost-calculator"}
    async with _cookie(auth_client, test_user):
        saved = await auth_client.post(
            "/dashboard/cost-scenarios",
            json={"name": "Operação atual", "params": {"clients": 3, "msgs_per_client": 100, "employees": 2}},
            headers=ref,
        )
        assert saved.status_code == 200, saved.text
        listed = await auth_client.get("/dashboard/cost-scenarios")
        names = [s["name"] for s in listed.json()["scenarios"]]
        assert names == ["Operação atual"]
        assert listed.json()["scenarios"][0]["params"]["clients"] == "3"

        bad = await auth_client.post(
            "/dashboard/cost-scenarios",
            json={"name": "bad", "params": {"base_model": "nope/model"}},
            headers=ref,
        )
        assert bad.status_code == 400

        deleted = await auth_client.post(
            "/dashboard/cost-scenarios/delete",
            json={"name": "Operação atual"}, headers=ref,
        )
        assert deleted.status_code == 200
        assert deleted.json()["scenarios"] == []


@pytest.mark.asyncio
async def test_simple_mode_nav_has_calculator(auth_client, test_user):
    async with _cookie(auth_client, test_user):
        auth_client.cookies.set("aios_view_mode", "simple")
        try:
            page = await auth_client.get("/dashboard/agents")
        finally:
            auth_client.cookies.delete("aios_view_mode")
        assert page.status_code == 200
        assert "Meus Atendentes" in page.text  # simple nav rendered
        assert "/dashboard/cost-calculator" in page.text
        assert "Calculadora" in page.text


@pytest.mark.asyncio
async def test_public_endpoints_and_home(async_client):
    models = await async_client.get("/api/cost-models")
    assert models.status_code == 200
    ids = [m["id"] for m in models.json()["models"]]
    assert "openai/gpt-6-luna" in ids and "meta/muse-ember-1.1:free" in ids

    est = await async_client.get("/api/cost-estimate?clients=20&msgs_per_client=500&employees=5")
    assert est.status_code == 200
    body = est.json()
    assert body["total_usd"] > 0
    assert body["team"]["employees"] == 5

    bad = await async_client.get("/api/cost-estimate?base_model=nope/model")
    assert bad.status_code == 400

    home = await async_client.get("/")
    assert home.status_code == 200
    # Chat-first home at root (P0 redesign); the old marketing home with
    # #calculadora now lives in website/home.html, unrouted.
    assert 'id="chat-input"' in home.text
