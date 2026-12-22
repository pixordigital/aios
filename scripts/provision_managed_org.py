#!/usr/bin/env python3
"""Provisiona (ou atualiza) a org de um cliente GERENCIADO (managed service).

Idempotente. SEM --apply = dry-run (não toca no DB, não imprime valores de chave).
Com --apply: cria/atualiza Organization(slug) com extra_data['plan'] do tier, grava a
chave BYOK (lida da variável de ambiente --byok-env, nunca de argumento) nos segredos
criptografados da org via set_org_secret, e opcionalmente liga --owner-email como
membership owner (só se o usuário já existir; nunca cria usuários).

Exemplos:
  python scripts/provision_managed_org.py --slug essanto --name ESSANTO --plan starter
  BYOK_KEY=... python scripts/provision_managed_org.py --slug essanto --name ESSANTO \
      --plan starter --byok-env BYOK_KEY --owner-email dono@cliente.com --apply

Run inside app container / deployment environment.
"""
import argparse
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")


def _invalid_plan(plan: str) -> bool:
    from aios.config import PLANS

    # 'unlimited' é interno (org pixor via before_flush); cliente gerenciado nunca o recebe.
    return plan not in PLANS or plan == "unlimited"


async def _main(args) -> int:
    if not SLUG_RE.match(args.slug):
        print(f"ERROR:invalid_slug slug={args.slug}")
        return 2
    if _invalid_plan(args.plan):
        print(f"ERROR:invalid_plan plan={args.plan} (use um plano de PLANS exceto unlimited)")
        return 2
    if args.slug == "pixor":
        print("ERROR:slug_reserved slug=pixor")
        return 2

    byok_present = bool(args.byok_env and os.environ.get(args.byok_env))
    if args.byok_env and not byok_present:
        print(f"ERROR:byok_env_vazia env={args.byok_env}")
        return 2

    if not args.apply:
        print(
            "DRY_RUN "
            f"slug={args.slug} name={args.name!r} plan={args.plan} "
            f"byok={'set:' + args.byok_env if byok_present else 'none'} "
            f"owner_email={args.owner_email or '-'} "
            "acao=criar_ou_atualizar_org"
        )
        return 0

    from sqlalchemy import select

    from aios.core.secrets import set_org_secret
    from aios.db.backend import db_session
    from aios.db.models import Organization, OrganizationMembership, User

    async with db_session() as db:
        org = (
            await db.execute(select(Organization).where(Organization.slug == args.slug))
        ).scalars().first()
        created = False
        if not org:
            org = Organization(name=args.name, slug=args.slug, is_active=True, extra_data={})
            db.add(org)
            await db.flush()
            created = True

        extra = dict(org.extra_data or {})
        extra["plan"] = args.plan
        extra["managed_service"] = True
        org.extra_data = extra
        org.is_active = True

        if byok_present:
            set_org_secret(org, "openrouter_api_key", os.environ[args.byok_env])

        owner_id = ""
        if args.owner_email:
            user = (
                await db.execute(select(User).where(User.email == args.owner_email))
            ).scalars().first()
            if not user:
                await db.rollback()
                print(f"ERROR:user_not_found email={args.owner_email} (crie o usuário antes)")
                return 2
            owner_id = user.id
            mem = (
                await db.execute(
                    select(OrganizationMembership).where(
                        OrganizationMembership.user_id == user.id,
                        OrganizationMembership.org_id == org.id,
                    )
                )
            ).scalars().first()
            if not mem:
                db.add(OrganizationMembership(user_id=user.id, org_id=org.id, role="owner"))
            elif mem.role != "owner":
                mem.role = "owner"

        await db.commit()
        print(
            "OK "
            f"org_id={org.id} org_slug={org.slug} created_org={created} "
            f"plan={args.plan} byok={'set' if byok_present else 'unchanged'} "
            f"owner_user_id={owner_id or '-'}"
        )
        return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--slug", required=True, help="slug da org (ex.: essanto)")
    p.add_argument("--name", required=True, help="nome exibido da org")
    p.add_argument("--plan", default="starter", help="plano de PLANS (nunca unlimited)")
    p.add_argument("--owner-email", default="", help="usuário existente a ligar como owner")
    p.add_argument("--byok-env", default="", help="nome da env var com a chave OpenRouter do cliente")
    p.add_argument("--apply", action="store_true", help="aplica (default: dry-run)")
    return asyncio.run(_main(p.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
