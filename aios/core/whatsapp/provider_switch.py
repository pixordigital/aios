"""Automatic Evolution provider switching (Baileys <-> Meta Cloud API).

The channel form already lets a human flip the provider selector; the gap is
the automatic half: when a Baileys instance's ban risk rises, the channel
should flip to provider="meta" (official API) and keep sending through it,
and when the risk drops back below the threshold it should flip back to
"baileys". Flipping goes through EvolutionChannel.reconcile_provider(), so
the Evolution side always matches the config (each provider gets its own
instance: `<base>` for Baileys, `<base>-meta` for Meta), and the Baileys
pairing is never destroyed.

Threshold: SWITCH_ON_SCORE — a Baileys instance whose risk score reaches
it (yellow level and up) is moved to Meta. Moving back requires the score
to fall below it again; only then is the channel returned to "baileys".
Manual override: POST /channels/{cid}/provider-toggle flips the same way
without waiting for the risk to cross.
"""

import logging

from sqlalchemy import select

# A Baileys instance with score >= this is moved to the Meta provider.
SWITCH_ON_SCORE = 40

logger = logging.getLogger(__name__)

_META_CREDS = (
    ("meta_token", "Meta access token"),
    ("meta_phone_id", "Phone number ID"),
    ("meta_waba_id", "WABA ID"),
)


def target_provider(current: str, score: int, has_baileys_instance: bool) -> str:
    """Target provider for a channel given the Baileys instance's risk.

    - baileys + score >= SWITCH_ON_SCORE -> meta
    - meta + score < SWITCH_ON_SCORE (and we know the baileys instance) -> baileys
    - otherwise unchanged
    """
    if current == "baileys":
        return "meta" if score >= SWITCH_ON_SCORE else "baileys"
    if has_baileys_instance and score < SWITCH_ON_SCORE:
        return "baileys"
    return "meta"


async def _instance_connected(org_id: str, instance: str) -> bool:
    """True when the Evolution instance reports open, like _risk_card does."""
    try:
        from aios.core.evolution_api import evo_fetch_instances

        for inst in await evo_fetch_instances():
            name = inst.get("name") or inst.get("instanceName")
            if name == instance:
                return inst.get("connectionStatus") == "open"
    except Exception:
        pass
    return True


async def _risk_score(org_id: str, instance: str) -> int:
    """Risk score of one instance (0 on any lookup failure)."""
    from aios.core.whatsapp.anti_ban.dashboard_data import instance_report

    try:
        report = await instance_report(
            org_id, instance, connected=await _instance_connected(org_id, instance)
        )
        return int(report.get("score") or 0)
    except Exception:
        return 0


async def switch_channel_provider(channel_row, new_provider: str) -> dict:
    """Flip a channel's Evolution provider to new_provider.

    Mutates channel_row.config (encrypted, same as channel_save) so the
    session the caller opened commits the change.

    Returns {"ok", "action", "instance", "message"} mirroring
    reconcile_provider's contract; ok=False means the switch did not happen
    (missing Meta credentials, unknown provider, or no Baileys instance to
    return to).
    """
    from types import SimpleNamespace

    from aios.channels.evolution import EvolutionChannel
    from aios.core.secrets import decrypt_channel_config, encrypt_channel_config

    if new_provider not in ("baileys", "meta"):
        return {"ok": False, "action": "error", "message": f"provedor desconhecido: {new_provider!r}"}

    cfg = decrypt_channel_config(channel_row.config or {}) if channel_row.config else {}
    current = cfg.get("provider") or "baileys"
    if current == new_provider:
        return {"ok": True, "action": "ready", "instance": cfg.get("instance", ""),
                "message": f"Provedor já é {current}"}

    if new_provider == "meta":
        missing = [k for k, _ in _META_CREDS if not cfg.get(k)]
        if missing:
            return {
                "ok": False,
                "action": "add_credentials",
                "message": "Meta Cloud API precisa de: " + ", ".join(n for k, n in _META_CREDS if k in missing),
            }
    else:
        # Volta ao baileys: precisa do nome da instância baileys original.
        if not (cfg.get("baileys_instance") or ""):
            return {
                "ok": False,
                "action": "error",
                "message": "Sem instância Baileys registrada — não há pareamento para voltar.",
            }

    # base = instância original; para meta o nome base fica em baileys_instance.
    base = cfg.get("baileys_instance") or cfg.get("instance") or ""
    if new_provider == "baileys":
        cfg["instance"] = base
    cfg["provider"] = new_provider

    stub = SimpleNamespace(config=cfg, channel_type="evolution")
    res = await EvolutionChannel(connection=stub).reconcile_provider()
    if not res.get("ok"):
        return res
    cfg["instance"] = res["instance"]
    if new_provider == "meta" and base:
        # Guarda o nome da instância baileys para poder voltar depois.
        cfg["baileys_instance"] = base
    if channel_row is not None:
        channel_row.config = encrypt_channel_config(cfg)
    return {"ok": True, "action": res.get("action"), "instance": res["instance"],
            "message": res.get("message") or ""}


async def evaluate_provider_switches(org_id: str) -> list[dict]:
    """Evaluate every Evolution channel and flip provider on risk crossing.

    A channel whose Baileys instance score reaches SWITCH_ON_SCORE is moved
    to "meta"; a "meta" channel whose Baileys instance score falls below
    SWITCH_ON_SCORE is moved back to "baileys". Returns the list of actions
    taken (each: channel, from, to, ok, action, message).
    """
    from aios.core.secrets import decrypt_channel_config
    from aios.db.backend import db_session
    from aios.db.models import ChannelConnection

    actions: list[dict] = []
    async with db_session() as db:
        rows = (await db.execute(
            select(ChannelConnection).where(
                ChannelConnection.org_id == org_id,
                ChannelConnection.channel_type == "evolution",
                ChannelConnection.is_active == True,
            )
        )).scalars().all()
        for ch in rows:
            try:
                cfg = decrypt_channel_config(ch.config or {}) if ch.config else {}
            except Exception:
                continue
            current = cfg.get("provider") or "baileys"
            instance = cfg.get("baileys_instance") or cfg.get("instance") or ""
            if not instance:
                continue
            score = await _risk_score(org_id, instance)
            target = target_provider(current, score, has_baileys_instance=bool(cfg.get("baileys_instance")))
            if target == current:
                continue
            res = await switch_channel_provider(ch, target)
            if res.get("ok"):
                logger.info(
                    "provider switch channel=%s: %s -> %s (%s)",
                    getattr(ch, "id", ""), current, target, res.get("message") or "",
                )
            actions.append({
                "channel": getattr(ch, "id", ""),
                "from": current,
                "to": target,
                "ok": bool(res.get("ok")),
                "action": res.get("action"),
                "message": res.get("message") or "",
            })
        # channel configs were mutated in place; persist them
        await db.commit()
    return actions
