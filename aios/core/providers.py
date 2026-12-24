"""Multi-LLM providers — OpenRouter, Ollama, OpenAI, Anthropic."""

import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from typing import AsyncGenerator

import httpx

from aios.config import settings

logger = logging.getLogger(__name__)

# SSE event types for streaming
STREAM_TOKEN = "token"
STREAM_DONE = "done"
STREAM_ERROR = "error"
STREAM_TOOL_CALL = "tool_call"

# --- Retry / Circuit Breaker ---

_MAX_RETRIES = 3
_BASE_DELAY = 1.0

# circuit breaker per (provider_class, model): 0 = open, 1 = half-open, 2 = closed
_circuits: dict[str, dict] = {}
_CIRCUIT_TIMEOUT = 60.0  # seconds before half-open retry


def _circuit_key(provider_cls: type, model: str) -> str:
    return f"{provider_cls.__name__}:{model}"


def _circuit_allowed(key: str) -> bool:
    state = _circuit_state(key)
    if state["status"] == "open":
        if time.time() - state["last_failure"] > _CIRCUIT_TIMEOUT:
            state["status"] = "half-open"
            _circuits[key] = state
            return True
        return False
    return True


def _circuit_state(key: str) -> dict:
    if key not in _circuits:
        _circuits[key] = {"status": "closed", "failures": 0, "last_failure": 0.0}
    return _circuits[key]


def _circuit_record_failure(key: str):
    state = _circuit_state(key)
    state["failures"] += 1
    state["last_failure"] = time.time()
    if state["failures"] >= 3:
        state["status"] = "open"
        logger.warning("Circuit breaker OPEN for %s", key)


def _circuit_record_success(key: str):
    state = _circuit_state(key)
    state["failures"] = 0
    state["status"] = "closed"


_RETRYABLE_ERRORS = (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError)


async def _retry(fn, provider_cls: type, model: str, *args, **kw):
    """Call fn with retry + circuit breaker."""
    ck = _circuit_key(provider_cls, model)
    if not _circuit_allowed(ck):
        raise LLMError(f"Circuit breaker open for {model}")

    last_err: Exception | None = None
    for attempt in range(_MAX_RETRIES + 1):
        try:
            result = await fn(*args, **kw)
            _circuit_record_success(ck)
            return result
        except RateLimitError as e:
            last_err = e
            if attempt < _MAX_RETRIES:
                delay = _BASE_DELAY * (2 ** attempt)
                logger.warning("Retry %d/%d for %s on rate limit: %.1fs", attempt+1, _MAX_RETRIES, model, delay)
                await asyncio.sleep(delay)
        except LLMError:
            raise  # non-retryable (auth, 404)
        except httpx.HTTPStatusError as e:
            code = e.response.status_code if e.response is not None else 0
            if 400 <= code < 500 and code != 429:
                # No URL in the message: httpx text embeds the endpoint, which
                # users open in a browser (GET) and hit "only POST" 404s.
                raise LLMError(f"HTTP {code} from provider") from e
            last_err = e
            if attempt < _MAX_RETRIES:
                delay = _BASE_DELAY * (2 ** attempt)
                logger.warning("Retry %d/%d for %s on HTTP %s: %.1fs", attempt+1, _MAX_RETRIES, model, code, delay)
                await asyncio.sleep(delay)
        except _RETRYABLE_ERRORS as e:
            last_err = e
            if attempt < _MAX_RETRIES:
                delay = _BASE_DELAY * (2 ** attempt)
                logger.warning("Retry %d/%d for %s after %s: %.1fs", attempt+1, _MAX_RETRIES, model, type(e).__name__, delay)
                await asyncio.sleep(delay)
        except Exception as e:
            last_err = e
            if attempt < _MAX_RETRIES:
                delay = _BASE_DELAY * (2 ** attempt)
                logger.warning("Retry %d/%d for %s on unexpected error: %s", attempt+1, _MAX_RETRIES, model, e)
                await asyncio.sleep(delay)
    _circuit_record_failure(ck)
    if isinstance(last_err, httpx.HTTPStatusError):
        code = last_err.response.status_code if last_err.response is not None else 0
        raise LLMError(f"HTTP {code} from provider after retries for {model}")
    raise LLMError(f"All {_MAX_RETRIES+1} retries failed for {model}: {last_err}")


# Deterministic static fallback chain. Used only when no registry/health config
# provides a better candidate. Kept explicit for backward compat.
_FALLBACK_CHAIN = {
    "openai/gpt-4o": ["openai/gpt-4o-mini", "anthropic-direct/claude-sonnet-4-20250514"],
    "anthropic-direct/claude-sonnet-4-20250514": ["openai/gpt-4o", "openai/gpt-4o-mini"],
}


def _fallback_models(model: str, *, registry_entries: list | None = None, org_extra: dict | None = None) -> list[str]:
    """Fallback candidates, registry/health-aware when possible.

    Deterministic order: approved+healthy registry candidates in same capability
    class/tier, then static chain. Static chain is marked fallback reason.
    """
    candidates: list[str] = []
    if registry_entries:
        try:
            current = next((e for e in registry_entries if getattr(e, "model_key", "") == model), None)
            cur_tier = getattr(current, "tier", None)
            cur_caps = set(getattr(current, "capabilities", []) or [])
            for e in registry_entries:
                key = getattr(e, "model_key", None)
                if not key or key == model or not getattr(e, "approved", False):
                    continue
                if cur_tier is not None and getattr(e, "tier", None) != cur_tier:
                    continue
                caps = set(getattr(e, "capabilities", []) or [])
                if cur_caps and not cur_caps.issubset(caps):
                    continue
                try:
                    enforce_model_runtime_policy(key, org_extra=org_extra, registry_entries=registry_entries)
                except LLMError:
                    continue
                health = provider_health(key)
                if not health.get("available", False):
                    continue
                candidates.append(key)
        except Exception:
            candidates = []
    # deterministic static fallback after registry candidates
    for m in _FALLBACK_CHAIN.get(model, []):
        if m not in candidates:
            candidates.append(m)
    return candidates


def _usage_from_openai(data: dict) -> dict:
    u = data.get("usage") or {}
    details = u.get("prompt_tokens_details") or {}
    return {
        "input_tokens": u.get("prompt_tokens", 0) or 0,
        "output_tokens": u.get("completion_tokens", 0) or 0,
        "cached_tokens": details.get("cached_tokens", 0) or 0,
        "total_tokens": u.get("total_tokens", 0) or 0,
    }


def _usage_from_anthropic(data: dict) -> dict:
    u = data.get("usage") or {}
    inp = u.get("input_tokens", 0) or 0
    out = u.get("output_tokens", 0) or 0
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cached_tokens": u.get("cache_read_input_tokens", 0) or 0,
        "total_tokens": inp + out,
    }


def _usage_from_ollama(data: dict) -> dict:
    inp = data.get("prompt_eval_count", 0) or 0
    out = data.get("eval_count", 0) or 0
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cached_tokens": 0,
        "total_tokens": inp + out,
    }


class LLMProvider(ABC):
    """Base class for all LLM providers."""

    requires_key = True

    def health_check(self, model: str = "") -> dict:
        """Credential + circuit state; no network call and no secret exposure."""
        key_ok = bool(getattr(self, "api_key", None)) if self.requires_key else True
        prefix = f"{type(self).__name__}:"
        states = [
            s for k, s in _circuits.items()
            if k.startswith(prefix) and (not model or k == prefix + model)
        ]
        open_circuit = any(
            s["status"] == "open" and time.time() - s["last_failure"] <= _CIRCUIT_TIMEOUT
            for s in states
        )
        return {
            "provider": type(self).__name__,
            "model": model,
            "available": key_ok and not open_circuit,
            "credentials_configured": key_ok,
            "circuit": "open" if open_circuit else "closed",
        }

    @abstractmethod
    async def chat(
        self,
        messages: list[dict],
        model: str = "openai/gpt-4o",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> dict:
        ...

    async def chat_stream(
        self,
        messages: list[dict],
        model: str = "openai/gpt-4o",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
    ) -> AsyncGenerator[dict, None]:
        result = await self.chat(messages, model, temperature, max_tokens, tools)
        content = result.get("content", "") or ""
        if content:
            yield {"type": STREAM_TOKEN, "content": content}
        if result.get("tool_calls"):
            yield {"type": STREAM_TOOL_CALL, "tool_calls": result["tool_calls"]}
        yield {"type": STREAM_DONE}

    async def chat_retry(self, *args, **kw) -> dict:
        """Call chat with retry + circuit breaker."""
        return await _retry(lambda: self.chat(*args, **kw), type(self), kw.get("model", "unknown"))

    async def chat_stream_retry(self, *args, **kw) -> AsyncGenerator[dict, None]:
        """Stream with retry on connection errors."""
        ck = _circuit_key(type(self), kw.get("model", "unknown"))
        if not _circuit_allowed(ck):
            yield {"type": STREAM_ERROR, "error": f"Circuit breaker open for {kw.get('model', 'unknown')}"}
            return
        # `started` is the guard against replaying a partial stream. Events
        # already yielded cannot be taken back, so retrying after the first one
        # re-sent the whole prefix to the caller — duplicated text, and any tool
        # call in the prefix executed twice. Only a stream that failed before
        # emitting anything is safe to replay.
        started = False
        for attempt in range(_MAX_RETRIES + 1):
            try:
                async for ev in self.chat_stream(*args, **kw):
                    started = True
                    yield ev
                _circuit_record_success(ck)
                return
            except _RETRYABLE_ERRORS as e:
                if started:
                    # Half a response is already in the caller's hands. Replaying
                    # would duplicate it, so surface the error instead.
                    _circuit_record_failure(ck)
                    yield {
                        "type": STREAM_ERROR,
                        "error": f"Stream failed mid-response: {e}",
                    }
                    return
                if attempt < _MAX_RETRIES:
                    delay = _BASE_DELAY * (2 ** attempt)
                    logger.warning("Stream retry %d/%d after %s", attempt+1, _MAX_RETRIES, type(e).__name__)
                    await asyncio.sleep(delay)
                else:
                    _circuit_record_failure(ck)
                    yield {"type": STREAM_ERROR, "error": f"Stream failed after retries: {e}"}
                    return
            except Exception as e:
                yield {"type": STREAM_ERROR, "error": str(e)}
                return


def _runtime_org_context(org_extra: dict | None = None) -> tuple[str | None, dict | None]:
    try:
        from aios.core.router import current_org_extra, current_org_id

        org_id = current_org_id.get()
        extra = org_extra if org_extra is not None else current_org_extra.get()
        return org_id, extra if isinstance(extra, dict) else None
    except Exception:
        return None, org_extra if isinstance(org_extra, dict) else None


def _registry_entries_for_org(org_id: str | None, org_extra: dict | None) -> list | None:
    if not org_id and not (org_extra or {}).get("model_policy"):
        # No org context and no explicit policy: keep legacy behavior cheap.
        return None
    try:
        import asyncio
        from sqlalchemy import or_, select
        from aios.db.backend import db_session
        from aios.governance.model_intelligence import ModelRegistryEntry

        async def _load():
            async with db_session() as db:
                q = select(ModelRegistryEntry)
                if org_id:
                    q = q.where(or_(ModelRegistryEntry.org_id == org_id, ModelRegistryEntry.org_id.is_(None)))
                return list((await db.execute(q)).scalars().all())

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(_load())
        # In async context, avoid blocking; caller must pass preloaded entries.
        return None
    except Exception:
        return None


def enforce_model_runtime_policy(
    model: str,
    *,
    org_extra: dict | None = None,
    registry_entries: list | None = None,
    defer_registry: bool = False,
) -> dict:
    """Pre-call guard: org allow/deny + registry eligibility when enforced.

    Backward-compatible: no policy and no registry entries => allow.
    Async running loop with no preloaded entries: enforce policy allow/deny;
    registry DB load deferred. Fail closed only when require_registry_approval
    and caller did not explicitly defer (runtime must check before LLM call).
    """
    org_id, extra = _runtime_org_context(org_extra)
    entries = registry_entries
    async_deferred = False
    if entries is None:
        try:
            import asyncio

            asyncio.get_running_loop()
            in_loop = True
        except RuntimeError:
            in_loop = False
        if in_loop:
            async_deferred = True
            entries = None
        else:
            entries = _registry_entries_for_org(org_id, extra)

    from aios.core.router import model_runtime_eligible, _org_model_policy

    if async_deferred:
        policy = _org_model_policy(extra)
        if model in policy["denied_models"]:
            raise LLMError(f"Model policy denied: model denied by org policy ({model})")
        allowed = policy["allowed_models"]
        if allowed and model not in allowed:
            raise LLMError(f"Model policy denied: model not in org allowlist ({model})")
        if policy["require_registry_approval"] and not defer_registry:
            raise LLMError(
                "Model policy denied: registry approval required but registry entries unavailable in async context; pass registry_entries"
            )
        logger.warning(
            "model policy registry check deferred model=%s org=%s required=%s explicit=%s",
            model, org_id, bool(policy["require_registry_approval"]), defer_registry,
        )
        return {
            "org_id": org_id,
            "model": model,
            "registry_check": "deferred_async",
            "registry_enforced": bool(policy["require_registry_approval"]) and not defer_registry,
            "registry_warning": "registry_entries_required_async" if policy["require_registry_approval"] else "registry_unavailable_fallback",
            "defer_registry": defer_registry,
            "policy": policy,
        }

    ok, reason, meta = model_runtime_eligible(model, org_extra=extra, registry_entries=entries)
    if not ok:
        logger.warning("model policy denied model=%s org=%s reason=%s meta=%s", model, org_id, reason, meta)
        raise LLMError(f"Model policy denied: {reason}")
    meta = dict(meta or {})
    meta["org_id"] = org_id
    meta["model"] = model
    return meta


def get_provider(
    model: str,
    api_key: str | None = None,
    *,
    org_extra: dict | None = None,
    registry_entries: list | None = None,
    defer_registry: bool = False,
) -> LLMProvider:
    """Route to correct provider based on model name prefix."""
    enforce_model_runtime_policy(
        model, org_extra=org_extra, registry_entries=registry_entries, defer_registry=defer_registry
    )
    if model.startswith("ollama/"):
        return OllamaProvider()
    elif model.startswith("opencode/"):
        return OpenRouterProvider(api_key)  # uses OpenRouter endpoint
    elif model.startswith("openai-direct/"):
        return OpenAIProvider(api_key)
    elif model.startswith("anthropic-direct/"):
        return AnthropicProvider(api_key)
    else:
        return OpenRouterProvider(api_key)


def provider_health(model: str, api_key: str | None = None) -> dict:
    return get_provider(model, api_key=api_key).health_check(model)


# ─── OpenRouter ───

def _with_cache_control(messages: list[dict], model: str) -> list[dict]:
    """Mark the first system message for ephemeral prompt caching.

    Only Anthropic models on OpenRouter accept `cache_control` content
    blocks; other providers ignore/reject them (OpenAI caches repeated
    prefixes automatically server-side). Returns a copy — caller's
    message list is never mutated.
    """
    if not (model or "").startswith("anthropic/"):
        return messages
    out = []
    marked = False
    for m in messages:
        m = dict(m)
        if not marked and m.get("role") == "system" and isinstance(m.get("content"), str):
            m["content"] = [{
                "type": "text",
                "text": m["content"],
                "cache_control": {"type": "ephemeral"},
            }]
            marked = True
        out.append(m)
    return out


class OpenRouterProvider(LLMProvider):
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or settings.openrouter_api_key

    async def chat(
        self,
        messages: list[dict],
        model: str = "openai/gpt-4o",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> dict:
        body = {
            "model": model,
            "messages": _with_cache_control(messages, model),
            "temperature": temperature,
            "max_tokens": min(max_tokens, 16384),
        }
        if tools:
            body["tools"] = tools
        if tool_choice:
            body["tool_choice"] = tool_choice

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{settings.openrouter_base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://github.com/pixor/aios",
                },
                json=body,
            )
            if resp.status_code == 401:
                raise LLMError("OpenRouter auth failed")
            if resp.status_code >= 400:
                # Surface OpenRouter's own reason: guardrail exclusions (404)
                # carry it in error.message; upstream 429s (e.g. GLM free on
                # Decart) in error.metadata.raw. httpx default text only has
                # the URL + Mozilla boilerplate.
                detail = ""
                try:
                    err = resp.json().get("error") or {}
                    detail = (((err.get("metadata") or {}).get("raw") or err.get("message") or "")
                              .replace("\n", " "))
                except Exception:
                    detail = ""
                text = f"OpenRouter {resp.status_code}: {detail}"[:400] if detail else f"OpenRouter HTTP {resp.status_code}"
                if resp.status_code == 429:
                    raise RateLimitError(text)
                raise LLMError(text)
            data = resp.json()
            message = data["choices"][0]["message"]
            message["usage"] = _usage_from_openai(data)
            return message

    async def chat_stream(
        self,
        messages: list[dict],
        model: str = "openai/gpt-4o",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
    ) -> AsyncGenerator[dict, None]:
        body = {
            "model": model,
            "messages": _with_cache_control(messages, model),
            "temperature": temperature,
            "max_tokens": min(max_tokens, 16384),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            body["tools"] = tools

        async with httpx.AsyncClient(timeout=300) as client:
            async with client.stream(
                "POST",
                f"{settings.openrouter_base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://github.com/pixor/aios",
                    "Accept": "text/event-stream",
                },
                json=body,
            ) as resp:
                if resp.status_code != 200:
                    text = (await resp.aread()).decode(errors="replace")
                    if resp.status_code == 401:
                        yield {"type": STREAM_ERROR, "error": "OpenRouter auth failed"}
                    elif resp.status_code == 429:
                        detail = ""
                        try:
                            err = json.loads(text).get("error") or {}
                            detail = (((err.get("metadata") or {}).get("raw") or err.get("message") or "")
                                      .replace("\n", " "))[:300]
                        except Exception:
                            detail = ""
                        yield {"type": STREAM_ERROR, "error": f"OpenRouter 429: {detail}" if detail else "OpenRouter rate limited"}
                    else:
                        yield {"type": STREAM_ERROR, "error": f"HTTP {resp.status_code}: {text[:200]}"}
                    return

                content_parts = []
                tool_calls_acc = {}
                usage = None
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or [{}]
                    delta = choices[0].get("delta", {}) or {}
                    if delta.get("content"):
                        content_parts.append(delta["content"])
                        yield {"type": STREAM_TOKEN, "content": delta["content"]}

                    tc = delta.get("tool_calls")
                    if tc:
                        for tcc in tc:
                            idx = tcc.get("index", 0)
                            if idx not in tool_calls_acc:
                                fn = tcc.get("function", {})
                                tool_calls_acc[idx] = {
                                    "id": tcc.get("id", f"call_{idx}"),
                                    "type": "function",
                                    "function": {"name": fn.get("name", ""), "arguments": fn.get("arguments", "")},
                                }
                            else:
                                fn = tcc.get("function", {})
                                tool_calls_acc[idx]["function"]["arguments"] += fn.get("arguments", "")

                if tool_calls_acc:
                    tcs = [v for _, v in sorted(tool_calls_acc.items())]
                    yield {"type": STREAM_TOOL_CALL, "tool_calls": tcs}

                yield {"type": STREAM_DONE, "usage": _usage_from_openai({"usage": usage})}


# ─── OpenAI (direct) ───

class OpenAIProvider(LLMProvider):
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or settings.openai_api_key

    async def chat(
        self,
        messages: list[dict],
        model: str = "gpt-4o",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> dict:
        body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": min(max_tokens, 16384),
        }
        if tools:
            body["tools"] = tools
        if tool_choice:
            body["tool_choice"] = tool_choice

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            if resp.status_code == 401:
                raise LLMError("OpenAI auth failed")
            resp.raise_for_status()
            data = resp.json()
            message = data["choices"][0]["message"]
            message["usage"] = _usage_from_openai(data)
            return message

    async def chat_stream(
        self,
        messages: list[dict],
        model: str = "gpt-4o",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
    ) -> AsyncGenerator[dict, None]:
        body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": min(max_tokens, 16384),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            body["tools"] = tools

        async with httpx.AsyncClient(timeout=300) as client:
            async with client.stream(
                "POST",
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                json=body,
            ) as resp:
                if resp.status_code != 200:
                    text = (await resp.aread()).decode(errors="replace")
                    yield {"type": STREAM_ERROR, "error": f"OpenAI HTTP {resp.status_code}: {text[:200]}"}
                    return

                content_parts = []
                tool_calls_acc = {}
                usage = None
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or [{}]
                    delta = choices[0].get("delta", {}) or {}
                    if delta.get("content"):
                        content_parts.append(delta["content"])
                        yield {"type": STREAM_TOKEN, "content": delta["content"]}

                    tc = delta.get("tool_calls")
                    if tc:
                        for tcc in tc:
                            idx = tcc.get("index", 0)
                            if idx not in tool_calls_acc:
                                fn = tcc.get("function", {})
                                tool_calls_acc[idx] = {
                                    "id": tcc.get("id", f"call_{idx}"),
                                    "type": "function",
                                    "function": {"name": fn.get("name", ""), "arguments": fn.get("arguments", "")},
                                }
                            else:
                                fn = tcc.get("function", {})
                                tool_calls_acc[idx]["function"]["arguments"] += fn.get("arguments", "")

                if tool_calls_acc:
                    tcs = [v for _, v in sorted(tool_calls_acc.items())]
                    yield {"type": STREAM_TOOL_CALL, "tool_calls": tcs}

                yield {"type": STREAM_DONE, "usage": _usage_from_openai({"usage": usage})}


# ─── Anthropic (direct) ───

class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or settings.anthropic_api_key

    @staticmethod
    def _to_anthropic_msgs(messages: list[dict]) -> tuple[str, list[dict]]:
        system = ""
        anthropic_messages = []
        for m in messages:
            if m["role"] == "system":
                # Join all system blocks (prompt + identity + memory + skills
                # hints): overwriting kept only the last one.
                text = m["content"] if isinstance(m["content"], str) else str(m["content"])
                system = f"{system}\n\n{text}" if system else text
            elif m["role"] == "user":
                anthropic_messages.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                anthro = {"role": "assistant", "content": m.get("content", "")}
                if m.get("tool_calls"):
                    anthropic_messages.append(anthro)
                    for tc in m["tool_calls"]:
                        fn = tc.get("function", {})
                        anthropic_messages.append({
                            "role": "assistant",
                            "content": f"Tool use: {fn.get('name', '')}({fn.get('arguments', '')})"
                        })
                else:
                    anthropic_messages.append(anthro)
            elif m["role"] == "tool":
                anthropic_messages.append({"role": "user", "content": f"Tool result: {m['content']}"})
        return system, anthropic_messages

    @staticmethod
    def _to_openai_tools(tools: list[dict] | None) -> list[dict] | None:
        if not tools:
            return None
        return [{
            "name": t["function"]["name"],
            "description": t["function"].get("description", ""),
            "input_schema": t["function"].get("parameters", {}),
        } for t in tools]

    async def chat(
        self,
        messages: list[dict],
        model: str = "claude-sonnet-4-20250514",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> dict:
        system, anthropic_messages = self._to_anthropic_msgs(messages)
        body = {
            "model": model,
            "max_tokens": min(max_tokens, 16384),
            "messages": anthropic_messages,
        }
        if system:
            # Ephemeral prompt cache on the (stable) system prefix.
            body["system"] = [{
                "type": "text", "text": system,
                "cache_control": {"type": "ephemeral"},
            }]
        anthro_tools = self._to_openai_tools(tools)
        if anthro_tools:
            body["tools"] = anthro_tools
        if tool_choice:
            # anthropic uses {type: "tool", name: "..."} format
            if isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
                body["tool_choice"] = {"type": "tool", "name": tool_choice["function"]["name"]}
            else:
                body["tool_choice"] = tool_choice

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            if resp.status_code == 401:
                raise LLMError("Anthropic auth failed")
            resp.raise_for_status()
            data = resp.json()

            choice: dict[str, object] = {"role": "assistant", "content": ""}
            for block in data.get("content", []):
                if block["type"] == "text":
                    choice["content"] = block["text"]
                elif block["type"] == "tool_use":
                    calls = choice.get("tool_calls")
                    if not isinstance(calls, list):
                        calls = []
                        choice["tool_calls"] = calls
                    calls.append({
                        "id": block["id"],
                        "type": "function",
                        "function": {
                            "name": block["name"],
                            "arguments": str(block.get("input", {})),
                        },
                    })
            choice["usage"] = _usage_from_anthropic(data)
            return choice

    async def chat_stream(
        self,
        messages: list[dict],
        model: str = "claude-sonnet-4-20250514",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
    ) -> AsyncGenerator[dict, None]:
        system, anthropic_messages = self._to_anthropic_msgs(messages)
        body = {
            "model": model,
            "max_tokens": min(max_tokens, 16384),
            "messages": anthropic_messages,
            "stream": True,
        }
        if system:
            # Ephemeral prompt cache on the (stable) system prefix.
            body["system"] = [{
                "type": "text", "text": system,
                "cache_control": {"type": "ephemeral"},
            }]
        anthro_tools = self._to_openai_tools(tools)
        if anthro_tools:
            body["tools"] = anthro_tools

        content_acc = []
        current_tool = None
        anthropic_usage: dict = {}

        async with httpx.AsyncClient(timeout=300) as client:
            async with client.stream(
                "POST",
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                json=body,
            ) as resp:
                if resp.status_code != 200:
                    text = (await resp.aread()).decode(errors="replace")
                    yield {"type": STREAM_ERROR, "error": f"Anthropic HTTP {resp.status_code}: {text[:200]}"}
                    return

                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    etype = event.get("type", "")
                    if etype == "message_start":
                        anthropic_usage = dict(event.get("message", {}).get("usage") or {})
                    elif etype == "message_delta":
                        u = event.get("usage") or {}
                        if u.get("output_tokens") is not None:
                            anthropic_usage["output_tokens"] = u["output_tokens"]
                    elif etype == "content_block_start":
                        block = event.get("content_block", {})
                        if block.get("type") == "tool_use":
                            current_tool = {
                                "id": block.get("id", ""),
                                "name": block.get("name", ""),
                                "input": "",
                            }
                    elif etype == "content_block_delta":
                        delta = event.get("delta", {})
                        if delta.get("type") == "text_delta":
                            text = delta.get("text", "")
                            content_acc.append(text)
                            yield {"type": STREAM_TOKEN, "content": text}
                        elif delta.get("type") == "input_json_delta":
                            if current_tool:
                                current_tool["input"] += delta.get("partial_json", "")
                    elif etype == "content_block_stop" and current_tool:
                        tool_calls = [{
                            "id": current_tool["id"],
                            "type": "function",
                            "function": {
                                "name": current_tool["name"],
                                "arguments": current_tool["input"],
                            },
                        }]
                        yield {"type": STREAM_TOOL_CALL, "tool_calls": tool_calls}
                        current_tool = None

                yield {"type": STREAM_DONE, "usage": _usage_from_anthropic({"usage": anthropic_usage})}


# ─── Ollama (local) ───

class OllamaProvider(LLMProvider):
    requires_key = False

    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")

    async def chat(
        self,
        messages: list[dict],
        model: str = "llama3",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> dict:
        raw_model = model.removeprefix("ollama/")
        body = {
            "model": raw_model,
            "messages": messages,
            "options": {
                "temperature": temperature,
                "num_predict": min(max_tokens, 32768),
            },
            "stream": False,
        }
        if tools:
            body["tools"] = [t["function"] for t in tools]
        if tool_choice:
            body["tool_choice"] = tool_choice

        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.post(
                f"{self.base_url}/api/chat",
                json=body,
            )
            if resp.status_code == 404:
                raise LLMError(f"Ollama model '{raw_model}' not found. Run: ollama pull {raw_model}")
            resp.raise_for_status()
            data = resp.json()

            choice = {"role": "assistant", "content": data.get("message", {}).get("content", "")}
            if data.get("message", {}).get("tool_calls"):
                choice["tool_calls"] = [{
                    "id": f"call_{i}",
                    "type": "function",
                    "function": {
                        "name": tc["function"]["name"],
                        "arguments": str(tc["function"]["arguments"]),
                    },
                } for i, tc in enumerate(data["message"]["tool_calls"])]
            choice["usage"] = _usage_from_ollama(data)
            return choice

    async def chat_stream(
        self,
        messages: list[dict],
        model: str = "llama3",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
    ) -> AsyncGenerator[dict, None]:
        raw_model = model.removeprefix("ollama/")
        body = {
            "model": raw_model,
            "messages": messages,
            "options": {
                "temperature": temperature,
                "num_predict": min(max_tokens, 32768),
            },
            "stream": True,
        }
        if tools:
            body["tools"] = [t["function"] for t in tools]

        tool_calls_acc = {}
        ollama_usage: dict = {}
        async with httpx.AsyncClient(timeout=300) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/api/chat",
                json=body,
            ) as resp:
                if resp.status_code != 200:
                    text = (await resp.aread()).decode(errors="replace")
                    yield {"type": STREAM_ERROR, "error": f"Ollama HTTP {resp.status_code}: {text[:200]}"}
                    return

                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    msg = chunk.get("message", {})
                    if msg.get("content"):
                        yield {"type": STREAM_TOKEN, "content": msg["content"]}
                    if msg.get("tool_calls"):
                        for i, tc in enumerate(msg["tool_calls"]):
                            tool_calls_acc[i] = {
                                "id": f"call_{i}",
                                "type": "function",
                                "function": {
                                    "name": tc["function"]["name"],
                                    "arguments": str(tc["function"]["arguments"]),
                                },
                            }
                    if chunk.get("done"):
                        ollama_usage = chunk
                        break

                if tool_calls_acc:
                    tcs = [v for _, v in sorted(tool_calls_acc.items())]
                    yield {"type": STREAM_TOOL_CALL, "tool_calls": tcs}

                yield {"type": STREAM_DONE, "usage": _usage_from_ollama(ollama_usage)}


class LLMError(Exception):
    pass


class RateLimitError(LLMError):
    """429 from provider: transient (free/shared pools), safe to retry."""
