"""Scenario cost estimator (LLM + WhatsApp) — pure math, no DB, no LLM calls.

Single source of truth: model prices from the live OpenRouter catalog
(`model_select.live_price_map`, passed in as `prices` by the HTTP
endpoints); `MODEL_COST_IN_OUT` (aios/data/model_prices.json via
aios.config) is the offline fallback for direct/library calls. WhatsApp
rates from `aios/core/whatsapp_pricing.py`, plan caps from `PLANS`. The dashboard
calculator is a thin UI over `estimate()`; estimates must be labelled as
such in the UI — token-per-turn assumptions are the user's scenario, not
a measurement.

WhatsApp meta cost is computed analytically (O(1)) mirroring
`whatsapp_cost_for_messages(..., after_oct=True)` service/utility/marketing
branches; a unit test cross-checks both paths so they cannot drift apart.
"""

from aios.config import MODEL_COST_IN_OUT, PLANS, settings
from aios.core.tracing import estimate_cost_detailed
from aios.core.whatsapp_pricing import FREE_SERVICE_MONTHLY, RATES_BR

_PROVIDERS = ("meta", "evolution", "twilio")
_PLAN_ORDER = ("free", "starter", "pro", "enterprise")

BOUNDS = {
    "clients": (1, 500),
    "msgs_per_client": (0, 20_000),
    "followup_pct": (0.0, 2.0),
    "marketing_pct": (0.0, 1.0),
    "calls_per_turn": (1, 10),
    "input_tokens": (100, 100_000),
    "output_tokens": (10, 10_000),
    "thinking_share": (0.0, 1.0),
    "overhead_pct": (0.0, 2.0),
    "employees": (0, 10_000),
    "monthly_wage_brl": (0.0, 1_000_000.0),
    "monthly_wage_usd": (0.0, 1_000_000.0),
    "wage_multiplier": (0.1, 5.0),
}

# Salário mínimo nacional BR 2026 (Decreto nº 12.797/2025, desde 01/01/2026).
BR_MINIMUM_WAGE_2026_BRL = 1621.0

# US federal minimum wage: US$7.25/h (unchanged since 2009).
# Monthly equivalent for full-time work: 7.25 * 2080 h/year / 12 ≈ US$1,256.67
# (*estimativa* — states may set higher minima; UI must label it as such).
US_MINIMUM_WAGE_HOURLY_USD = 7.25
US_MINIMUM_WAGE_MONTHLY_USD = round(US_MINIMUM_WAGE_HOURLY_USD * 2080 / 12, 2)


def _check(name: str, value, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if not lo <= value <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return value


def _wa_meta_brl(service: int, utility: int, marketing: int) -> float:
    """Analytic mirror of whatsapp_cost_for_messages(after_oct=True)."""
    billable_service = max(0, service - FREE_SERVICE_MONTHLY)
    return (
        billable_service * RATES_BR["service"]
        + utility * RATES_BR["utility"]
        + marketing * RATES_BR["marketing"]
    )


def _fitting_plan(tokens_per_client: float, cost_brl_per_client: float) -> str | None:
    for name in _PLAN_ORDER:
        plan = PLANS[name]
        if (
            tokens_per_client <= plan["max_tokens_per_month"]
            and cost_brl_per_client <= plan["max_cost_brl"]
        ):
            return name
    return None


def estimate(
    *,
    clients: int = 20,
    msgs_per_client: int = 500,
    followup_pct: float = 0.15,
    marketing_pct: float = 0.0,
    calls_per_turn: int = 2,
    input_tokens: int = 4000,
    output_tokens: int = 300,
    base_model: str = "openai/gpt-6-luna",
    thinking_model: str = "openai/gpt-6-sol",
    thinking_share: float = 0.10,
    wa_provider: str = "meta",
    overhead_pct: float = 0.20,
    employees: int = 0,
    monthly_wage_brl: float = BR_MINIMUM_WAGE_2026_BRL,
    monthly_wage_usd: float | None = None,
    wage_multiplier: float = 1.0,
    fx: float | None = None,
    prices: dict | None = None,
) -> dict:
    """Estimate monthly LLM + WhatsApp cost for a usage scenario."""
    for name, value in {
        "clients": clients,
        "msgs_per_client": msgs_per_client,
        "followup_pct": followup_pct,
        "marketing_pct": marketing_pct,
        "calls_per_turn": calls_per_turn,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thinking_share": thinking_share,
        "overhead_pct": overhead_pct,
        "employees": employees,
        "monthly_wage_brl": monthly_wage_brl,
        "wage_multiplier": wage_multiplier,
    }.items():
        _check(name, value, *BOUNDS[name])
    if monthly_wage_usd is not None:
        _check("monthly_wage_usd", monthly_wage_usd, *BOUNDS["monthly_wage_usd"])
    prices = MODEL_COST_IN_OUT if prices is None else prices
    for name, model in (("base_model", base_model), ("thinking_model", thinking_model)):
        if model not in prices:
            raise ValueError(f"{name} not in price table: {model}")
    if wa_provider not in _PROVIDERS:
        raise ValueError(f"wa_provider must be one of {_PROVIDERS}")
    fx = float(fx if fx is not None else settings.usd_brl_rate)

    turns = int(clients) * int(msgs_per_client)
    followups = int(round(turns * followup_pct))
    total_turns = turns + followups

    base_turn = calls_per_turn * estimate_cost_detailed(base_model, input_tokens, output_tokens, costs=prices)
    think_turn = calls_per_turn * estimate_cost_detailed(thinking_model, input_tokens, output_tokens, costs=prices)
    blended_turn = (1 - thinking_share) * base_turn + thinking_share * think_turn
    llm_usd = total_turns * blended_turn * (1 + overhead_pct)
    tokens = total_turns * calls_per_turn * (input_tokens + output_tokens) * (1 + overhead_pct)
    tokens_per_client = tokens / clients if clients else 0.0

    service = int(round(turns * (1 - marketing_pct)))
    utility = int(round(followups * (1 - marketing_pct)))
    marketing = int(round(total_turns * marketing_pct))
    sends = service + utility + marketing
    if wa_provider == "meta":
        wa_brl = _wa_meta_brl(service, utility, marketing)
        wa_usd = wa_brl / fx if fx else 0.0
    elif wa_provider == "twilio":
        wa_usd = sends * 0.005
        wa_brl = wa_usd * fx
    else:  # evolution: self-hosted, Meta per-message cost is zero
        wa_brl = 0.0
        wa_usd = 0.0

    total_usd = llm_usd + wa_usd
    total_brl = total_usd * fx

    team = None
    if employees and employees > 0:
        per_employee = float(monthly_wage_brl) * float(wage_multiplier)
        team_monthly_brl = per_employee * int(employees)
        team = {
            "employees": int(employees),
            "monthly_wage_brl": round(float(monthly_wage_brl), 2),
            "wage_multiplier": float(wage_multiplier),
            "monthly_cost_brl": round(team_monthly_brl, 2),
            "pct_of_team": round(total_brl / team_monthly_brl * 100, 1) if team_monthly_brl else None,
            "equivalent_employees": round(total_brl / per_employee, 2) if per_employee else None,
            "annual_diff_brl": round((team_monthly_brl - total_brl) * 12, 2),
        }
        if monthly_wage_usd is not None:
            per_employee_usd = float(monthly_wage_usd) * float(wage_multiplier)
            team_monthly_usd = per_employee_usd * int(employees)
            team.update({
                "monthly_wage_usd": round(float(monthly_wage_usd), 2),
                "monthly_cost_usd": round(team_monthly_usd, 2),
                "pct_of_team_usd": round(total_usd / team_monthly_usd * 100, 1) if team_monthly_usd else None,
                "equivalent_employees_usd": round(total_usd / per_employee_usd, 2) if per_employee_usd else None,
                "annual_diff_usd": round((team_monthly_usd - total_usd) * 12, 2),
            })

    return {
        "clients": int(clients),
        "turns": turns,
        "followup_turns": followups,
        "total_turns": total_turns,
        "llm_usd": round(llm_usd, 2),
        "llm_usd_per_client": round(llm_usd / clients, 2) if clients else 0.0,
        "llm_tokens": int(tokens),
        "tokens_per_client": int(tokens_per_client),
        "wa": {
            "provider": wa_provider,
            "service_msgs": service,
            "utility_msgs": utility,
            "marketing_msgs": marketing,
            "sends": sends,
            "cost_brl": round(wa_brl, 2),
            "cost_usd": round(wa_usd, 2),
        },
        "total_usd": round(total_usd, 2),
        "total_brl": round(total_brl, 2),
        "total_usd_per_client": round(total_usd / clients, 2) if clients else 0.0,
        "total_brl_per_client": round(total_brl / clients, 2) if clients else 0.0,
        "fitting_plan": _fitting_plan(tokens_per_client, total_brl / clients if clients else 0.0),
        "team": team,
        "us_minimum_wage": {
            "hourly_usd": US_MINIMUM_WAGE_HOURLY_USD,
            "monthly_usd": US_MINIMUM_WAGE_MONTHLY_USD,
        },
        "fx": fx,
        "base_model": base_model,
        "thinking_model": thinking_model,
        "thinking_share": thinking_share,
    }


def estimate_from_query(q, prices: dict | None = None) -> dict:
    """Parse calculator query params (Mapping[str, str]) and estimate.

    Shared by the dashboard endpoint and the public home-page endpoint so
    both surfaces compute identically. Raises ValueError on bad input.
    Default models resolve against `prices` (live map): preferred ids when
    still listed, else the base pick / first listed id — a renamed default
    must not break the calculator.
    """
    price_map = MODEL_COST_IN_OUT if prices is None else prices
    base_model = q.get("base_model") or (
        "openai/gpt-6-luna" if "openai/gpt-6-luna" in price_map
        else sorted(price_map)[0] if price_map else "openai/gpt-6-luna"
    )
    thinking_model = q.get("thinking_model") or (
        "openai/gpt-6-sol" if "openai/gpt-6-sol" in price_map else base_model
    )

    def _num(name, default, cast):
        raw = q.get(name)
        if raw is None or raw == "":
            return default
        try:
            return cast(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a number") from None

    return estimate(
        clients=_num("clients", 20, int),
        msgs_per_client=_num("msgs_per_client", 500, int),
        followup_pct=_num("followup_pct", 0.15, float),
        marketing_pct=_num("marketing_pct", 0.0, float),
        calls_per_turn=_num("calls_per_turn", 2, int),
        input_tokens=_num("input_tokens", 4000, int),
        output_tokens=_num("output_tokens", 300, int),
        base_model=q.get("base_model") or "openai/gpt-6-luna",
        thinking_model=q.get("thinking_model") or "openai/gpt-6-sol",
        thinking_share=_num("thinking_share", 0.10, float),
        wa_provider=q.get("wa_provider") or "meta",
        overhead_pct=_num("overhead_pct", 0.20, float),
        employees=_num("employees", 0, int),
        monthly_wage_brl=_num("monthly_wage_brl", BR_MINIMUM_WAGE_2026_BRL, float),
        monthly_wage_usd=_num("monthly_wage_usd", None, float),
        wage_multiplier=_num("wage_multiplier", 1.0, float),
        prices=price_map,
    )
