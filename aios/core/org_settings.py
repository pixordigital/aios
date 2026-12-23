import logging

logger = logging.getLogger(__name__)

SECRETS_KEY = "secrets"
ALLOWED_KEYS = {
    "openrouter_api_key",
    "openai_api_key",
    "anthropic_api_key",
    "s3_bucket",
    "s3_region",
    "s3_access_key",
    "s3_secret_key",
    "s3_endpoint",
    "storage_backend",
    "smtp_host",
    "smtp_port",
    "smtp_user",
    "smtp_password",
    "smtp_from_email",
    "google_client_id",
    "google_client_secret",
    "github_client_id",
    "github_client_secret",
    "stripe_secret_key",
    "stripe_webhook_secret",
    "whatsapp_app_secret",
    "calendar_webhook_url",
    "meeting_provider",
    "meet_default_link_visibility",
    "google_meet_access_token",
    "google_meet_refresh_token",
    "google_meet_token_expiry",
    "google_meet_email",
    "google_gmail_access_token",
    "google_gmail_refresh_token",
    "google_gmail_token_expiry",
    "google_gmail_email",
    "sales_coach_enabled",
    "meet_bg_type",
    "meet_bg_blur",
    "meet_bg_color",
    "meet_bg_image",
    "meet_bg_stock",
    "meet_fx_touchup",
    "meet_fx_light",
    "meet_fx_preset",
}

PROVIDER_KEY_MAP = {
    "openrouter": "openrouter_api_key",
    "openai": "openai_api_key",
    "anthropic": "anthropic_api_key",
}

MODEL_PREFIX_MAP = {
    "openai/": "openrouter_api_key",
    "opencode/": "openrouter_api_key",
    "openai-direct/": "openai_api_key",
    "anthropic-direct/": "anthropic_api_key",
    "anthropic/": "anthropic_api_key",
    "ollama/": None,
}


def model_to_secret_key(model: str) -> str | None:
    for prefix, key in MODEL_PREFIX_MAP.items():
        if model.startswith(prefix):
            return key
    return "openrouter_api_key"


def all_org_secrets(org_extra: dict | None) -> dict[str, str]:
    """Every stored org secret, decrypted.

    Encrypted `_secrets_enc` wins over the legacy cleartext `secrets` dict, so
    rows written before encryption was enforced keep working while any key that
    has since been rewritten comes from the ciphertext store. A single DB dump
    of a new org yields no credentials in the clear.
    """
    if not org_extra or not isinstance(org_extra, dict):
        return {}
    out: dict[str, str] = {}
    plain = org_extra.get(SECRETS_KEY)
    if isinstance(plain, dict):
        out.update({k: v for k, v in plain.items() if isinstance(v, str)})
    enc = org_extra.get("_secrets_enc")
    if isinstance(enc, dict):
        from aios.core.secrets import decrypt_secret

        for k, v in enc.items():
            try:
                out[k] = decrypt_secret(v)
            except Exception:
                # Fail closed on one bad key rather than dropping the whole map.
                out[k] = ""
    return out


def get_org_secret(org_extra: dict | None, key: str) -> str | None:
    # This used to check the cleartext dict FIRST, so a legacy cleartext value
    # shadowed the encrypted one and the encryption was decorative. Read order
    # now lives in all_org_secrets: ciphertext first, cleartext as fallback.
    return all_org_secrets(org_extra).get(key) or None


SUPPORTED_LOCALES = ("pt", "en", "es")
DEFAULT_LOCALE = "pt"


def normalize_locale(value: str | None) -> str:
    v = (value or "").strip().lower().replace("_", "-")
    if v.startswith("pt"):
        return "pt"
    if v in SUPPORTED_LOCALES:
        return v
    return DEFAULT_LOCALE


def get_org_locale(org_extra: dict | None) -> str:
    if isinstance(org_extra, dict):
        raw = org_extra.get("default_locale")
        if raw and str(raw).strip().lower().replace("_", "-") in SUPPORTED_LOCALES:
            return normalize_locale(str(raw))
        if raw and str(raw).strip().lower().startswith("pt"):
            return "pt"
    return DEFAULT_LOCALE


async def get_org_locale_async(org_id: str) -> str:
    try:
        from aios.db.backend import db_session
        from aios.db.models import Organization

        async with db_session() as db:
            org = await db.get(Organization, org_id)
            return get_org_locale(org.extra_data if org else None)
    except Exception:
        return DEFAULT_LOCALE


async def resolve_locale(
    org_id: str,
    user_id: str | None = None,
    db=None,
) -> str:
    """Server locale chain: membership (per-user) -> org default -> pt.

    Caller-passed db is used read-only when given; otherwise a short-lived
    session (same pattern as get_org_secret_async)."""
    if user_id:
        try:
            from sqlalchemy import select

            from aios.db.models import OrganizationMembership

            if db is not None:
                row = (await db.execute(
                    select(OrganizationMembership.locale).where(
                        OrganizationMembership.user_id == user_id,
                        OrganizationMembership.org_id == org_id,
                    )
                )).scalar_one_or_none()
                if row:
                    return normalize_locale(row)
            else:
                from aios.db.backend import db_session

                async with db_session() as own:
                    row = (await own.execute(
                        select(OrganizationMembership.locale).where(
                            OrganizationMembership.user_id == user_id,
                            OrganizationMembership.org_id == org_id,
                        )
                    )).scalar_one_or_none()
                    if row:
                        return normalize_locale(row)
        except Exception:
            pass
    if db is not None:
        try:
            from aios.db.models import Organization

            org = await db.get(Organization, org_id)
            return get_org_locale(org.extra_data if org else None)
        except Exception:
            return DEFAULT_LOCALE
    return await get_org_locale_async(org_id)


async def get_org_secret_async(org_id: str, key: str) -> str | None:
    try:
        from aios.db.backend import db_session
        from aios.db.models import Organization
        async with db_session() as db:
            org = await db.get(Organization, org_id)
            if not org:
                return None
            return get_org_secret(org.extra_data, key)
    except Exception:
        return None


def mask_key(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "••••••••"
    return "••••••••" + value[-4:]


def resolve_api_key(model: str, org_extra: dict | None = None, explicit: str | None = None) -> str | None:
    if explicit:
        return explicit
    if org_extra:
        skey = model_to_secret_key(model)
        if skey:
            v = get_org_secret(org_extra, skey)
            if v:
                return v
    return None
