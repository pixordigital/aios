from pydantic import BaseModel, Field
from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

async def _mirror_rd(tool, org_id: str, name: str, email: str) -> None:
    try:
        from aios.tools.crm_internal_fallback import internal_create_deal

        await internal_create_deal(
            org_id or (getattr(tool, "_org_id", "") or ""), name=name or email, email=email,
            source="rdstation", agent_id=getattr(tool, "_agent_id", "") or None,
            extra_data={"rdstation_ref": email} if email else None,
        )
    except Exception:
        pass


class RDStationInput(BaseModel):
    action: str = Field(description="create_lead|update_lead")
    email: str = Field(default="")
    name: str = Field(default="")
    properties: dict = Field(default_factory=dict)
    credential_id: str = Field(default="")
    api_key: str = Field(default="")

class RDStationTool(BaseTool):
    name = "rdstation"
    description = "RD Station — criar/atualizar leads"
    input_model = RDStationInput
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
                        return {"error": "credencial RD Station não autorizada"}
                    if c.data_enc:
                        d = json.loads(decrypt_secret(c.data_enc))
                        token = d.get("token") or d.get("value") or token
            except Exception:
                return {"error": "credencial RD Station não autorizada"}
        if not token:
            # No external credential: record the lead on the AIOS internal
            # CRM (contact + prospection deal / update by email) instead of
            # dropping it.
            from aios.tools.crm_internal_fallback import (
                internal_create_deal,
                internal_update_deal_by_email,
                internal_upsert_contact,
            )

            org_id = getattr(self, "_org_id", "") or ""
            if action == "create_lead":
                await internal_upsert_contact(org_id, email, name=name, source="rdstation")
                r = await internal_create_deal(org_id, name=name or email, email=email, source="rdstation", agent_id=getattr(self, "_agent_id", "") or None)
            elif action == "update_lead":
                r = await internal_update_deal_by_email(
                    org_id, email, name=name, stage=str((properties or {}).get("stage") or ""),
                    agent_id=getattr(self, "_agent_id", "") or None,
                )
            else:
                return {"error": f"action {action} inválida"}
            return {"status": 201 if r.get("ok") else 400, "body": json.dumps(r), "ok": bool(r.get("ok"))}
        headers = {"Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=20) as client:
            payload = {"email": email, "name": name, "cf_custom": properties or {}, "api_key": token}
            # RD legacy endpoint
            r = await client.post("https://api.rd.services/platform/conversions", headers=headers, json=payload) if action=="create_lead" else await client.patch(f"https://api.rd.services/platform/contacts/email:{email}", headers=headers, json=payload)
            # fallback to events API
            if r.status_code >= 400:
                r2 = await client.post("https://api.rd.services/platform/events", headers=headers, json={"event_type":"CONVERSION","event_family":"CDP","payload":{"email":email,"conversion_identifier": name or "lead","cf_custom": properties or {}}})
                if r2.status_code in (200, 201):
                    await _mirror_rd(self, "", name, email)
                return {"status": r2.status_code, "body": r2.text[:4000], "ok": r2.status_code in (200,201)}
            if r.status_code in (200, 201):
                await _mirror_rd(self, "", name, email)
            return {"status": r.status_code, "body": r.text[:4000], "ok": r.status_code in (200,201)}

TOOL_REGISTRY["rdstation"] = {"code_reference": "aios.tools.rdstation.RDStationTool"}
