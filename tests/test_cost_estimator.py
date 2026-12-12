"""Cost calculator: estimator anchors, WhatsApp cross-check, endpoint gate."""

import contextlib
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from aios.api.deps import COOKIE_NAME
from aios.core.cost_estimator import (
    US_MINIMUM_WAGE_HOURLY_USD,
    US_MINIMUM_WAGE_MONTHLY_USD,
    estimate,
    estimate_from_query,
)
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


def _live_catalog(monkeypatch):
    """Stub OpenRouter catalog: luna/sol at static prices + a live-only model
    priced $1000/$1000 per 1M (absent from the static fallback table)."""

    async def fake_catalog(force=False):
        def row(mid, pin, pout):
            return {
                "id": mid,
                "pricing": {"prompt": str(pin), "completion": str(pout)},
                "architecture": {"output_modalities": ["text"]},
                "context_length": 128000,
                "created": 1,
            }

        return [
            row("openai/gpt-6-luna", 0.0000001, 0.0000005),
            row("openai/gpt-6-sol", 0.000002, 0.00001),
            row("meta/muse-ember-1.1:free", 0, 0),
            row("acme/new-model", 0.001, 0.001),
        ]

    monkeypatch.setattr("aios.core.model_select.fetch_catalog", fake_catalog)


def test_estimate_with_explicit_live_prices():
    prices = {"acme/new-model": (1000.0, 1000.0)}
    r = estimate(
        clients=2, msgs_per_client=10, followup_pct=0.0, calls_per_turn=1,
        input_tokens=1000, output_tokens=1000, base_model="acme/new-model",
        thinking_model="acme/new-model", thinking_share=0.0, overhead_pct=0.0,
        wa_provider="evolution", prices=prices,
    )
    assert r["llm_usd"] == pytest.approx(40)  # 20 turns x $2 at live $1000/1M
    with pytest.raises(ValueError):
        estimate(base_model="acme/new-model", prices={"other/model": (1.0, 1.0)})


def test_estimate_from_query_defaults_resolve_against_prices():
    prices = {"acme/only": (1.0, 2.0)}
    r = estimate_from_query({}, prices=prices)  # luna/sol absent live -> first listed
    assert r["base_model"] == "acme/only" and r["thinking_model"] == "acme/only"
    with pytest.raises(ValueError):  # explicit stale id still rejected
        estimate_from_query({"base_model": "openai/gpt-6-luna"}, prices=prices)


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


def test_us_minimum_wage_comparison():
    assert US_MINIMUM_WAGE_HOURLY_USD == 7.25
    assert US_MINIMUM_WAGE_MONTHLY_USD == pytest.approx(7.25 * 2080 / 12, abs=0.01)
    r = estimate(employees=5, monthly_wage_usd=US_MINIMUM_WAGE_MONTHLY_USD)
    assert r["us_minimum_wage"]["monthly_usd"] == US_MINIMUM_WAGE_MONTHLY_USD
    assert r["team"]["monthly_cost_usd"] == pytest.approx(5 * US_MINIMUM_WAGE_MONTHLY_USD, abs=0.01)
    assert r["team"]["equivalent_employees_usd"] == pytest.approx(
        r["total_usd"] / US_MINIMUM_WAGE_MONTHLY_USD, abs=0.01)
    assert r["team"]["pct_of_team_usd"] == pytest.approx(
        r["total_usd"] / (5 * US_MINIMUM_WAGE_MONTHLY_USD) * 100, abs=0.1)
    assert r["team"]["annual_diff_usd"] == pytest.approx(
        (5 * US_MINIMUM_WAGE_MONTHLY_USD - r["total_usd"]) * 12, abs=0.1)
    assert "monthly_cost_usd" not in estimate(employees=5)["team"]  # USD only when sent (ES home)
    q = estimate_from_query({"employees": "2", "monthly_wage_usd": "1256.67"})
    assert q["team"]["monthly_cost_usd"] == pytest.approx(2 * 1256.67, abs=0.01)
    with pytest.raises(ValueError):
        estimate(employees=1, monthly_wage_usd=-1)


@pytest.mark.asyncio
async def test_cost_endpoint_any_authenticated_user(auth_client, test_user, monkeypatch):
    _live_catalog(monkeypatch)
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
async def test_saved_scenarios_flow(auth_client, test_user, monkeypatch):
    _live_catalog(monkeypatch)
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
async def test_public_endpoints_and_home(async_client, monkeypatch):
    _live_catalog(monkeypatch)
    models = await async_client.get("/api/cost-models")
    assert models.status_code == 200
    rows = {m["id"]: m for m in models.json()["models"]}
    assert "openai/gpt-6-luna" in rows and "meta/muse-ember-1.1:free" in rows
    # live-only model listed at its live price, not the static fallback table
    assert "acme/new-model" in rows
    assert rows["acme/new-model"]["input_per_million"] == pytest.approx(1000)
    live = await async_client.get(
        "/api/cost-estimate?clients=2&msgs_per_client=10&followup_pct=0&calls_per_turn=1"
        "&input_tokens=1000&output_tokens=1000&base_model=acme/new-model"
        "&thinking_share=0&overhead_pct=0&wa_provider=evolution")
    assert live.status_code == 200
    assert live.json()["total_usd"] == pytest.approx(40)  # 20 turns x $2 at live $1000/1M

    est = await async_client.get("/api/cost-estimate?clients=20&msgs_per_client=500&employees=5")
    assert est.status_code == 200
    body = est.json()
    assert body["total_usd"] > 0
    assert body["team"]["employees"] == 5

    bad = await async_client.get("/api/cost-estimate?base_model=nope/model")
    assert bad.status_code == 400

    home = await async_client.get("/")
    assert home.status_code == 200
    assert 'id="calculadora"' in home.text
    assert 'id="c-employees"' in home.text
    assert "/static/cost-calculator.js" in home.text
    # Spanish home: US$ values + US minimum wage (JS switches on aios_lang=es)
    assert "Salario mensual por empleado (US$)" in home.text
    assert "salario mínimo federal de EE.UU." in home.text
    # Brief hint under every calculator field title (PT source + ES dictionary)
    assert home.text.count('class="calc-hint"') == 15
    assert "Quantos clientes únicos são atendidos por mês." in home.text
    assert "Cuántos clientes únicos se atienden por mes." in home.text
    assert "Salário de cada pessoa usado na comparação mensal." in home.text
    js = await async_client.get("/static/cost-calculator.js")
    assert js.status_code == 200
    assert "monthly_wage_usd" in js.text
    assert "aios_lang" in js.text

    est_usd = await async_client.get(
        "/api/cost-estimate?clients=20&msgs_per_client=500&employees=5&monthly_wage_usd=1256.67")
    assert est_usd.status_code == 200
    assert est_usd.json()["team"]["monthly_cost_usd"] == pytest.approx(5 * 1256.67, abs=0.01)
    assert est_usd.json()["us_minimum_wage"]["hourly_usd"] == 7.25
