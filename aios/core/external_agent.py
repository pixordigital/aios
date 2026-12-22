"""External HTTP agent adapter (BYO agent).

An agent with agent_type="external_http" runs outside AIOS. AIOS POSTs the
instruction to extra_data.webhook_url; the external service either answers
200 {"output": "..."} synchronously, or 202 and later POSTs the result to
the callback endpoint with the per-run token (async mode for long tasks).

Auth to the webhook: extra_data.credential_id (scoped credential, Bearer)
preferred, else extra_data.webhook_secret_env (env var name holding the
Bearer secret). No auth configured = no header (local/trusted webhooks).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import uuid

logger = logging.getLogger(__name__)

EXTERNAL_AGENT_TYPE = "external_http"
_RESULT_KEY = "aios:extcb:{task_id}"
_META_KEY = "aios:extcb:meta:{task_id}"


def is_external_agent(agent) -> bool:
    return str(getattr(agent, "agent_type", "") or "") == EXTERNAL_AGENT_TYPE


class ExternalAgentError(RuntimeError):
    """External agent run failed (config, HTTP, timeout, or gate denial)."""


async def _redis():
    from aios.tasks.queue import get_redis_pool

    return await get_redis_pool()


async def verify_and_store_callback(task_id: str, token: str, output: str | None, error: str | None) -> bool:
    """Verify the per-run callback token and store the external result."""
    try:
        pool = await _redis()
        raw_meta = await pool.get(_META_KEY.format(task_id=task_id))
        if not raw_meta:
            return False
        if isinstance(raw_meta, bytes):
            raw_meta = raw_meta.decode()
        meta = json.loads(raw_meta)
        if not hmac.compare_digest(str(meta.get("token") or ""), str(token or "")):
            return False
        await pool.set(
            _RESULT_KEY.format(task_id=task_id),
            json.dumps({"output": output or "", "error": error or ""}),
            ex=3600,
        )
        await pool.delete(_META_KEY.format(task_id=task_id))
        return True
    except Exception:
        logger.exception("external callback store failed task=%s", task_id)
        return False


class ExternalHttpAgent:
    """AgentRuntime-shaped runner for webhook-backed external agents."""

    stage_provenance = None
    last_tool_calls = 0

    def __init__(self, agent, attribution: dict | None = None, transport=None):
        self.agent = agent
        self._attribution = dict(attribution or {})
        self._transport = transport
        ex = getattr(agent, "extra_data", None) or {}
        self._extra = ex if isinstance(ex, dict) else {}

    @property
    def _url(self) -> str:
        return str(self._extra.get("webhook_url") or "").strip()

    @property
    def _timeout(self) -> float:
        try:
            value = float(self._extra.get("timeout_seconds") or 120)
        except (TypeError, ValueError):
            value = 120.0
        return min(600.0, max(5.0, value))

    async def _auth_headers(self, db) -> dict:
        cred_id = self._extra.get("credential_id")
        if cred_id and db is not None:
            try:
                from aios.core.credential_scope import resolve_scoped_credential
                from aios.core.secrets import decrypt_secret

                cred = await resolve_scoped_credential(
                    db, str(cred_id),
                    org_id=str(self.agent.org_id), agent_id=str(self.agent.id),
                    tool_name="external_http_run",
                )
                if cred is not None:
                    return {"Authorization": f"Bearer {decrypt_secret(cred.data_enc)}"}
            except Exception:
                logger.warning("external agent credential resolve failed", exc_info=True)
        env_name = str(self._extra.get("webhook_secret_env") or "")
        if env_name and os.environ.get(env_name):
            return {"Authorization": f"Bearer {os.environ[env_name]}"}
        return {}

    async def _wait_callback(self, task_id: str) -> str:
        pool = await _redis()
        key = _RESULT_KEY.format(task_id=task_id)
        interval = 2.0
        try:
            interval = float(self._extra.get("poll_interval_seconds") or 2)
        except (TypeError, ValueError):
            pass
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._timeout
        while loop.time() < deadline:
            raw = await pool.get(key)
            if raw:
                if isinstance(raw, bytes):
                    raw = raw.decode()
                data = json.loads(raw)
                if data.get("error"):
                    raise ExternalAgentError(f"external agent error: {data['error']}")
                return str(data.get("output") or "")
            await asyncio.sleep(max(0.05, interval))
        raise ExternalAgentError("external agent callback timeout")

    async def run(self, conversation_id: str, user_message: str, db=None, approved_hitl=None) -> str:
        if not self._url:
            raise ExternalAgentError("external agent missing extra_data.webhook_url")
        org_id = str(getattr(self.agent, "org_id", "") or "")
        if db is not None:
            # Same per-run gate as AgentRuntime, fail closed.
            from aios.core.limits import check_org_limits

            try:
                allowed, reason = await check_org_limits(
                    org_id, db, agent_id=str(self.agent.id), reserve=True
                )
            except Exception:
                raise ExternalAgentError("usage check unavailable")
            if not allowed:
                raise ExternalAgentError(reason)

        import httpx

        task_id = uuid.uuid4().hex
        callback_token = uuid.uuid4().hex
        pool = None
        try:
            pool = await _redis()
            await pool.set(
                _META_KEY.format(task_id=task_id),
                json.dumps({
                    "token": callback_token,
                    "agent_id": str(self.agent.id), "org_id": org_id,
                    "digest": hashlib.sha256(callback_token.encode()).hexdigest()[:16],
                }),
                ex=int(self._timeout) + 120,
            )
        except Exception:
            pool = None  # sync mode still works without Redis

        headers = {"X-AIOS-Task-Id": task_id}
        headers.update(await self._auth_headers(db))
        payload = {
            "task_id": task_id,
            "agent_id": str(self.agent.id),
            "org_id": org_id,
            "conversation_id": conversation_id or "",
            "instruction": user_message,
            "attribution": self._attribution,
            "callback": {
                "path": "/api/agents/external/callback",
                "token": callback_token,
                "task_id": task_id,
            },
        }
        client_kwargs = {"timeout": self._timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            try:
                resp = await client.post(self._url, json=payload, headers=headers)
            except httpx.HTTPError as exc:
                raise ExternalAgentError(f"external agent request failed: {exc}") from exc

        if resp.status_code == 202:
            if pool is None:
                raise ExternalAgentError("external agent async mode requires Redis")
            output = await self._wait_callback(task_id)
        elif resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                data = {"output": resp.text}
            if isinstance(data, dict) and data.get("error"):
                raise ExternalAgentError(f"external agent error: {data['error']}")
            output = str((data or {}).get("output") or (data or {}).get("result") or "") if isinstance(data, dict) else str(data or "")
        else:
            raise ExternalAgentError(
                f"external agent HTTP {resp.status_code}: {resp.text[:300]}"
            )
        if not output.strip():
            raise ExternalAgentError("external agent returned empty output")

        if db is not None:
            try:
                from aios.core.limits import track_usage

                await track_usage(
                    org_id, db, messages=1, tokens=0, llm_calls=0, cost_usd=0.0,
                    cost_kind="external",
                    attribution={**self._attribution, "external_http": True, "task_id": task_id},
                )
            except Exception:
                logger.debug("external agent usage tracking failed", exc_info=True)
        return output

    async def run_stream(self, conversation_id: str, user_message: str, db=None, approved_hitl=None):
        from aios.core.providers import STREAM_DONE, STREAM_TOKEN

        output = await self.run(conversation_id, user_message, db, approved_hitl)
        yield {"type": STREAM_TOKEN, "content": output}
        yield {"type": STREAM_DONE}
