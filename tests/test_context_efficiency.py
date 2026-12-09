"""Context-efficiency: skill ranking, schema slimming, prompt-cache marks,
intent-based tool subsetting."""

from types import SimpleNamespace

from aios.core.providers import AnthropicProvider, _with_cache_control
from aios.core.skill_loader import rank_skills_for_task
from aios.core.tool_intent import classify_tool_intent
from aios.tools.base import BaseTool


def _skill(name, desc, content=""):
    return SimpleNamespace(name=name, description=desc, content=content)


def test_rank_skills_matches_task_keywords():
    skills = [
        _skill("support", "resolver dúvidas técnicas", "triagem de suporte"),
        _skill("sdr_crm", "qualificação comercial e CRM", "lead deal pipeline proposta"),
        _skill("dev", "código e deploy", "bug script"),
    ]
    ranked = rank_skills_for_task(skills, "qual o preço da proposta para o lead?", limit=3)
    assert ranked[0].name == "sdr_crm"


def test_rank_skills_fallback_order_when_no_match():
    skills = [_skill("a", "x"), _skill("b", "y"), _skill("c", "z"), _skill("d", "w")]
    assert [s.name for s in rank_skills_for_task(skills, "zzzqqq", limit=2)] == ["a", "b"]


class _LongDescTool(BaseTool):
    name = "long_tool"
    description = "D" * 900
    parameters = {
        "type": "object",
        "properties": {
            "q": {"type": "string", "description": "P" * 500},
            "n": {"type": "integer"},
        },
        "required": ["q"],
    }

    async def run(self, **kwargs):
        return {}


def test_schema_descriptions_capped_structure_intact():
    schema = _LongDescTool().openai_schema()
    fn = schema["function"]
    assert len(fn["description"]) <= 240
    props = fn["parameters"]["properties"]
    assert len(props["q"]["description"]) <= 120
    assert props["n"] == {"type": "integer"}
    assert fn["parameters"]["required"] == ["q"]
    # Legacy class-level parameters dict must not be mutated in place.
    assert len(_LongDescTool.parameters["properties"]["q"]["description"]) == 500


def test_cache_control_anthropic_only_first_system():
    msgs = [
        {"role": "system", "content": "prompt principal"},
        {"role": "system", "content": "segundo"},
        {"role": "user", "content": "oi"},
    ]
    out = _with_cache_control(msgs, "anthropic/claude-sonnet-4.5")
    assert out[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert out[1]["content"] == "segundo"
    assert msgs[0]["content"] == "prompt principal"  # input not mutated

    untouched = _with_cache_control(msgs, "openai/gpt-6-luna")
    assert untouched is msgs


def test_anthropic_msgs_join_system_blocks():
    system, rest = AnthropicProvider._to_anthropic_msgs([
        {"role": "system", "content": "A"},
        {"role": "system", "content": "B"},
        {"role": "user", "content": "oi"},
    ])
    assert system == "A\n\nB"
    assert rest == [{"role": "user", "content": "oi"}]


PROD_TOOL_NAMES = {
    "ask_team_manager", "request_build", "notify_human", "crm_pipeline_stats",
    "crm_list_deals", "proactive_alerts", "calculator", "sql_query",
    "send_whatsapp", "send_email", "read_skill", "web_search", "rag_search",
    "current_datetime", "hubspot",
}


def test_intent_crm_subset_excludes_comms_keeps_core():
    allowed = classify_tool_intent(
        "quero enviar uma proposta comercial para o lead no crm", PROD_TOOL_NAMES
    )
    assert allowed is not None
    assert "crm_list_deals" in allowed and "hubspot" in allowed
    assert "calculator" in allowed and "read_skill" in allowed  # core retained
    assert "send_email" not in allowed and "web_search" not in allowed


def test_intent_ambiguous_or_absent_falls_back_to_all():
    assert classify_tool_intent(
        "analisa a planilha e manda no whatsapp", PROD_TOOL_NAMES
    ) is None  # webdata + comms -> ambiguous
    assert classify_tool_intent("oi, bom dia", PROD_TOOL_NAMES) is None
    assert classify_tool_intent("", PROD_TOOL_NAMES) is None
