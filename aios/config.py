import json
from pathlib import Path
from typing import Any
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="AIOS_", extra="ignore")
    app_name: str = "AIOS"  # provisional — update after brand name decision
    # Secure by default. This used to default to True, and that single flag
    # disabled the rate-limit middleware, switched CORS to allow_origins=["*"]
    # WITH allow_credentials=True, and skipped the production DB check -- so any
    # deployment that forgot AIOS_DEBUG came up wide open. Opt in explicitly.
    debug: bool = False
    # Deployment role. "all" keeps the single-process behavior. Split
    # deployments use api (HTTP only), worker (ARQ) and gateway (channel
    # pollers + cron). Unknown values refuse to boot.
    runtime_role: str = "all"
    # USD -> BRL. This was hardcoded as the literal 5.5 in ~40 places across
    # limits.py, billing.py, whatsapp_pricing.py and the dashboard templates, so
    # every cost figure in the product moved with the real exchange rate and
    # nobody could change it without editing a dozen files.
    usd_brl_rate: float = 5.5
    # Per-run USD ceiling for agents without an ICM stage binding. Stage
    # manifests stay authoritative; this only replaces the old unbounded
    # default for the ~2/3 of prod agents that declare no stage cap.
    # Env: AIOS_UNBOUND_AGENT_MAX_COST_USD (positive, finite only).
    unbound_agent_max_cost_usd: float = Field(default=1.0, gt=0.0, le=100.0, allow_inf_nan=False)
    crm_webhook_url: str = ""
    database_url: str = "sqlite+aiosqlite:///./aios.db"
    db_pool_size: int = 5
    db_max_overflow: int = 5
    # ARQ jobs run concurrently in one worker process. Each agent turn holds a
    # DB session and an LLM call, so 20 (the old hardcoded value) oversubscribed
    # a 4 vCPU box. Raise via AIOS_WORKER_MAX_JOBS on bigger hosts.
    worker_max_jobs: int = 5

    guardrail_deny_tools: str = ""  # comma-separated tool names that are never callable
    owner_ack_timeout_minutes: int = 15
    storage_backend: str = "local"  # "local" | "s3"
    # Where long-term vector memories live. "auto" = Postgres uses pgvector,
    # SQLite keeps the per-agent files in data/vectors/. Set to "sqlite" in
    # Postgres deployments to roll Phase 4 back without redeploying old code.
    vector_backend: str = "auto"  # "auto" | "postgres" | "sqlite"
    s3_bucket: str = ""
    s3_region: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_endpoint: str = ""  # for Supabase Storage, R2, MinIO
    s3_sse_enabled: bool = True  # Server-Side Encryption (SSE-S3)
    s3_versioning_enabled: bool = True  # Bucket versioning for ransomware protection
    db_backend: str = "sqlalchemy"  # "sqlalchemy"
    db_replica_backend: str = ""  # failover backend type, empty = no failover
    # Audit sink plumbing (fail-safe defaults; no external creds/SDK).
    audit_sink_path: str = ""  # AIOS_AUDIT_SINK_PATH
    audit_sink_mirror_path: str = ""  # AIOS_AUDIT_SINK_MIRROR_PATH (legacy file mirror)
    audit_sink_mirror_required: bool = False  # AIOS_AUDIT_SINK_MIRROR_REQUIRED
    audit_sink_external_kind: str = ""  # webhook_stub | file_queue_stub
    audit_sink_external_target: str = ""  # URL for webhook_stub, dir for file_queue_stub
    audit_sink_required: bool = False  # AIOS_AUDIT_SINK_REQUIRED (external stub/mirror strict)
    # Optional Postgres RLS org context. When True, DB sessions set
    # app.current_org_id from request/org context (SET LOCAL via set_config).
    # Fail-safe no-op on SQLite or when no org context is present. Default off:
    # enabling requires RLS scaffold rollout + app wiring validation.
    rls_context_enabled: bool = False
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    litellm_api_key: str = "sk-litellm"
    litellm_base_url: str = "http://litellm:4000"
    llm_provider: str = "openrouter"  # openrouter | litellm
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434"
    redis_url: str = ""  # e.g. redis://user:password@host:6379/0 SASL
    redis_username: str = ""  # SASL username (default = "default" quando só password)
    redis_password: str = ""  # used when redis_url lacks embedded creds (SASL)
    app_data_dir: str = "./data"

    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60  # reduced from 1440 for security
    jwt_refresh_expire_days: int = 30
    jwt_ed25519_private_key: str = ""  # Ed25519 private key (base64) for JWT signing
    jwt_ed25519_public_key: str = ""   # Ed25519 public key (base64) for JWT verification
    encryption_key: str = ""  # at-rest secret encryption; when empty, derived from jwt_secret (legacy)
    jwt_key_rotation_days: int = 90    # days before JWT key rotation
    log_format: str = "json"  # "text" | "json"
    log_level: str = "INFO"  # DEBUG | INFO | WARNING | ERROR
    https_only: bool = True

    cors_origins: str = ""  # comma-separated, defaults to app_url in non-debug
    rate_limit_per_minute: int = 60
    password_bcrypt_rounds: int = 12
    dashboard_enabled: bool = True
    # Deploy spends one real provider call before flipping an agent to active.
    # A model slower than this is treated as not ready rather than silently
    # deployed; a deploy that cannot be measured is not a deploy.
    deploy_probe_timeout_seconds: float = 25.0
    # Fleet verification probes N agents at once. 2 matches the deploy semaphore
    # so a fleet run cannot starve a manual deploy of provider capacity.
    fleet_verify_concurrency: int = 2
    # Commercial billing surface (Stripe). Fail-closed by default: internal build
    # ships without a wired subscription lifecycle, so router/dashboard routes
    # stay unmounted unless explicitly enabled.
    billing_enabled: bool = False  # env AIOS_BILLING_ENABLED
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_starter: str = ""
    stripe_price_pro: str = ""
    app_url: str = "http://localhost:8777"
    admin_master_key: str = ""  # set in production — used for fleet management auth
    evolution_webhook_secret: str = ""  # Evolution webhook HMAC secret
    voice_webhook_secret: str = ""  # Voice webhook HMAC secret
    usage_webhook_url: str = ""  # Metered billing webhook (voice_minutes, llm_tokens)
    usage_webhook_secret: str = ""  # HMAC secret for usage webhook
    slack_signing_secret: str = ""  # Slack signing secret for signature verification
    # SendGrid inbound parse is Ed25519/ECDSA over (timestamp + payload) and is
    # verified with the app's PUBLIC key — a shared secret cannot check it, so
    # there is no secret field for it and the endpoint refuses loudly.
    # Only Mailgun's scheme is checkable with a shared secret.
    mailgun_webhook_secret: str = ""  # Mailgun webhook secret
    # SES/SNS likewise signs with the platform's RSA key, not a shared secret.
    siem_webhook_url: str = ""  # SIEM webhook URL for audit log forwarding
    siem_webhook_secret: str = ""  # SIEM webhook HMAC secret
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    sentry_dsn: str = ""
    evolution_server_url: str = "http://evolution:8080"
    evolution_api_key: str = ""
    # Where Evolution POSTs inbound events. Default is the internal Docker network
    # address so signed payloads never cross the internet. Override when Evolution
    # runs on a different host.
    evolution_webhook_base: str = "http://app:8777/api/evolution/webhook"
    evolution_ip_allowlist: str = ""  # comma-separated IPs/CIDRs allowed to access Evolution API (e.g. "10.0.0.0/8,192.168.1.0/24")
    evolution_api_key_rotation_days: int = 30  # days before API key rotation recommended
    # Outbound bubble batching: texts to the same recipient inside the window
    # are joined with a blank line and sent as ONE WhatsApp message (one
    # per-message fee instead of N). Templates, interactive and media messages
    # never join a batch — they flush it and go alone, in order.
    whatsapp_batch_enabled: bool = True
    whatsapp_batch_window_sec: float = 2.0
    whatsapp_batch_max_messages: int = 5
    whatsapp_batch_max_chars: int = 3800  # merged cap, under Meta's 4096 limit
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    # Set to the public https origin (e.g. https://aios.example.com) to switch
    # Telegram from long-polling to webhooks. Empty keeps the poll loop, so
    # nothing changes until this is configured explicitly.
    public_base_url: str = ""
    # Shared secret Telegram echoes in X-Telegram-Bot-Api-Secret-Token. Without
    # it the webhook stays disabled (fail closed) and polling continues.
    telegram_webhook_secret: str = ""

    codex_model: str = "gpt-5.4"
    # Dev CLI subprocesses (claude/codex). Default off: explicit opt-in required.
    dev_subprocess_enabled: bool = False  # env AIOS_DEV_SUBPROCESS_ENABLED
    subagent_spawn_enabled: bool = True  # env AIOS_SUBAGENT_SPAWN_ENABLED (fail-closed when false)
    voice_provider: str = "selfhosted"  # "elevenlabs" | "vapi" | "retell" | "selfhosted"
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    vapi_api_key: str = ""
    vapi_assistant_id: str = ""
    vapi_phone_number_id: str = ""
    retell_api_key: str = ""
    retell_agent_id: str = ""
    # Deployed TTS is Kokoro (docker-compose service voice-tts-kokoro). The old
    # default pointed at "http://voice-tts:8000", a service that is not deployed
    # anywhere, so an unset VOICE_TTS_URL produced a connection error against a
    # host that could never exist.
    voice_tts_url: str = "http://voice-tts-kokoro:8880/v1"
    # Empty by default on purpose. No STT service runs unless the opt-in
    # `voice-stt` compose profile is started, so a non-empty default made
    # VoiceChannel.test() print "+ STT configurado" and /api/voice/providers
    # publish a URL that never resolves — every transcription then failed with a
    # DNS error. Empty takes the honest "sem stt_url nem openai key" path.
    voice_stt_url: str = ""
    voice_bridge_url: str = ""  # SIP dial bridge (Twilio/Asterisk gateway)
    voice_from_number: str = ""
    kokoro_url: str = "http://voice-tts-kokoro:8880"  # Kokoro-FastAPI TTS
    ollama_model: str = "qwen3:8b"
    voice_llm_model: str = "openai/gpt-4o-mini"  # voice agent LLM: openai/gpt-4o-mini | anthropic/claude-sonnet-4.5 | qwen/qwen-3-235b | ollama/qwen3:8b

    whatsapp_coexistence_enabled: bool = True  # Coexistence (App + Cloud mesmo número)
    whatsapp_embedded_signup_app_id: str = ""  # Meta App ID para Embedded Signup coexistence
    # Meta App credentials. app_secret is used only to compute appsecret_proof on
    # Graph API calls; it is not a tenant credential.
    whatsapp_app_id: str = ""
    whatsapp_app_secret: str = ""

    registration_enabled: bool = False  # fechar cadastros — home buttons desabilitados
    # Single-operator lockdown. Comma-separated emails allowed to authenticate
    # (password login, dashboard login, refresh, OAuth). Empty = open to any
    # registered user (legacy behavior); set AIOS_LOGIN_ALLOWLIST in production.
    # Env: AIOS_LOGIN_ALLOWLIST
    login_allowlist: str = ""
    # Guided agent-pack local install: extra absolute paths accepted as
    # target_root/records_dir. Empty = only canonical per-target roots and the
    # default records dir; operator must opt in explicitly to any extra root.
    # Env: AIOS_AGENT_PACK_ALLOWED_ROOTS (comma-separated absolute paths).
    agent_pack_allowed_roots: str = ""

    # ─── Internal mode (P1 pivot) ───
    # True = ferramenta interna de times de agentes: ignora quotas PLANS,
    # gates de CRM/billing e limites de instâncias. Tracking de uso continua.
    internal_mode: bool = False  # env AIOS_INTERNAL_MODE

    # ─── Calendar (P3) ───
    google_calendar_credentials: str = ""  # JSON service account inline ou path (env GOOGLE_CALENDAR_CREDENTIALS / AIOS_GOOGLE_CALENDAR_CREDENTIALS)
    google_calendar_id: str = "primary"  # calendarId (env GOOGLE_CALENDAR_ID)
    # ─── Cal.com self-hosted (sales scheduling) ───
    # API key from the self-hosted instance: Settings > Security (cal_ test /
    # cal_live_ prod). Empty = the cal_booking tool fails closed.
    calcom_api_url: str = "http://calcom-api:80"  # internal service name (env AIOS_CALCOM_API_URL)
    calcom_api_key: str = ""  # env AIOS_CALCOM_API_KEY
    calcom_api_version: str = "2024-08-13"  # env AIOS_CALCOM_API_VERSION (slots pin 2024-09-04)
    calcom_event_type_id: int = 0  # default event type for SDR bookings (env AIOS_CALCOM_EVENT_TYPE_ID)
    calcom_event_type: str = ""  # business execution adapter event type/slug (env AIOS_CALCOM_EVENT_TYPE)
    calcom_webhook_secret: str = ""  # inbound/webhook verification for calendar adapter (env AIOS_CALCOM_WEBHOOK_SECRET)
    calcom_timezone: str = "America/Sao_Paulo"  # env AIOS_CALCOM_TIMEZONE
    calendar_webhook_url: str = ""  # webhook Calendly/Zapier/n8n (env CALENDAR_WEBHOOK_URL / AIOS_CALENDAR_WEBHOOK_URL)

    # ─── Business execution adapters (fail-closed) ───
    # CSV or explicit per-adapter flags. Default deny: no adapter approved unless named.
    execution_approved_adapters: str = ""  # CSV: crm_internal,email_resend,... (env AIOS_EXECUTION_APPROVED_ADAPTERS)
    # When True, side-effect execution fails closed if durable idempotency store
    # is unavailable (no silent in-memory fallback). Safe default.
    # Set AIOS_BUSINESS_IDEMPOTENCY_REQUIRED=false for local dev/test convenience
    # only when you explicitly accept process-local, non-durable claims.
    business_idempotency_required: bool = True
    # Stale processing TTL for durable business idempotency claims. If a duplicate
    # claim finds a `processing` record older than this, execution fails closed with
    # explicit stale-processing error (no auto-retry, no double-exec). Ops/test can
    # inspect/reclaim via DBIdempotencyStore.reclaim_stale_processing().
    business_idempotency_processing_ttl_seconds: int = 300
    execution_adapter_crm_internal_approved: bool = False
    execution_adapter_whatsapp_evolution_approved: bool = False
    execution_adapter_email_resend_approved: bool = False
    execution_adapter_calendar_calcom_approved: bool = False
    execution_adapter_calendar_google_approved: bool = False
    execution_adapter_fulfillment_service_approved: bool = False
    execution_adapter_billing_stripe_approved: bool = False
    execution_adapter_accounting_erp_approved: bool = False
    execution_adapter_fiscal_provider_approved: bool = False
    execution_adapter_contract_esign_approved: bool = False
    execution_adapter_payroll_provider_approved: bool = False
    execution_adapter_tax_fiscal_approved: bool = False
    # Resend (email execution adapter)
    resend_api_key: str = ""  # env AIOS_RESEND_API_KEY
    resend_from_email: str = ""  # env AIOS_RESEND_FROM_EMAIL
    # Stripe billing/payments adapter stub (sandbox-only; never real calls)
    stripe_sandbox_mode: bool = False  # env AIOS_STRIPE_SANDBOX_MODE
    # Accounting/ERP adapter stub (sandbox-only; never real sync/money movement)
    accounting_erp_api_key: str = ""  # env AIOS_ACCOUNTING_ERP_API_KEY
    accounting_erp_base_url: str = ""  # env AIOS_ACCOUNTING_ERP_BASE_URL
    accounting_erp_sandbox_mode: bool = False  # env AIOS_ACCOUNTING_ERP_SANDBOX_MODE
    # Fiscal/NF-e/tax provider stub (sandbox-only; no real emission/tax calc)
    fiscal_provider_api_key: str = ""  # env AIOS_FISCAL_PROVIDER_API_KEY
    fiscal_provider_base_url: str = ""  # env AIOS_FISCAL_PROVIDER_BASE_URL
    fiscal_provider_sandbox_mode: bool = False  # env AIOS_FISCAL_PROVIDER_SANDBOX_MODE
    # Contract/e-sign adapter stub (sandbox-only; no real provider calls/legal logic)
    contract_esign_api_key: str = ""  # env AIOS_CONTRACT_ESIGN_API_KEY
    contract_esign_sandbox_mode: bool = False  # env AIOS_CONTRACT_ESIGN_SANDBOX_MODE
    # Payroll provider adapter stub (sandbox-only; no real provider calls/payroll calc)
    payroll_provider_api_key: str = ""  # env AIOS_PAYROLL_PROVIDER_API_KEY
    payroll_provider_sandbox_mode: bool = False  # env AIOS_PAYROLL_PROVIDER_SANDBOX_MODE
    # Tax/fiscal adapter stub (sandbox-only; no real provider calls/tax calc)
    tax_fiscal_api_key: str = ""  # env AIOS_TAX_FISCAL_API_KEY
    tax_fiscal_sandbox_mode: bool = False  # env AIOS_TAX_FISCAL_SANDBOX_MODE
    # AIOS ↔ ARVO integration (Fase 1A — feature-flag off por padrão)
    arvo_integration_enabled: bool = False
    arvo_base_url: str = ""
    arvo_service_key_id: str = ""
    arvo_service_key: str = ""
    # CSV de org ids ARVO permitidos no inbound (context/deals/events/SSO).
    # Env: AIOS_ARVO_ALLOWED_ORGS. Vazio = sem restrição (comportamento legado).
    arvo_allowed_orgs: str = ""
    # Rotação HMAC: CSV `kid:secret,kid2:secret2` aceito no inbound.
    # Env: AIOS_ARVO_SERVICE_KEYS. Vazio = só a chave primária (comportamento atual).
    # Assinatura outbound continua usando arvo_service_key_id/arvo_service_key.
    arvo_service_keys: str = ""


settings = Settings()

# Stripe price IDs mapped to plan names
STRIPE_PRICE_MAP: dict[str, str] = {}
if settings.stripe_price_starter:
    STRIPE_PRICE_MAP[settings.stripe_price_starter] = "starter"
if settings.stripe_price_pro:
    STRIPE_PRICE_MAP[settings.stripe_price_pro] = "pro"

# ─── Model registry ───
# Names and prices live here, not in the runtime that consumes them. The ladder
# is ordered cheapest -> most capable; escalation walks it upward and nothing is
# rerouted unless the model is on it.
# muse-ember-1.1:free sits above mini (not below 4o, where it would strand the
# prod Orchestrator with no repair rung): its configured failure escalates to
# gpt-4o, and a mini agent that also fails on muse walks mini->muse->4o, so a
# wrong guess about muse-vs-mini costs one free call, never a shipped failure.
MODEL_TIERS: tuple[str, ...] = (
    "openai/gpt-4.1-nano",
    "openai/gpt-4o-mini",
    "meta/muse-ember-1.1:free",
    "openai/gpt-4o",
)

MODEL_ROLE_MIN_TIER: dict[str, str | None] = {
    "orchestrator": "openai/gpt-4o",
    "manager": "openai/gpt-4o",
    "review": "openai/gpt-4o",
    "sdr": "openai/gpt-4o-mini",
    "support": "openai/gpt-4o-mini",
    "prospector": "openai/gpt-4o-mini",
    "closer": "openai/gpt-4o-mini",
    "data_scientist": "openai/gpt-4o",
    "data_analyst": "openai/gpt-4o-mini",
    "frontend": "openai/gpt-4o",
    "backend": "openai/gpt-4o",
    "auditor": "openai/gpt-4o",
    "watcher": "openai/gpt-4o-mini",
    "business": "openai/gpt-4o-mini",
    "orchestrator_business": "openai/gpt-4o",
    "manager_sales": "openai/gpt-4o",
    "manager_dev": "openai/gpt-4o",
    "manager_red": "openai/gpt-4o",
    "manager_blue": "openai/gpt-4o",
    "manager_data": "openai/gpt-4o",
    "media_manager": "openai/gpt-4o",
    "red": "openai/gpt-4o",
    "blue": "openai/gpt-4o",
    "lead_finder": "openai/gpt-4o-mini",
    "customer_success": "openai/gpt-4o-mini",
    "manager_marketing": "openai/gpt-4o-mini",
    "manager_cs": "openai/gpt-4o-mini",
    "manager_revops": "openai/gpt-4o-mini",
    "deal_auditor": "openai/gpt-4o-mini",
    "pricing_guardian": "openai/gpt-4o-mini",
    "human_auditor": "openai/gpt-4o-mini",
    "evidence_compiler": "openai/gpt-4o-mini",
    "performance_watcher": "openai/gpt-4o-mini",
    "market_intelligence": "openai/gpt-4o-mini",
    "content_strategist": "openai/gpt-4o-mini",
    "content_producer": "openai/gpt-4o-mini",
    "marketing": "openai/gpt-4o-mini",
    "revops": "openai/gpt-4o-mini",
    "custom": None,
}

# USD per 1M tokens (input, output). Pricing is data, so it can be corrected
# without touching the cost functions.
_data = json.loads((Path(__file__).parent / "data" / "model_prices.json").read_text())
MODEL_COST_IN_OUT: dict[str, tuple[float, float]] = {k: tuple(v) for k, v in _data.items()}

# Fallback for models the registry does not price yet. Deliberately the
# frontier rate: an unknown model must never look cheaper than it is.
MODEL_COST_UNKNOWN_PER_1K = 0.002

# ─── Plan limits (billing surface, internal builds do not expose it) ───
# max_cost_brl: teto estimado em BRL (USD×5.5) para guardrail — P0-15. Ilimitado = sem teto.
# sla_minutes: tempo máximo humano assumir sem estouro
PLANS: dict[str, dict[str, Any]] = {
    "free": {
        "name": "Gratuito",
        "max_agents": 2,
        "max_teams": 1,
        "max_messages_per_day": 100,
        "max_tokens_per_month": 500_000,
        "max_cost_brl": 10,
        "sla_minutes": 15,
        "channels": ["web"],
        "max_evolution_instances": 0,
    },
    "starter": {
        "name": "Starter",
        "max_agents": 10,
        "max_teams": 3,
        "max_messages_per_day": 500,
        "max_tokens_per_month": 5_000_000,
        "max_cost_brl": 100,
        "sla_minutes": 10,
        "channels": ["web", "evolution"],
        "max_evolution_instances": 1,
    },
    "pro": {
        "name": "Pro",
        "max_agents": 50,
        "max_teams": 10,
        "max_messages_per_day": 5000,
        "max_tokens_per_month": 50_000_000,
        "max_cost_brl": 800,
        "sla_minutes": 5,
        "channels": ["web", "evolution", "email", "slack", "telegram", "voice"],
        "max_evolution_instances": 3,
    },
    "enterprise": {
        "name": "Enterprise",
        "max_agents": 500,
        "max_teams": 100,
        "max_messages_per_day": 50000,
        "max_tokens_per_month": 500_000_000,
        "max_cost_brl": 8000,
        "sla_minutes": 2,
        "channels": "__all__",
        "max_evolution_instances": 10,
    },
    "unlimited": {
        "name": "Ilimitado",
        "max_agents": 999999,
        "max_teams": 999999,
        "max_messages_per_day": 999999,
        "max_tokens_per_month": 999999999,
        "max_cost_brl": 999999,
        "sla_minutes": 1,
        "channels": "__all__",
        "max_evolution_instances": 999999,
    },
}

DEFAULT_PLAN = "free"

RUNTIME_ROLES = ("all", "api", "worker", "gateway")


def runtime_role() -> str:
    return (settings.runtime_role or "all").strip().lower()


def runs_channels() -> bool:
    """Only the gateway and the single-process role own channel pollers."""
    return runtime_role() in ("all", "gateway")


def runs_cron() -> bool:
    return runtime_role() in ("all", "gateway")


def runs_telemetry_flush() -> bool:
    return runtime_role() in ("all", "api")


def channels_are_remote() -> bool:
    """API replicas must ask the gateway to start/stop adapters."""
    return runtime_role() == "api"
