"""External CRM tools (hubspot/pipedrive/rdstation) without a credential
must operate on the AIOS internal CRM instead of erroring "token ausente"
and losing the lead (2026-12-11). With a token, the external path is
unchanged and the internal fallback must not fire."""

import json

import pytest

import aios.tools.crm_internal_fallback as fb
from aios.tools.hubspot import HubSpotTool
from aios.tools.pipedrive import PipedriveTool
from aios.tools.rdstation import RDStationTool


def _tool(cls):
    t = cls()
    t._org_id = "org-1"
    return t


@pytest.mark.asyncio
async def test_hubspot_without_token_uses_internal_crm(monkeypatch):
    calls = []

    async def _upsert(org_id, email, name="", source=""):
        calls.append((org_id, email, name, source))
        return {"ok": True, "id": "c1", "created": True}

    monkeypatch.setattr(fb, "internal_upsert_contact", _upsert)
    out = await _tool(HubSpotTool).run(action="create_contact", email="a@b.com", name="Ana")
    assert out["ok"] is True and out["status"] == 201
    assert calls == [("org-1", "a@b.com", "Ana", "hubspot")]


@pytest.mark.asyncio
async def test_hubspot_search_without_token_uses_internal_crm(monkeypatch):
    async def _search(org_id, email):
        return {"id": "c9", "email": email, "name": "Ana"}

    monkeypatch.setattr(fb, "internal_search_contact", _search)
    out = await _tool(HubSpotTool).run(action="search_contact", email="a@b.com")
    assert out["ok"] is True
    assert json.loads(out["body"])["results"][0]["id"] == "c9"


@pytest.mark.asyncio
async def test_pipedrive_create_deal_without_token_uses_internal_crm(monkeypatch):
    calls = []

    async def _create(org_id, name="", email="", value=0, stage="prospection", source="", agent_id=None, **_kw):
        calls.append((org_id, name, email, value, source))
        return {"ok": True, "id": "d1", "stage": stage}

    monkeypatch.setattr(fb, "internal_create_deal", _create)
    out = await _tool(PipedriveTool).run(action="create_deal", name="Deal A", email="a@b.com", value=5000)
    assert out["ok"] is True and out["status"] == 201
    assert calls == [("org-1", "Deal A", "a@b.com", 5000, "pipedrive")]


@pytest.mark.asyncio
async def test_rdstation_update_lead_without_token_uses_internal_crm(monkeypatch):
    calls = []

    async def _update(org_id, email, name="", stage="", agent_id=None, **_kw):
        calls.append((org_id, email, name, stage))
        return {"ok": True, "id": "d2", "stage": stage or "prospection"}

    monkeypatch.setattr(fb, "internal_update_deal_by_email", _update)
    out = await _tool(RDStationTool).run(action="update_lead", email="a@b.com", name="Ana")
    assert out["ok"] is True
    assert calls == [("org-1", "a@b.com", "Ana", "")]


@pytest.mark.asyncio
async def test_hubspot_with_token_stays_external(monkeypatch):
    """Credential present -> external API path, internal fallback unused."""
    called = []

    async def _upsert(*a, **kw):
        called.append(a)
        return {"ok": True, "id": "should-not-happen"}

    monkeypatch.setattr(fb, "internal_upsert_contact", _upsert)

    class _Resp:
        status_code = 201
        text = '{"id":"ext1"}'

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            return _Resp()

    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: _Client())
    out = await _tool(HubSpotTool).run(action="create_contact", email="a@b.com", name="Ana", api_key="tok-ext")
    assert out["ok"] is True and out["status"] == 201
    assert called == []


