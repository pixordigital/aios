"""Semantic quality eval: LLM judge parsing + deterministic fallback."""

import json

import pytest

from aios.core.quality_eval import CRITERIA, judge_quality


class _FakeProvider:
    def __init__(self, content: str):
        self.content = content
        self.calls: list[dict] = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        return {"content": self.content}


async def test_judge_quality_parses_llm_scores():
    provider = _FakeProvider(json.dumps({
        "scores": {
            "profissionalismo": 1,
            "coerencia": 0.5,
            "clareza": 0.8,
            "verdade": 1,
        },
        "issues": ["faltou próximo passo"],
    }))
    result = await judge_quality(
        "Entendi. Me conta os 3 casos?", input_text="os 3 casos", provider=provider
    )
    assert result["judge"] == "llm"
    assert result["total"] == pytest.approx(0.825)
    assert result["issues"] == ["faltou próximo passo"]
    system = provider.calls[0]["messages"][0]["content"]
    assert all(name in system for name in CRITERIA)


async def test_judge_quality_heuristic_flags_truncation_claim():
    result = await judge_quality("Sua mensagem chegou cortada aqui.")
    assert result["judge"] == "heuristic"
    assert result["scores"]["profissionalismo"] == 0.0
    assert any("cortada" in issue for issue in result["issues"])


async def test_judge_quality_empty_reply_scores_zero():
    result = await judge_quality("   ")
    assert result["total"] == 0.0
    assert result["issues"] == ["resposta vazia"]


async def test_judge_quality_falls_back_when_provider_fails():
    class _Broken:
        async def chat(self, **_kwargs):
            raise RuntimeError("no key")

    result = await judge_quality("Resposta ok, com próximo passo.", provider=_Broken())
    assert result["judge"] == "heuristic"
    assert result["total"] > 0
