from typing import Any
import base64
import hashlib
import logging

logger = logging.getLogger(__name__)

from aios.config import settings


def _db_password() -> str:
    from urllib.parse import urlparse

    return urlparse(settings.database_url or "").password or ""


def _candidate_raws() -> list[str]:
    """Derivation secrets in priority order (new encryptions use [0]).

    Primary: dedicated encryption_key — unless it merely copies the JWT
    secret (the 2026-12-10 pin), in which case the DB password wins: it is
    stable across JWT rotations and Coolify env edits, which repeatedly
    orphaned every stored credential (2026-12-10). Decrypt tries every
    candidate, so ciphertexts minted under any past derivation (JWT-only,
    encryption-key, DB password) keep working through rotations.
    """
    enc = getattr(settings, "encryption_key", "") or ""
    jwt = settings.jwt_secret or ""
    dbpass = _db_password()
    primary = enc if (enc and enc != jwt) else (dbpass or enc or jwt)
    out: list[str] = []
    for raw in (primary, jwt, dbpass, enc):
        if raw and raw not in out:
            out.append(raw)
    return out or [jwt]


def _key() -> bytes:
    digest = hashlib.sha256(_candidate_raws()[0].encode()).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plain: str) -> str:
    from cryptography.fernet import Fernet
    return Fernet(_key()).encrypt(plain.encode()).decode()


def _legacy_key() -> bytes:
    digest = hashlib.sha256(settings.jwt_secret.encode()).digest()
    return base64.urlsafe_b64encode(digest)


def decrypt_secret(token: str) -> str:
    from cryptography import fernet as _fernet_mod
    from cryptography.fernet import Fernet

    last_exc = None
    for raw in _candidate_raws():
        key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest())
        try:
            return Fernet(key).decrypt(token.encode()).decode()
        except _fernet_mod.InvalidToken as e:
            last_exc = e
    # Nothing matched: raise rather than return wrong secrets silently.
    raise last_exc

def get_org_secrets(org_extra: dict) -> dict:
    enc = (org_extra or {}).get("_secrets_enc", {})
    out = {}
    for k, v in enc.items():
        try:
            out[k] = decrypt_secret(v)
        except Exception:
            out[k] = ""
    return out

def set_org_secret(org, key: str, value: str):
    data = dict(org.extra_data or {})
    enc = dict(data.get("_secrets_enc") or {})
    enc[key] = encrypt_secret(value)
    data["_secrets_enc"] = enc
    org.extra_data = data

_SENSITIVE_KEYS = {"access_token","api_key","bot_token","password","secret","signing_secret","token","apikey","apiKey"}

def _unwrap_encrypted(v: str) -> str:
    # The dashboard edit form echoed the stored `enc:` ciphertext back, and
    # saving it encrypted that string again. Unwrap every layer so a
    # double-encrypted row (and an encrypt of an already-encrypted value)
    # still resolves to the plaintext instead of a credential nobody can use.
    out = v
    while out.startswith("enc:"):
        try:
            nxt = decrypt_secret(out[4:])
        except Exception:
            break
        if nxt == out:
            break
        out = nxt
    return out


def encrypt_channel_config(config: dict) -> dict:
    out = {}
    for k,v in (config or {}).items():
        if k in _SENSITIVE_KEYS or any(s in k.lower() for s in ["token","key","secret","password"]):
            if not v:
                out[k] = v
                continue
            plain = _unwrap_encrypted(str(v))
            if plain.startswith("enc:"):
                # Undecryptable ciphertext: keep it as-is rather than
                # burying it under another layer.
                out[k] = plain
                continue
            try:
                out[k] = "enc:" + encrypt_secret(plain)
            except Exception:
                # Fail CLOSED. Storing the plaintext on error meant a misconfigured
                # or missing encryption key silently persisted API tokens and SMTP
                # passwords in cleartext -- a key problem would look like success.
                # Losing a channel credential is recoverable; leaking it is not.
                logger.error(
                    "channel secret %r failed to encrypt -- refusing to store in "
                    "plaintext; set AIOS_ENCRYPTION_KEY", k,
                )
                raise
        elif isinstance(v, dict):
            out[k] = encrypt_channel_config(v)
        else:
            out[k] = v
    return out

def decrypt_channel_config(config: dict) -> dict:
    # values can be str or a nested dict (this recurses), so not dict[str, str]
    out: dict[str, Any] = {}
    for k,v in (config or {}).items():
        if isinstance(v, str) and v.startswith("enc:"):
            out[k] = _unwrap_encrypted(v)
        elif isinstance(v, dict):
            out[k] = decrypt_channel_config(v)
        else:
            out[k] = v
    return out
