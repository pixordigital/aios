import logging

logger = logging.getLogger(__name__)


async def check_autoscale(org_id: str) -> dict:
    try:
        from sqlalchemy import select

        from aios.db.engine import async_session
        from aios.db.models import AgentMetric

        async with async_session() as sess:
            rows = (
                await sess.execute(select(AgentMetric).where(AgentMetric.org_id == org_id).order_by(AgentMetric.hour.desc()).limit(20))
            ).scalars().all()
            if not rows:
                return {"scale": "none", "reason": "no metrics"}
            avg_lat = sum(r.avg_response_ms for r in rows) / len(rows)
            total_err = sum(r.errors for r in rows)
            total_msg = sum(r.messages for r in rows) or 1
            err_rate = total_err / total_msg
            if avg_lat > 3000 or err_rate > 0.05:
                logger.warning("Autoscale UP org %s lat=%.0f err=%.1f%%", org_id, avg_lat, err_rate * 100)
                return {"scale": "up", "avg_latency": avg_lat, "error_rate": err_rate}
            if avg_lat < 800 and err_rate < 0.01:
                return {"scale": "down", "avg_latency": avg_lat, "error_rate": err_rate}
            return {"scale": "stable", "avg_latency": avg_lat, "error_rate": err_rate}
    except Exception as e:
        logger.debug("autoscale check failed: %s", e)
        return {"scale": "unknown", "error": str(e)}


def decide_team_scale(overload: bool, counter: int, current: int, max_count: int | None) -> tuple[str, int]:
    """Pure hysteresis: propose only after 3 consecutive overloaded hourly
    checks and below the preset role max. Returns (action, new_counter)."""
    if not overload:
        return "none", 0
    counter = int(counter or 0) + 1
    if max_count is not None and current >= int(max_count):
        return "at_max", counter
    if counter >= 3:
        return "propose", 0
    return "sustain", counter


async def evaluate_team_hire(org_id: str, team) -> dict:
    """Per-team hourly check: sustained overload -> manager hire proposal
    (PendingAction). Fail-closed: any error logs and proposes nothing."""
    try:
        from datetime import datetime, timedelta, timezone

        from sqlalchemy import select

        from aios.core.org_settings import resolve_locale
        from aios.core.team_presets import create_hire_proposal, get_preset
        from aios.db.backend import db_session
        from aios.db.models import AgentMetric, Team

        preset = get_preset((team.extra_data or {}).get("preset") or "")
        if preset is None:
            return {"action": "skip", "reason": "no preset"}
        role_template = preset.get("orchestrator_role") or ""
        role = next((r for r in preset["roles"] if r["template"] == role_template), None)
        if role is None:
            return {"action": "skip", "reason": "no orchestrator role"}
        members = list(team.agents or [])
        role_agents = [
            a for a in members
            if ((getattr(a, "extra_data", None) or {}).get("role") == role_template)
        ] or members
        if not role_agents:
            return {"action": "skip", "reason": "no role agents"}
        since_2h = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%d-%H")
        async with db_session() as db:
            rows = (await db.execute(
                select(AgentMetric).where(
                    AgentMetric.org_id == org_id,
                    AgentMetric.agent_id.in_([str(a.id) for a in role_agents]),
                    AgentMetric.hour >= since_2h,
                )
            )).scalars().all()
        if not rows:
            return {"action": "skip", "reason": "no metrics"}
        msgs = sum(int(r.messages or 0) for r in rows)
        errors = sum(int(r.errors or 0) for r in rows)
        samples = sum(int(getattr(r, "samples", 0) or 0) for r in rows)
        if samples:
            avg_lat = sum(int(r.avg_response_ms or 0) * int(getattr(r, "samples", 0) or 0) for r in rows) / samples
        else:
            avg_lat = sum(int(r.avg_response_ms or 0) for r in rows) / len(rows)
        err_rate = errors / msgs if msgs else 0.0
        overload = avg_lat > 3000 or err_rate > 0.05
        counter = int((team.extra_data or {}).get("_overload_checks", 0) or 0)
        action, new_counter = decide_team_scale(
            overload, counter, len(role_agents), int(role["max"]),
        )
        async with db_session() as db:
            fresh = await db.get(Team, team.id)
            if fresh is not None:
                data = dict(fresh.extra_data or {})
                data["_overload_checks"] = new_counter
                fresh.extra_data = data
                await db.commit()
        if action != "propose":
            return {"action": action, "counter": new_counter, "avg_latency": avg_lat, "error_rate": err_rate}
        locale = await resolve_locale(org_id)
        justification = (
            f"Carga sustentada do papel {role_template} em {team.name}: "
            f"latência média {avg_lat:.0f}ms, erros {err_rate:.1%}, "
            f"{msgs} msgs/2h em {len(role_agents)} agente(s). "
            "Rebalanceamento least-loaded já atua; capacidade insuficiente."
        )
        proposal = await create_hire_proposal(
            org_id, str(team.id), role_template,
            justification=justification,
            requested_by_agent_id=str(team.manager_agent_id or ""),
            locale=locale,
        )
        logger.info("hire proposal org=%s team=%s role=%s proposal=%s deduped=%s",
                    org_id, team.name, role_template, proposal["id"], proposal.get("deduped"))
        return {"action": "propose", "counter": new_counter, "proposal_id": proposal["id"]}
    except Exception:
        logger.exception("evaluate_team_hire failed team=%s", getattr(team, "id", "?"))
        return {"action": "error"}
