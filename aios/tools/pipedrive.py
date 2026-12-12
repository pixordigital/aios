from pydantic import BaseModel, Field
from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY
class PipedriveInput(BaseModel):
    action: str = Field(description="create_person|create_deal|create_activity")
    name: str = Field(default="")
    email: str = Field(default="")
    value: float = Field(default=0)
    properties: dict = Field(default_factory=dict)
    credential_id: str = Field(default="")
    api_token: str = Field(default="")

class PipedriveTool(BaseTool):
    name = "pipedrive"
    description = "Pipedrive CRM — pessoas, deals, atividades"
    input_model = PipedriveInput
    async def run(self, action: str, name: str = "", email: str = "", value: float = 0, properties: dict | None = None, credential_id: str = "", api_token: str = "") -> dict:
        import httpx, json
        from aios.db.engine import async_session
        from aios.core.credential_scope import resolve_scoped_credential
        from aios.core.secrets import decrypt_secret
        token = api_token
        domain = (properties or {}).pop("domain", "api.pipedrive.com")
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
                        return {"error": "credencial Pipedrive não autorizada"}
                    if c.data_enc:
                        d = json.loads(decrypt_secret(c.data_enc))
                        token = d.get("token") or d.get("value") or token
                        domain = d.get("domain", domain)
            except Exception:
                return {"error": "credencial Pipedrive não autorizada"}
        if not token:
            # No external credential: internal AIOS CRM is the system of
            # record — create person/deal/activity there instead of failing.
            from aios.tools.crm_internal_fallback import (
                internal_add_activity,
                internal_create_deal,
                internal_upsert_contact,
            )

            org_id = getattr(self, "_org_id", "") or ""
            if action == "create_person":
                r = await internal_upsert_contact(org_id, email, name=name, source="pipedrive")
            elif action == "create_deal":
                r = await internal_create_deal(org_id, name=name or email, email=email, value=value, source="pipedrive", agent_id=getattr(self, "_agent_id", "") or None)
            elif action == "create_activity":
                r = await internal_add_activity(org_id, summary=name, email=email, deal_id=str((properties or {}).get("deal_id") or ""))
            else:
                return {"error": f"action {action} inválida"}
            return {"status": 201 if r.get("ok") else 400, "ok": bool(r.get("ok")), "body": json.dumps(r)}
        base = f"https://{domain}/v1"
        async with httpx.AsyncClient(timeout=20) as client:
            if action == "create_person":
                r = await client.post(f"{base}/persons", params={"api_token": token}, json={"name": name, "email": email, **(properties or {})})
                return {"status": r.status_code, "body": r.text[:4000], "ok": r.status_code in (200,201)}
            elif action == "create_deal":
                r = await client.post(f"{base}/deals", params={"api_token": token}, json={"title": name or email, "value": value, **(properties or {})})
                internal_id = None
                if r.status_code in (200, 201):
                    try:
                        from aios.tools.crm_internal_fallback import internal_create_deal as _mirror

                        ext_id = ""
                        try:
                            ext_id = str((r.json().get("data") or {}).get("id") or "")
                        except Exception:
                            pass
                        mr = await _mirror(
                            getattr(self, "_org_id", "") or "", name=name or email, email=email,
                            value=value, source="pipedrive",
                            agent_id=getattr(self, "_agent_id", "") or None,
                            extra_data={"pipedrive_deal_id": ext_id} if ext_id else None,
                        )
                        internal_id = mr.get("id")
                    except Exception:
                        pass
                return {"status": r.status_code, "body": r.text[:4000], "ok": r.status_code in (200,201), "internal_id": internal_id}
            elif action == "create_activity":
                r = await client.post(f"{base}/activities", params={"api_token": token}, json={"subject": name, "type": "call", **(properties or {})})
                return {"status": r.status_code, "body": r.text[:4000]}
            return {"error": f"action {action} inválida"}

TOOL_REGISTRY["pipedrive"] = {"code_reference": "aios.tools.pipedrive.PipedriveTool"}
