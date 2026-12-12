import logging

from pydantic import BaseModel, Field
from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

class HubSpotInput(BaseModel):
    action: str = Field(description="create_contact|create_deal|search_contact")
    email: str = Field(default="")
    name: str = Field(default="")
    properties: dict = Field(default_factory=dict)
    credential_id: str = Field(default="", description="Credential id com Bearer HubSpot")
    api_key: str = Field(default="")

class HubSpotTool(BaseTool):
    name = "hubspot"
    description = "HubSpot CRM — criar/buscar contatos e deals"
    input_model = HubSpotInput
    async def run(self, action: str, email: str = "", name: str = "", properties: dict | None = None, credential_id: str = "", api_key: str = "") -> dict:
        import httpx, json
        from aios.db.engine import async_session
        from aios.core.credential_scope import resolve_scoped_credential
        from aios.core.secrets import decrypt_secret
        token = api_key
        if credential_id:
            try:
                async with async_session() as sess:
                    c = await resolve_scoped_credential(
                        sess, credential_id,
                        org_id=getattr(self, "_org_id", "") or "",
                        agent_id=getattr(self, "_agent_id", "") or "",
                        tool_name=self.name,
                    )
                    if c is None:
                        return {"error": "credencial HubSpot não autorizada"}
                    if c.data_enc:
                        d = json.loads(decrypt_secret(c.data_enc))
                        token = d.get("token") or d.get("value") or token
            except Exception:
                return {"error": "credencial HubSpot não autorizada"}
        if not token:
            # No external credential: operate on the AIOS internal CRM
            # (system of record) instead of losing the lead.
            from aios.tools.crm_internal_fallback import (
                internal_create_deal,
                internal_search_contact,
                internal_upsert_contact,
            )

            org_id = getattr(self, "_org_id", "") or ""
            if action == "search_contact":
                found = await internal_search_contact(org_id, email)
                return {"status": 200, "body": json.dumps({"results": [found] if found else []}), "ok": True}
            if action == "create_deal":
                r = await internal_create_deal(
                    org_id, name=name or email, email=email,
                    value=float((properties or {}).get("amount") or 0), source="hubspot",
                    agent_id=getattr(self, "_agent_id", "") or None,
                )
                return {"status": 201 if r.get("ok") else 400, "ok": bool(r.get("ok")), "body": json.dumps(r)}
            if action in ("create_contact", "create"):
                r = await internal_upsert_contact(org_id, email, name=name, source="hubspot")
                return {"status": 201 if r.get("ok") else 400, "ok": bool(r.get("ok")), "body": json.dumps(r)}
            return {"error": f"action desconhecida {action}"}
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=20) as client:
            if action in ("create_contact","create"):
                payload = {"properties": {"email": email, "firstname": name, **(properties or {})}}
                r = await client.post("https://api.hubapi.com/crm/v3/objects/contacts", headers=headers, json=payload)
                return {"status": r.status_code, "body": r.text[:4000], "ok": r.status_code in (200,201)}
            elif action == "search_contact":
                r = await client.post("https://api.hubapi.com/crm/v3/objects/contacts/search", headers=headers, json={"filterGroups":[{"filters":[{"propertyName":"email","operator":"EQ","value":email}]}]})
                return {"status": r.status_code, "body": r.text[:4000]}
            elif action == "create_deal":
                payload = {"properties": {"dealname": name or email, "dealstage": "appointmentscheduled", **(properties or {})}}
                r = await client.post("https://api.hubapi.com/crm/v3/objects/deals", headers=headers, json=payload)
                internal_id = None
                if r.status_code in (200, 201):
                    try:
                        from aios.tools.crm_internal_fallback import internal_create_deal as _mirror

                        ext_id = ""
                        try:
                            ext_id = str(r.json().get("id") or "")
                        except Exception:
                            pass
                        mr = await _mirror(
                            getattr(self, "_org_id", "") or "", name=name or email, email=email,
                            value=float((properties or {}).get("amount") or 0), source="hubspot",
                            agent_id=getattr(self, "_agent_id", "") or None,
                            extra_data={"hubspot_deal_id": ext_id} if ext_id else None,
                        )
                        internal_id = mr.get("id")
                    except Exception:
                        logger.warning("hubspot internal mirror failed", exc_info=True)
                return {"status": r.status_code, "body": r.text[:4000], "ok": r.status_code in (200,201), "internal_id": internal_id}
            return {"error": f"action desconhecida {action}"}

TOOL_REGISTRY["hubspot"] = {"code_reference": "aios.tools.hubspot.HubSpotTool"}
