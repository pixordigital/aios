"""Scenario cost estimator (LLM + WhatsApp) — pure math, no DB, no LLM calls.

Single source of truth: model prices from `MODEL_COST_IN_OUT`
(aios/data/model_prices.json via aios.config), WhatsApp rates from
`aios/core/whatsapp_pricing.py`, plan caps from `PLANS`. The dashboard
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
}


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
    fx: float | None = None,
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
    }.items():
        _check(name, value, *BOUNDS[name])
    for name, model in (("base_model", base_model), ("thinking_model", thinking_model)):
        if model not in MODEL_COST_IN_OUT:
            raise ValueError(f"{name} not in price table: {model}")
    if wa_provider not in _PROVIDERS:
        raise ValueError(f"wa_provider must be one of {_PROVIDERS}")
    fx = float(fx if fx is not None else settings.usd_brl_rate)

    turns = int(clients) * int(msgs_per_client)
    followups = int(round(turns * followup_pct))
    total_turns = turns + followups

    base_turn = calls_per_turn * estimate_cost_detailed(base_model, input_tokens, output_tokens)
    think_turn = calls_per_turn * estimate_cost_detailed(thinking_model, input_tokens, output_tokens)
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
        "fx": fx,
        "base_model": base_model,
        "thinking_model": thinking_model,
        "thinking_share": thinking_share,
    }
