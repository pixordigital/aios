"""Sales Coach: analysis parsing, drill flow (LLM faked at the seam)."""

import pytest

from aios.core import coach as coach_core

ANALYZE_JSON = """{
  "score_geral": 7.4,
  "scores": {"abertura": 8, "qualificacao": 6.5, "objecoes": 5, "fechamento": 7, "proximos_passos": 9},
  "objecoes_detectadas": [{"tipo": "preço", "trecho": "tá caro", "como_tratou": "fraco", "melhoria": "ancorar em ROI"}],
  "acertos": ["rapport inicial"],
  "erros": ["não qualificou decisor"],
  "proximos_passos": ["Enviar proposta até amanhã com o Carlos"]
}"""


def test_parse_json_object_fenced_and_garbage():
    assert coach_core.parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert coach_core.parse_json_object("texto antes {\"a\": 2} depois") == {"a": 2}
    assert coach_core.parse_json_object("sem json") == {}


@pytest.mark.asyncio
async def test_analyze_transcript_normalizes(monkeypatch):
    async def fake_chat(messages, max_tokens=1500):
        return ANALYZE_JSON

    monkeypatch.setattr(coach_core, "_llm_chat", fake_chat)
    out = await coach_core.analyze_transcript("transcrição longa " * 30, "Call X")
    assert out["score_geral"] == 7.4
    assert out["scores"]["objecoes"] == 5.0
    assert out["objecoes_detectadas"][0]["tipo"] == "preço"
    assert out["proximos_passos"] == ["Enviar proposta até amanhã com o Carlos"]
    assert out["raw"] == ""


@pytest.mark.asyncio
async def test_score_drill_clamp_and_gate(monkeypatch):
    async def fake_chat(messages, max_tokens=1500):
        return '{"nota": 12, "pontos_fortes": ["rapport"], "ajustes": ["ancorar ROI"]}' if "coach" in messages[0]["content"] else "ok"

    monkeypatch.setattr(coach_core, "_llm_chat", fake_chat)
    out = await coach_core.score_drill(
        [{"role": "assistant", "content": "tá caro"}, {"role": "user", "content": "entendo"}], "preco"
    )
    assert out["nota"] == 10.0  # clamped
    assert out["liberado"] is True


@pytest.mark.asyncio
async def test_coach_tip_normalizes(monkeypatch):
    async def fake_chat(messages, max_tokens=1500):
        return '{"objecao": "preço", "leitura": "medo de gastar errado", "argumentos": ["a", "b", "c", "d"], "pergunta_sugerida": "se o ROI vier em 60 dias, faz sentido?"}'

    monkeypatch.setattr(coach_core, "_llm_chat", fake_chat)
    tip = await coach_core.coach_tip([{"speaker": "Marcos", "text": "tá caro demais"}])
    assert tip["objecao"] == "preço"
    assert tip["argumentos"] == ["a", "b", "c"]  # capped at 3
    assert tip["pergunta_sugerida"].startswith("se o ROI")

def test_drill_personas_and_openers():
    for otype in ("preco", "timing", "concorrente", "pensar", "sem_objecao"):
        key, name, _desc = coach_core.drill_persona(otype)
        assert key == otype and name
        assert coach_core.drill_opener(otype)
    assert coach_core.drill_persona("tipo-inventado")[0] == "preco"


@pytest.mark.asyncio
async def test_coach_api_analyze_and_drill(test_db_session, test_org, monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.db.models import PersonalTask
    from aios.main import app
    from sqlalchemy import select

    calls = {"n": 0}

    async def fake_chat(messages, max_tokens=1500):
        calls["n"] += 1
        sys = messages[0]["content"]
        if "coach de vendas sênior" in sys:
            return ANALYZE_JSON
        if "simulação de vendas" in sys:
            return '{"nota": 8.5, "pontos_fortes": ["escuta"], "ajustes": ["resumir antes de responder"]}'
        return "Entendo sua preocupação com o preço. Me conta: o que pesou mais nessa avaliação?"

    monkeypatch.setattr(coach_core, "_llm_chat", fake_chat)
    fake_user = SimpleNamespace(id="u-test", email="t@t.test", name="Tester", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        r = client.post("/api/coach/analyze", json={
            "title": "Demo varejo",
            "transcript": "Vendedor: olá! Cliente: quanto custa? " * 20,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["score"] == 7.4
        assert body["analysis"]["objecoes_detectadas"][0]["tipo"] == "preço"

        tasks = (await test_db_session.execute(
            select(PersonalTask).where(PersonalTask.source == "sales_coach")
        )).scalars().all()
        assert len(tasks) == 1 and tasks[0].title.startswith("[Coach]")

        r = client.post("/api/coach/drills", json={"objection_type": "preco"})
        assert r.status_code == 200, r.text
        drill = r.json()
        assert drill["persona_name"] == "Marcos"
        assert drill["messages"][0]["role"] == "assistant"

        r = client.post(f"/api/coach/drills/{drill['id']}/message", json={"content": "Vamos por partes: o ROI aparece em 60 dias."})
        assert r.status_code == 200, r.text
        assert r.json()["messages"][-1]["role"] == "assistant"

        r = client.post(f"/api/coach/drills/{drill['id']}/finish")
        assert r.status_code == 200, r.text
        done = r.json()
        assert done["status"] == "done" and done["score"] == 8.5
        assert done["feedback"]["liberado"] is True

        r = client.get("/api/coach/reports")
        assert r.status_code == 200
        assert r.json()["reports"][0]["title"] == "Demo varejo"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)


@pytest.mark.asyncio
async def test_coach_toggle_gates_endpoints(test_db_session, test_org, monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.main import app

    async def fake_chat(messages, max_tokens=1500):
        return ANALYZE_JSON

    monkeypatch.setattr(coach_core, "_llm_chat", fake_chat)
    fake_user = SimpleNamespace(id="u-test", email="t@t.test", name="Tester", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        test_org.extra_data = {**(test_org.extra_data or {}), "sales_coach_enabled": "0"}
        await test_db_session.commit()
        r = client.post("/api/coach/analyze", json={"transcript": "x " * 200})
        assert r.status_code == 403, r.text
        r = client.post("/api/coach/drills", json={"objection_type": "preco"})
        assert r.status_code == 403, r.text
        test_org.extra_data = {**(test_org.extra_data or {}), "sales_coach_enabled": "1"}
        await test_db_session.commit()
        r = client.post("/api/coach/analyze", json={"transcript": "x " * 200})
        assert r.status_code == 200, r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)
