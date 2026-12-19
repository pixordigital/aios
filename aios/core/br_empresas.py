"""Brazilian companies (Receita CNPJ) — global prospecting base, no org scope.

Identity data comes from the Receita CNPJ public dump; website crawl adds
contatos. All datetimes naive UTC, plain JSON (SQLite parity with PG).
"""

import hashlib
import re
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
    select,
    text,
    update,
)
from sqlalchemy.orm import Mapped, mapped_column

from aios.db.engine import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- Models -------------------------------------------------------------------

class BrEmpresa(Base):
    __tablename__ = "br_empresas"
    __table_args__ = (
        Index("ix_br_empresas_uf_municipio", "uf", "municipio"),
        Index(
            "ix_br_empresas_next_refresh",
            "next_refresh_at",
            postgresql_where=text("next_refresh_at IS NOT NULL"),
        ),
    )

    cnpj_raiz: Mapped[str] = mapped_column(String(8), primary_key=True)
    razao_social: Mapped[str] = mapped_column(String(255), default="")
    nome_fantasia: Mapped[str] = mapped_column(String(255), default="")
    natureza_juridica: Mapped[str | None] = mapped_column(String(10), nullable=True)
    porte: Mapped[str] = mapped_column(String(30), default="")
    capital_social_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    cnae_principal: Mapped[str] = mapped_column(String(9), default="", index=True)
    cnaes_secundarios: Mapped[list] = mapped_column(JSON, default=list)
    situacao_codigo: Mapped[str] = mapped_column(String(2), default="")
    situacao: Mapped[str] = mapped_column(String(60), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    uf: Mapped[str] = mapped_column(String(2), default="")
    municipio: Mapped[str] = mapped_column(String(120), default="")
    email_receita: Mapped[str | None] = mapped_column(String(255), nullable=True)
    telefone_receita: Mapped[str | None] = mapped_column(String(40), nullable=True)
    website: Mapped[str] = mapped_column(String(500), default="")
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_refresh_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    claimed_by: Mapped[str] = mapped_column(String(64), default="")
    crawl_attempts: Mapped[int] = mapped_column(Integer, default=0)
    demand_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class BrEmpresaPessoa(Base):
    __tablename__ = "br_empresa_pessoas"
    __table_args__ = (
        UniqueConstraint("cnpj_raiz", "nome_norm", "qualificacao", name="uq_br_empresa_pessoa"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    cnpj_raiz: Mapped[str] = mapped_column(
        ForeignKey("br_empresas.cnpj_raiz", ondelete="CASCADE"), index=True
    )
    nome: Mapped[str] = mapped_column(String(255), default="")
    nome_norm: Mapped[str] = mapped_column(String(255), default="", index=True)
    qualificacao: Mapped[str] = mapped_column(String(120), default="")
    qualificacao_codigo: Mapped[str] = mapped_column(String(10), default="")
    tipo_pessoa: Mapped[str] = mapped_column(String(20), default="")
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    data_entrada: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class BrContato(Base):
    __tablename__ = "br_contatos"
    __table_args__ = (
        UniqueConstraint("cnpj_raiz", "tipo", "valor", name="uq_br_contato"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    cnpj_raiz: Mapped[str] = mapped_column(
        ForeignKey("br_empresas.cnpj_raiz", ondelete="CASCADE"), index=True
    )
    pessoa_id: Mapped[str | None] = mapped_column(
        ForeignKey("br_empresa_pessoas.id", ondelete="SET NULL"), nullable=True
    )
    tipo: Mapped[str] = mapped_column(String(20), default="", index=True)
    valor: Mapped[str] = mapped_column(String(255), default="")
    person_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    person_role: Mapped[str | None] = mapped_column(String(255), nullable=True)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(30), default="")
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    confidence: Mapped[str] = mapped_column(String(30), default="")
    pattern: Mapped[str | None] = mapped_column(String(60), nullable=True)
    whatsapp: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    whatsapp_business: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    validated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class BrSuppression(Base):
    """Global append-only suppression list. valor_hash = sha256(canonical)."""

    __tablename__ = "br_suppression"
    tipo: Mapped[str] = mapped_column(String(20), primary_key=True)
    valor_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    motivo: Mapped[str] = mapped_column(String(60), default="opt_out")
    source: Mapped[str] = mapped_column(String(30), default="")
    created_at: Mapped[datetime] = mapped_column(default=_now)


class BrImportRun(Base):
    __tablename__ = "br_import_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)
    fonte: Mapped[str] = mapped_column(String(40), default="receita_cnpj")
    referencia: Mapped[str] = mapped_column(String(10), default="")
    counters: Mapped[dict] = mapped_column(JSON, default=dict)
    erro: Mapped[str | None] = mapped_column(Text, nullable=True)


# --- Constants / canonicalization ---------------------------------------------

CNAE_PRESETS: dict[str, tuple[str, ...]] = {
    "construtoras": ("4120-4/00",),
    "incorporadoras": ("4110-7/00",),
    "hospitais": ("8610-1/01", "8610-1/02"),
    "clinicas_medicas": ("8630-5/01", "8630-5/99"),
    "odontologicas": ("8630-5/04",),
    "laboratorios": ("8640-2/",),
    "advocacia": ("6911-7/01",),
    "contabilidade": ("6920-6/01", "6920-6/02"),
    "arquitetura": ("7111-1/00",),
    "engenharia": ("7112-0/00",),
}

# Empresário Individual / MEI: pessoa física — razao is a person name, not a
# prospectable company. Excluded from search/seed candidate pools.
EI_NATUREZA_CODES = ("2135", "2143")
_EI_RAZAO_RE = re.compile(r"^\d{2}\.\d{3}\.\d{3}")


def is_spe_shell(razao: str) -> bool:
    """SPE = single-project vehicle in the razao (e.g. "SETAI L SPE LTDA").
    Kept as a prospecting target, but deprioritized behind operating
    companies when names are similar (owner interest, 2026-12-19)."""
    toks = [t for t in re.split(r"[^A-Z0-9]+", (razao or "").upper()) if t]
    return "SPE" in toks


def is_ei_empresa(r) -> bool:
    return ((getattr(r, "natureza_juridica", "") or "") in EI_NATUREZA_CODES
            or bool(_EI_RAZAO_RE.match(getattr(r, "razao_social", "") or "")))


ATIVA_SITUACOES = {"02"}

SITUACAO_DESCRICOES = {
    "01": "NULA",
    "02": "ATIVA",
    "03": "SUSPENSA",
    "04": "INAPTA",
    "08": "BAIXADA",
    "09": "INEXISTENTE",
}

CONFIDENCE_RANK = {"catchall": 1, "inferred_verified": 2, "public_found": 3}
_PHONE_TIPOS = ("phone", "whatsapp")
_DIGITS = re.compile(r"\D")


def canonical_contact(tipo: str, valor: str) -> str:
    t = (tipo or "").strip().lower()
    v = valor or ""
    if t == "email":
        return v.strip().lower()
    if t in _PHONE_TIPOS:
        digits = _DIGITS.sub("", v)
        if len(digits) in (10, 11):
            return "55" + digits
        return digits
    return v.strip()


def suppression_hash(tipo: str, valor: str) -> str:
    return hashlib.sha256(canonical_contact(tipo, valor).encode("utf-8")).hexdigest()


def _raiz(v) -> str:
    digits = _DIGITS.sub("", str(v or ""))
    if not digits:
        return ""
    return digits[:8].zfill(8)


def _codigo2(v) -> str:
    s = _clean_code(v)
    if s.isdigit():
        return str(int(s)).zfill(2)[-2:]
    return s[:2]


def _clean_code(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    s = str(v).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def _nome_norm(nome: str) -> str:
    decomposed = unicodedata.normalize("NFKD", nome or "")
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii")
    return " ".join(ascii_only.upper().split())


def _parse_date_entrada(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _clean_code(v)
    digits = _DIGITS.sub("", s)
    try:
        if len(digits) == 8:  # YYYYMMDD
            return date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _format_cnae(v) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    if not s:
        return ""
    digits = _DIGITS.sub("", s)
    if len(digits) == 7 and re.fullmatch(r"[\d./-]+", s):
        return f"{digits[:4]}-{digits[4]}/{digits[5:]}"
    return s


def _cnaes_secundarios(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        items = list(v)
    else:
        items = re.split(r"[;,]", str(v))
    out = [_format_cnae(x) for x in items]
    return [c for c in out if c and set(c) - {"0", "-", "/"}]


def _cnae_matches(code: str, preset_codes: tuple[str, ...]) -> bool:
    if not code:
        return False
    for p in preset_codes:
        if p.endswith("/"):
            if code.startswith(p):
                return True
        elif code == p:
            return True
    return False


def _expand_presets(presets) -> tuple[str, ...]:
    codes: list[str] = []
    for p in presets or ():
        codes.extend(CNAE_PRESETS.get(p, (p,)))
    return tuple(codes)


def _to_cents(v) -> int:
    if v is None or isinstance(v, bool):
        return 0
    if isinstance(v, (int, float)):
        return round(float(v) * 100)
    s = str(v).strip().replace("R$", "").strip()
    if not s:
        return 0
    try:
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        return round(float(s) * 100)
    except ValueError:
        return 0


_PORTE_CODES = {
    "01": "MICRO EMPRESA",
    "1": "MICRO EMPRESA",
    "ME": "MICRO EMPRESA",
    "03": "EMPRESA DE PEQUENO PORTE",
    "3": "EMPRESA DE PEQUENO PORTE",
    "EPP": "EMPRESA DE PEQUENO PORTE",
    "05": "DEMAIS",
    "5": "DEMAIS",
}


def _porte(v) -> str:
    s = _clean_code(v)
    return _PORTE_CODES.get(s.upper(), s)


def _situacao_codigo(v) -> str:
    s = _clean_code(v)
    if s.isdigit():
        return str(int(s)).zfill(2)[-2:]
    return ""


def _situacao_descr(codigo: str, texto) -> str:
    t = str(texto or "").strip()
    if t and not t.isdigit() and len(t) > 2:
        return t[:60]
    return SITUACAO_DESCRICOES.get(codigo, "")


def _dialect_name(db) -> str:
    try:
        bind = db.get_bind()
    except Exception:
        bind = getattr(db, "bind", None)
    for obj in (bind, getattr(bind, "sync_engine", None)):
        dialect = getattr(obj, "dialect", None)
        if dialect is not None:
            return dialect.name
    return ""


def _pick(row: dict, *names):
    for n in names:
        v = row.get(n)
        if v is not None and v != "":
            return v
    return None


def _email_domain(valor: str) -> str:
    return valor.rsplit("@", 1)[1] if "@" in (valor or "") else ""


def _norm_domain(v) -> str:
    s = str(v or "").strip().lower()
    if s.startswith("*."):
        s = s[2:]
    return s.lstrip("@").strip()


# --- Contato upsert (shared) ----------------------------------------------------

async def _suppression_hash_sets(db, hashes: set[str]) -> tuple[set[str], set[str]]:
    if not hashes:
        return set(), set()
    rows = (
        await db.execute(
            select(BrSuppression.tipo, BrSuppression.valor_hash).where(
                BrSuppression.valor_hash.in_(hashes)
            )
        )
    ).all()
    email_set = {h for t, h in rows if t == "email"}
    phone_set = {h for t, h in rows if t in _PHONE_TIPOS}
    return email_set, phone_set


async def _upsert_contato(db, cnpj_raiz, item, now, suppr, existing_map=None):
    """suppr = (email_hashes, phone_hashes). Caller owns commit."""
    tipo = str(item.get("tipo") or "").strip().lower()
    if tipo not in ("email",) + _PHONE_TIPOS:
        return None
    valor = canonical_contact(tipo, str(item.get("valor") or ""))
    if not valor:
        return None
    email_hashes, phone_hashes = suppr
    h = suppression_hash(tipo, valor)
    is_suppressed = h in (email_hashes if tipo == "email" else phone_hashes)
    domain = item.get("domain") or (_email_domain(valor) if tipo == "email" else None) or None

    key = (cnpj_raiz, tipo, valor)
    existing = None
    if existing_map is not None:
        existing = existing_map.get(key)
    else:
        existing = (
            await db.execute(
                select(BrContato).where(
                    BrContato.cnpj_raiz == cnpj_raiz,
                    BrContato.tipo == tipo,
                    BrContato.valor == valor,
                )
            )
        ).scalar_one_or_none()

    if existing is None:
        row = BrContato(
            cnpj_raiz=cnpj_raiz,
            pessoa_id=item.get("pessoa_id") or None,
            tipo=tipo,
            valor=valor,
            person_name=item.get("person_name") or None,
            person_role=item.get("person_role") or None,
            domain=domain,
            source=str(item.get("source") or "")[:30],
            source_url=(str(item["source_url"])[:1000] if item.get("source_url") else None),
            confidence=str(item.get("confidence") or ""),
            pattern=(str(item["pattern"])[:60] if item.get("pattern") else None),
            whatsapp=item.get("whatsapp") if isinstance(item.get("whatsapp"), bool) else None,
            whatsapp_business=item.get("whatsapp_business") if isinstance(item.get("whatsapp_business"), bool) else None,
            validated=item.get("validated") if isinstance(item.get("validated"), bool) else None,
            status="suppressed" if is_suppressed else "active",
            first_seen_at=now,
            last_seen_at=now,
        )
        db.add(row)
        if existing_map is not None:
            existing_map[key] = row
        return row

    new_conf = str(item.get("confidence") or "")
    if new_conf and CONFIDENCE_RANK.get(new_conf, 0) >= CONFIDENCE_RANK.get(existing.confidence or "", 0):
        for field in ("source", "source_url", "pattern", "person_name", "person_role"):
            v = item.get(field)
            if v:
                setattr(existing, field, str(v))
        existing.confidence = new_conf
    if isinstance(item.get("whatsapp"), bool):
        existing.whatsapp = item["whatsapp"]
    if isinstance(item.get("whatsapp_business"), bool):
        existing.whatsapp_business = item["whatsapp_business"]
    if isinstance(item.get("validated"), bool):
        existing.validated = item["validated"]
    if existing.pessoa_id is None and item.get("pessoa_id"):
        existing.pessoa_id = item["pessoa_id"]
    if existing.domain is None and domain:
        existing.domain = domain
    existing.last_seen_at = now
    if is_suppressed:
        existing.status = "suppressed"
    elif existing.status != "invalid":
        existing.status = "active"
    if existing_map is not None:
        existing_map[key] = existing
    return existing


# --- Suppression ----------------------------------------------------------------

async def _sweep_crm(db, email_hashes: set[str], phone_hashes: set[str], now) -> int:
    if not email_hashes and not phone_hashes:
        return 0
    from aios.core.crm_intelligence import Contact

    # shortcut: full scan + hash compare. Opt-out path only; add hash index if crm grows.
    rows = (await db.execute(select(Contact))).scalars().all()
    changed = 0
    for c in rows:
        hit = False
        if email_hashes and c.email and suppression_hash("email", c.email) in email_hashes:
            hit = True
        if not hit and phone_hashes and c.phone and suppression_hash("phone", c.phone) in phone_hashes:
            hit = True
        if hit:
            if c.contact_allowed or c.opt_out_at is None:
                changed += 1
            c.contact_allowed = False
            if c.opt_out_at is None:
                c.opt_out_at = now
    return changed


async def suppress(db, tipo, valor, motivo="opt_out", source="") -> bool:
    """Insert global suppression (idempotent) and sweep br_contatos + crm_contacts."""
    tipo = str(tipo or "").strip().lower()
    canonical = canonical_contact(tipo, str(valor or ""))
    if not tipo or not canonical:
        return False
    h = suppression_hash(tipo, canonical)
    exists = (
        await db.execute(
            select(BrSuppression).where(
                BrSuppression.tipo == tipo, BrSuppression.valor_hash == h
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        return False
    now = _now()
    db.add(BrSuppression(tipo=tipo, valor_hash=h, motivo=motivo or "opt_out", source=source or ""))
    group = ("email",) if tipo == "email" else _PHONE_TIPOS if tipo in _PHONE_TIPOS else (tipo,)
    await db.execute(
        update(BrContato)
        .where(BrContato.tipo.in_(group), BrContato.valor == canonical, BrContato.status != "suppressed")
        .values(status="suppressed")
    )
    await _sweep_crm(
        db,
        {h} if tipo == "email" else set(),
        {h} if tipo in _PHONE_TIPOS else set(),
        now,
    )
    await db.commit()
    return True


async def sweep_crm_suppression(db, batch: int = 1000) -> int:
    """Re-apply every br_suppression row to crm_contacts. Returns contacts updated."""
    total = 0
    offset = 0
    batch = max(1, batch)
    now = _now()
    while True:
        rows = (
            await db.execute(
                select(BrSuppression.tipo, BrSuppression.valor_hash)
                .order_by(BrSuppression.tipo, BrSuppression.valor_hash)
                .offset(offset)
                .limit(batch)
            )
        ).all()
        if not rows:
            break
        total += await _sweep_crm(
            db,
            {h for t, h in rows if t == "email"},
            {h for t, h in rows if t in _PHONE_TIPOS},
            now,
        )
        await db.commit()
        offset += len(rows)
        if len(rows) < batch:
            break
    return total


async def servable_contacts(db, cnpj_raiz=None, tipo=None, org_id=None, limit: int = 500):
    """Active, non-catchall contatos minus global + per-org suppressions."""
    stmt = select(BrContato).where(
        BrContato.status == "active",
        BrContato.confidence != "catchall",
    )
    if cnpj_raiz:
        stmt = stmt.where(BrContato.cnpj_raiz == _raiz(cnpj_raiz))
    if tipo:
        stmt = stmt.where(BrContato.tipo == str(tipo).strip().lower())
    rows = (await db.execute(stmt)).scalars().all()

    sup_rows = (await db.execute(select(BrSuppression.tipo, BrSuppression.valor_hash))).all()
    email_hashes = {h for t, h in sup_rows if t == "email"}
    phone_hashes = {h for t, h in sup_rows if t in _PHONE_TIPOS}

    org_emails: set[str] = set()
    org_phones: set[str] = set()
    org_domains: set[str] = set()
    org_cnpjs: set[str] = set()
    if org_id:
        from aios.core.lia import SuppressionEntry

        entries = (
            await db.execute(select(SuppressionEntry).where(SuppressionEntry.org_id == org_id))
        ).scalars().all()
        for e in entries:
            kind = (e.kind or "").strip().lower()
            if kind == "email":
                org_emails.add(canonical_contact("email", e.value or ""))
            elif kind == "phone":
                org_phones.add(canonical_contact("phone", e.value or ""))
            elif kind == "domain":
                org_domains.add(_norm_domain(e.value))
            elif kind == "cnpj":
                digits = _DIGITS.sub("", e.value or "")
                if len(digits) >= 8:
                    org_cnpjs.add(digits[:8])

    out = []
    for c in rows:
        h = suppression_hash(c.tipo, c.valor)
        if c.tipo == "email" and h in email_hashes:
            continue
        if c.tipo in _PHONE_TIPOS and h in phone_hashes:
            continue
        if org_id:
            if c.tipo == "email" and canonical_contact("email", c.valor) in org_emails:
                continue
            if c.tipo in _PHONE_TIPOS and canonical_contact("phone", c.valor) in org_phones:
                continue
            domain = _norm_domain(c.domain) if c.domain else _norm_domain(_email_domain(c.valor))
            if domain and domain in org_domains:
                continue
            if c.cnpj_raiz in org_cnpjs:
                continue
        out.append(c)
        if len(out) >= limit:
            break
    return out


# --- Crawl queue ------------------------------------------------------------------

async def claim_due_empresas(db, worker_id, limit: int = 100, lease_min: int = 15) -> list[str]:
    now = _now()
    stmt = (
        select(BrEmpresa)
        .where(BrEmpresa.next_refresh_at.is_not(None), BrEmpresa.next_refresh_at <= now)
        .order_by(BrEmpresa.demand_count.desc(), BrEmpresa.next_refresh_at.asc())
        .limit(limit)
    )
    if _dialect_name(db) == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    rows = (await db.execute(stmt)).scalars().all()
    until = now + timedelta(minutes=lease_min)
    for r in rows:
        r.claimed_at = now
        r.claimed_by = worker_id
        r.next_refresh_at = until
    await db.commit()
    return [r.cnpj_raiz for r in rows]


async def record_crawl_result(db, cnpj_raiz, *, contatos, website="", ok, now) -> bool:
    empresa = (
        await db.execute(select(BrEmpresa).where(BrEmpresa.cnpj_raiz == _raiz(cnpj_raiz)))
    ).scalar_one_or_none()
    if empresa is None:
        return False
    if ok:
        empresa.last_crawled_at = now
        empresa.crawl_attempts = 0
        empresa.claimed_at = None
        empresa.claimed_by = ""
        empresa.next_refresh_at = now + timedelta(days=90)
        if website:
            empresa.website = str(website)[:500]
        items = [i for i in (contatos or []) if isinstance(i, dict)]
        hashes = {
            suppression_hash(str(i.get("tipo") or ""), str(i.get("valor") or ""))
            for i in items
            if i.get("tipo") and i.get("valor")
        }
        suppr = await _suppression_hash_sets(db, hashes)
        for item in items:
            await _upsert_contato(db, empresa.cnpj_raiz, item, now, suppr)
    else:
        attempts = (empresa.crawl_attempts or 0) + 1
        empresa.crawl_attempts = attempts
        empresa.claimed_at = None
        empresa.claimed_by = ""
        if attempts >= 5:
            empresa.next_refresh_at = None
        else:
            empresa.next_refresh_at = now + timedelta(days=min(2**attempts, 30))
    await db.commit()
    return True


async def touch_demand(db, cnpj_raiz) -> bool:
    empresa = (
        await db.execute(select(BrEmpresa).where(BrEmpresa.cnpj_raiz == _raiz(cnpj_raiz)))
    ).scalar_one_or_none()
    if empresa is None:
        return False
    # Demand only reorders the claim queue; it must never move next_refresh_at.
    # Enrich calls touch at the end of every run — pulling the date forward here
    # would override record_crawl_result backoff and loop the refresh job.
    empresa.demand_count = (empresa.demand_count or 0) + 1
    await db.commit()
    return True


# --- Retention --------------------------------------------------------------------

async def archive_stale_contatos(db, now, stale_days: int = 365, batch: int = 5000) -> int:
    cutoff = now - timedelta(days=stale_days)
    rows = (
        (
            await db.execute(
                select(BrContato)
                .join(BrEmpresa, BrEmpresa.cnpj_raiz == BrContato.cnpj_raiz)
                .where(
                    BrContato.status == "active",
                    BrContato.last_seen_at.is_not(None),
                    BrContato.last_seen_at < cutoff,
                    BrEmpresa.demand_count == 0,
                )
                .limit(batch)
            )
        )
        .scalars()
        .all()
    )
    for r in rows:
        r.status = "archived"
        r.archived_at = now
    await db.commit()
    return len(rows)


async def purge_archived(db, now, retain_days: int = 400, batch: int = 5000) -> int:
    cutoff = now - timedelta(days=retain_days)
    ids = (
        (
            await db.execute(
                select(BrContato.id)
                .where(
                    BrContato.status == "archived",
                    BrContato.archived_at.is_not(None),
                    BrContato.archived_at < cutoff,
                )
                .limit(batch)
            )
        )
        .scalars()
        .all()
    )
    if ids:
        await db.execute(delete(BrContato).where(BrContato.id.in_(ids)))
    await db.commit()
    return len(ids)


# --- DuckDB / Receita import --------------------------------------------------------

def _duckdb():
    try:
        import duckdb
    except ImportError as exc:
        raise ImportError(
            "duckdb is required for Receita parquet import (pip install duckdb)"
        ) from exc
    return duckdb


def _parquet_columns(con, path) -> dict[str, str]:
    quoted = str(path).replace("'", "''")
    cur = con.execute(f"SELECT * FROM read_parquet('{quoted}') LIMIT 0")
    return {d[0].lower(): d[0] for d in cur.description}


def _col_expr(table: str, candidates, cols: dict[str, str]) -> str:
    for c in candidates:
        actual = cols.get(c.lower())
        if actual:
            return f'{table}."{actual}"'
    return "CAST(NULL AS VARCHAR)"


async def load_socios_for(db, cnpj_raizes, *, socios_parquet, qualificacoes_parquet=None) -> int:
    duckdb = _duckdb()
    raizes: list[str] = []
    seen: set[str] = set()
    for r in cnpj_raizes or []:
        raiz = _raiz(r)
        if raiz and raiz not in seen:
            seen.add(raiz)
            raizes.append(raiz)
    if not raizes:
        return 0

    qual_map: dict[str, str] = {}
    con = duckdb.connect(":memory:")
    try:
        if qualificacoes_parquet:
            qcols = _parquet_columns(con, qualificacoes_parquet)
            qpath = str(qualificacoes_parquet).replace("'", "''")
            code_expr = _col_expr("q", ("codigo_qualificacao", "qualificacao_codigo", "codigo", "cod_qualificacao"), qcols)
            nome_expr = _col_expr("q", ("descricao_qualificacao", "qualificacao", "nome", "descricao"), qcols)
            for code, nome in con.execute(
                f"SELECT {code_expr} AS code, {nome_expr} AS nome FROM read_parquet('{qpath}') q"
            ).fetchall():
                if code is None:
                    continue
                key = _clean_code(code)
                qual_map[key] = str(nome or "")
                if key.isdigit():
                    qual_map[str(int(key)).zfill(2)] = str(nome or "")

        scols = _parquet_columns(con, socios_parquet)
        spath = str(socios_parquet).replace("'", "''")
        raiz_expr = _col_expr("s", ("cnpj_basico", "cnpj_raiz", "raiz"), scols)
        nome_expr = _col_expr("s", ("nome_socio", "nome", "socio_nome"), scols)
        cod_expr = _col_expr("s", ("qualificacao_socio", "qualificacao_codigo", "codigo_qualificacao"), scols)
        tipo_expr = _col_expr("s", ("identificador_socio", "tipo_pessoa", "tipo_socio"), scols)
        data_expr = _col_expr("s", ("data_entrada_sociedade", "data_entrada", "data_entrada_socio"), scols)
        qual_txt_expr = _col_expr("s", ("qualificacao_descricao", "descricao_qualificacao", "qualificacao_nome"), scols)
        in_list = ",".join(f"'{r}'" for r in raizes)
        cur = con.execute(
            f"SELECT {raiz_expr} AS raiz, {nome_expr} AS nome, {cod_expr} AS cod, "
            f"{tipo_expr} AS tipo, {data_expr} AS data_entrada, {qual_txt_expr} AS qual_txt "
            f"FROM read_parquet('{spath}') s "
            f"WHERE lpad(regexp_replace(CAST({raiz_expr} AS VARCHAR), '[^0-9]', ''), 8, '0') IN ({in_list})"
        )
        fetched = []
        while True:
            chunk = cur.fetchmany(5000)
            if not chunk:
                break
            fetched.extend(chunk)
    finally:
        con.close()

    await db.execute(delete(BrEmpresaPessoa).where(BrEmpresaPessoa.cnpj_raiz.in_(raizes)))
    inserted: dict[tuple, BrEmpresaPessoa] = {}
    for raiz_raw, nome_raw, cod_raw, tipo_raw, data_raw, qual_txt in fetched:
        raiz = _raiz(raiz_raw)
        nome = str(nome_raw or "").strip()
        if not raiz or not nome:
            continue
        cod = _clean_code(cod_raw)
        qualificacao = qual_map.get(cod) or qual_map.get(str(int(cod)).zfill(2) if cod.isdigit() else cod) or str(qual_txt or "")
        nome_norm = _nome_norm(nome)
        key = (raiz, nome_norm, qualificacao)
        if key in inserted:
            continue
        row = BrEmpresaPessoa(
            cnpj_raiz=raiz,
            nome=nome,
            nome_norm=nome_norm,
            qualificacao=qualificacao[:120],
            qualificacao_codigo=cod[:10],
            tipo_pessoa=_clean_code(tipo_raw)[:20],
            is_admin="ADMINISTRADOR" in f"{qualificacao} {nome}".upper(),
            data_entrada=_parse_date_entrada(data_raw),
        )
        inserted[key] = row
        db.add(row)
    await db.commit()
    return len(inserted)


async def run_receita_import(
    *,
    parquet_dir,
    referencia,
    presets=tuple(CNAE_PRESETS),
    batch_size: int = 5000,
    force: bool = False,
    cursor: str | None = None,
    max_seconds: float | None = None,
) -> dict:
    duckdb = _duckdb()  # raises clear ImportError if missing
    from aios.db.engine import async_session

    _t0 = time.monotonic()
    referencia = str(referencia)
    preset_codes = _expand_presets(presets)
    counters: dict = {
        "cursor": None,
        "est_part": 0,
        "empresas_upserted": 0,
        "empresas_inserted": 0,
        "empresas_updated": 0,
        "contatos_upserted": 0,
        "contatos_inserted": 0,
        "filtradas": 0,
        "batches": 0,
    }

    _start_part = 0
    _clean_cursor = re.sub(r"\D", "", cursor or "")
    _clean_cursor = _clean_cursor if len(_clean_cursor) == 8 else None
    async with async_session() as db:
        run_id = None
        if not force:
            latest = (
                await db.execute(
                    select(BrImportRun)
                    .where(BrImportRun.referencia == referencia)
                    .order_by(BrImportRun.started_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest is not None and latest.status == "done":
                out = dict(latest.counters or {})
                out.update({"skipped": True, "run_id": latest.id, "referencia": referencia})
                return out
            if latest is not None and latest.status in ("partial", "running", "failed") and (latest.counters or {}).get("cursor"):
                # Resume: counters + cursor persisted by the interrupted chunk.
                # 'running' included: a killed invocation (exec timeout/OOM) never
                # flips its row to partial, but its flushed cursor is still valid.
                counters.update({k: v for k, v in (latest.counters or {}).items() if k in counters})
                _clean_cursor = _clean_cursor or (latest.counters or {}).get("cursor")
                try:
                    _start_part = int((latest.counters or {}).get("est_part") or 0)
                except Exception:
                    _start_part = 0
                latest.status = "running"
                latest.finished_at = None
                await db.commit()
                run_id = latest.id
        if run_id is None:
            run = BrImportRun(status="running", fonte="receita_cnpj", referencia=referencia, counters={})
            db.add(run)
            await db.commit()
            run_id = run.id

    _emp_single = Path(parquet_dir) / "empresas.parquet"
    _est_single = Path(parquet_dir) / "estabelecimentos.parquet"
    emp_ref = _emp_single if _emp_single.exists() else Path(parquet_dir) / "empresas" / "*.parquet"
    if _est_single.exists():
        _est_parts = [_est_single]
    else:
        _est_parts = sorted((Path(parquet_dir) / "estabelecimentos").glob("*.parquet"))
    if not _est_parts:
        raise FileNotFoundError(f"no estabelecimentos parquet parts under {parquet_dir}")
    con = duckdb.connect(":memory:")
    # Cap DuckDB memory/threads and spill sort/hash to disk: unbounded, the
    # full-scan query OOM-killed the embedded worker process mid-import.
    Path("/tmp/duckdb_tmp").mkdir(parents=True, exist_ok=True)
    con.execute("SET memory_limit='1500MB'")
    con.execute("SET threads=2")
    con.execute("SET temp_directory='/tmp/duckdb_tmp'")
    con.execute("SET max_temp_directory_size='30GB'")
    try:
        # Municipio code -> name (Receita estabelecimentos carry the jurisdicao
        # code, e.g. '2051'; the domain table carries names). Optional file.
        _muni_map: dict[str, str] = {}
        _muni_single = Path(parquet_dir) / "municipios.parquet"
        _muni_ref = _muni_single if _muni_single.exists() else Path(parquet_dir) / "municipios" / "*.parquet"
        try:
            _mcols = _parquet_columns(con, _muni_ref)
            _code_key = next((_mcols[k] for k in ("codigo", "codigo_municipio", "municipio_codigo") if k in _mcols), None)
            _name_key = next((_mcols[k] for k in ("descricao", "nome", "nome_municipio") if k in _mcols), None)
            if _code_key and _name_key:
                for _code, _name in con.execute(
                    f"SELECT \"{_code_key}\", \"{_name_key}\" FROM read_parquet('{str(_muni_ref).replace(chr(39), chr(39) * 2)}')"
                ).fetchall():
                    if _code:
                        _muni_map[str(_code).strip()] = str(_name or "").strip()
        except Exception:
            _muni_map = {}
        ecols = _parquet_columns(con, emp_ref)
        _exact = [d for d in (_DIGITS.sub("", pc) for pc in preset_codes) if len(d) == 7]
        _prefix = [d for pc, d in ((_pc, _DIGITS.sub("", _pc)) for _pc in preset_codes) if pc.endswith("/")]

        def _conds_for(prin, sec, sit):
            prin_conds = [f"{prin} = '{d}'" for d in _exact] + [f"{prin} LIKE '{p}%'" for p in _prefix]
            sec_wrap = f"(',' || replace({sec},' ','') || ',')"
            sec_conds = [f"{sec_wrap} LIKE '%,{d},%'" for d in _exact] + [f"{sec_wrap} LIKE '%,{p}%'" for p in _prefix]
            out = []
            if prin_conds:
                ativa_sql = ",".join("'" + _c.replace("'", "''") + "'" for _c in sorted(ATIVA_SITUACOES))
                out.append(f"(lpad({sit}, 2, '0') IN ({ativa_sql}) AND ({' OR '.join(prin_conds)}))")
            if sec_conds:
                out.append(f"({' OR '.join(sec_conds)})")
            return " OR ".join(out)

        _epath = str(emp_ref).replace("'", "''")
        for _part_idx, _part_path in enumerate(_est_parts):
            if _part_idx < _start_part:
                continue
            counters["est_part"] = _part_idx
            _spath = str(_part_path).replace("'", "''")
            _scols = _parquet_columns(con, _part_path)
            _s_raiz = _col_expr("s", ("cnpj_basico", "cnpj_raiz", "raiz"), _scols)
            _s_ident = _col_expr("s", ("identificador_matriz_filial", "tipo_estabelecimento"), _scols)
            _ident_key = "CAST(" + _s_ident + " AS VARCHAR)"
            _s_prin = _col_expr("s", ("cnae_fiscal_principal", "cnae_principal", "cnae_fiscal", "cnae"), _scols)
            _s_sec = _col_expr("s", ("cnae_fiscal_secundaria", "cnaes_secundarios", "cnae_secundaria", "cnaes_fiscais_secundarios"), _scols)
            _s_sit = _col_expr("s", ("situacao_cadastral", "situacao_codigo", "situacao"), _scols)
            _filter_inner = _conds_for(_s_prin, _s_sec, _s_sit)
            _outer_inner = _conds_for("b.cnae_prin", "b.cnae_sec", "b.situacao_cod")
            _is_matriz = f"CASE WHEN {_ident_key} IN ('1', 'MATRIZ', 'Matriz') THEN 1 ELSE 0 END"
            _s_cols = {
                "nome_fantasia": ("nome_fantasia", "fantasia"),
                "situacao_cod": ("situacao_cadastral", "situacao_codigo", "situacao"),
                "situacao_txt": ("situacao", "situacao_descricao", "descricao_situacao"),
                "cnae_prin": ("cnae_fiscal_principal", "cnae_principal", "cnae_fiscal", "cnae"),
                "cnae_sec": ("cnae_fiscal_secundaria", "cnaes_secundarios", "cnae_secundaria", "cnaes_fiscais_secundarios"),
                "uf": ("uf", "unidade_federativa"),
                "municipio": ("municipio", "nome_municipio", "municipio_descricao", "cidade"),
                "email": ("correio_eletronico", "email"),
                "tel_principal": ("telefone_principal", "telefone"),
                "ddd1": ("ddd1", "ddd"),
                "tel1": ("telefone1", "telefone_1"),
                "ddd2": ("ddd2",),
                "tel2": ("telefone2", "telefone_2"),
            }
            _best_selects = ", ".join(
                f"arg_max({_col_expr('s', candidates, _scols)}, {_is_matriz}) AS {alias}"
                for alias, candidates in _s_cols.items()
            )
            con.execute("DROP TABLE IF EXISTS cand")
            con.execute("DROP TABLE IF EXISTS best")
            con.execute(
                f"CREATE TEMP TABLE cand AS SELECT DISTINCT CAST({_s_raiz} AS VARCHAR) AS raiz "
                f"FROM read_parquet('{_spath}') s WHERE {_filter_inner or '1=1'}"
            )
            con.execute(
                f"CREATE TEMP TABLE best AS SELECT CAST({_s_raiz} AS VARCHAR) AS raiz, {_best_selects} "
                f"FROM read_parquet('{_spath}') s WHERE CAST({_s_raiz} AS VARCHAR) IN (SELECT raiz FROM cand) "
                f"GROUP BY CAST({_s_raiz} AS VARCHAR)"
            )
            _cursor_sql = _clean_cursor if _part_idx == _start_part else None
            sql = (
                "SELECT "
                f"{_col_expr('e', ('cnpj_basico', 'cnpj_raiz', 'raiz'), ecols)} AS raiz, "
                f'{_col_expr("e", ("razao_social", "nome_empresarial"), ecols)} AS razao_social, '
                f'{_col_expr("e", ("natureza_juridica", "natureza_juridica_codigo"), ecols)} AS natureza_juridica, '
                f'{_col_expr("e", ("capital_social",), ecols)} AS capital_social, '
                f'{_col_expr("e", ("capital_social_cents",), ecols)} AS capital_cents_raw, '
                f'{_col_expr("e", ("porte_empresa", "porte"), ecols)} AS porte, '
                "b.nome_fantasia AS nome_fantasia, b.situacao_cod AS situacao_cod, b.situacao_txt AS situacao_txt, "
                "b.cnae_prin AS cnae_prin, b.cnae_sec AS cnae_sec, b.uf AS uf, b.municipio AS municipio, "
                "b.email AS email, b.tel_principal AS tel_principal, b.ddd1 AS ddd1, b.tel1 AS tel1, b.ddd2 AS ddd2, b.tel2 AS tel2 "
                f"FROM read_parquet('{_epath}') e JOIN best b ON CAST({_col_expr('e', ('cnpj_basico', 'cnpj_raiz', 'raiz'), ecols)} AS VARCHAR) = b.raiz"
                + (f" WHERE CAST({_col_expr('e', ('cnpj_basico', 'cnpj_raiz', 'raiz'), ecols)} AS VARCHAR) > '{_cursor_sql}'" if _cursor_sql else (f" WHERE {_outer_inner}" if _outer_inner else ""))
                + (f" AND ({_outer_inner})" if _cursor_sql and _outer_inner else "")
                + f" ORDER BY CAST({_col_expr('e', ('cnpj_basico', 'cnpj_raiz', 'raiz'), ecols)} AS VARCHAR) ASC"
            )
            cur = con.execute(sql)
            col_names = [d[0] for d in cur.description]

            while True:
                chunk = cur.fetchmany(batch_size)
                if not chunk:
                    break
                counters["batches"] += 1
                now = _now()
                raws = [dict(zip(col_names, row)) for row in chunk]
                prepared = []
                for raw in raws:
                    raiz = _raiz(raw.get("raiz"))
                    if not raiz:
                        counters["filtradas"] += 1
                        continue
                    cod_sit = _situacao_codigo(raw.get("situacao_cod"))
                    ativa = cod_sit in ATIVA_SITUACOES
                    prin = _format_cnae(raw.get("cnae_prin"))
                    secs = _cnaes_secundarios(raw.get("cnae_sec"))
                    if not ((ativa and _cnae_matches(prin, preset_codes)) or any(_cnae_matches(s, preset_codes) for s in secs)):
                        counters["filtradas"] += 1
                        continue
                    cents_raw = raw.get("capital_cents_raw")
                    capital = int(cents_raw) if cents_raw not in (None, "") else _to_cents(raw.get("capital_social"))
                    email = canonical_contact("email", str(raw.get("email") or "")) or None
                    if email and "@" not in email:
                        email = None
                    tel_digits = _DIGITS.sub(
                        "",
                        str(
                            _pick(raw, "tel_principal")
                            or ((_DIGITS.sub("", str(raw.get("ddd1") or "")) + _DIGITS.sub("", str(raw.get("tel1") or ""))) or (_DIGITS.sub("", str(raw.get("ddd2") or "")) + _DIGITS.sub("", str(raw.get("tel2") or ""))))
                            or ""
                        ),
                    )
                    telefone = canonical_contact("phone", tel_digits) if tel_digits and set(tel_digits) != {"0"} else None
                    natureza = _clean_code(raw.get("natureza_juridica"))
                    _muni_raw = str(raw.get("municipio") or "").strip()
                    _muni_nome = _muni_map.get(_muni_raw) or _muni_map.get(_muni_raw.zfill(4)) or _muni_raw
                    identity = {
                        "razao_social": str(raw.get("razao_social") or "")[:255],
                        "nome_fantasia": str(raw.get("nome_fantasia") or "")[:255],
                        "natureza_juridica": natureza[:10] if natureza else None,
                        "porte": _porte(raw.get("porte"))[:30],
                        "capital_social_cents": capital,
                        "cnae_principal": prin[:9],
                        "cnaes_secundarios": secs,
                        "situacao_codigo": cod_sit,
                        "situacao": _situacao_descr(cod_sit, raw.get("situacao_txt")),
                        "is_active": ativa,
                        "uf": str(raw.get("uf") or "")[:2].upper(),
                        "municipio": _muni_nome[:120],
                        "email_receita": email,
                        "telefone_receita": telefone,
                    }
                    prepared.append((raiz, identity, email, telefone, ativa))

                if raws:
                    _last_raiz = _raiz(raws[-1].get("raiz"))
                    if _last_raiz:
                        counters["cursor"] = _last_raiz
                async with async_session() as db:
                    if _dialect_name(db) == "postgresql":
                        await db.execute(text("SET LOCAL statement_timeout = 0"))
                    raizes = [p[0] for p in prepared]
                    existing_map: dict[str, BrEmpresa] = {}
                    contato_map: dict[tuple, BrContato] = {}
                    if raizes:
                        existing_map = {
                            e.cnpj_raiz: e
                            for e in (
                                await db.execute(select(BrEmpresa).where(BrEmpresa.cnpj_raiz.in_(raizes)))
                            ).scalars().all()
                        }
                        contato_map = {
                            (c.cnpj_raiz, c.tipo, c.valor): c
                            for c in (
                                await db.execute(select(BrContato).where(BrContato.cnpj_raiz.in_(raizes)))
                            ).scalars().all()
                        }
                    hashes = set()
                    for _, _, email, telefone, _ in prepared:
                        if email:
                            hashes.add(suppression_hash("email", email))
                        if telefone:
                            hashes.add(suppression_hash("phone", telefone))
                    suppr = await _suppression_hash_sets(db, hashes)
                    source_url = f"receita:estabelecimentos:{referencia}"
                    for raiz, identity, email, telefone, ativa in prepared:
                        emp = existing_map.get(raiz)
                        if emp is None:
                            emp = BrEmpresa(cnpj_raiz=raiz, **identity, next_refresh_at=now if ativa else None)
                            db.add(emp)
                            existing_map[raiz] = emp
                            counters["empresas_inserted"] += 1
                        else:
                            for k, v in identity.items():
                                setattr(emp, k, v)
                            if not ativa:
                                emp.next_refresh_at = None
                            counters["empresas_updated"] += 1
                        counters["empresas_upserted"] += 1
                    # Flush empresas first: no relationship links the mappers, so the
                    # UoW does not order contato inserts after their parent empresas
                    # (SQLite tests hid this — FK enforcement off there, on in PG).
                    await db.flush()
                    for raiz, identity, email, telefone, ativa in prepared:
                        if email:
                            before = len(contato_map)
                            await _upsert_contato(db, raiz, {"tipo": "email", "valor": email, "source": "receita", "source_url": source_url, "confidence": "public_found"}, now, suppr, contato_map)
                            counters["contatos_inserted"] += int(len(contato_map) > before)
                            counters["contatos_upserted"] += 1
                        if telefone:
                            before = len(contato_map)
                            await _upsert_contato(db, raiz, {"tipo": "phone", "valor": telefone, "source": "receita", "source_url": source_url, "confidence": "public_found"}, now, suppr, contato_map)
                            counters["contatos_inserted"] += int(len(contato_map) > before)
                            counters["contatos_upserted"] += 1
                    await db.commit()
                _partial = bool(max_seconds and time.monotonic() - _t0 > max_seconds and len(chunk) == batch_size)
                async with async_session() as db:
                    _rr = await db.get(BrImportRun, run_id)
                    if _rr is not None:
                        _rr.counters = dict(counters)
                        _rr.status = "partial" if _partial else "running"
                        if _partial:
                            _rr.finished_at = _now()
                        await db.commit()
                if _partial:
                    return {**counters, "partial": True, "run_id": run_id, "referencia": referencia}
            counters["est_part"] = _part_idx + 1
            counters["cursor"] = None
            async with async_session() as db:
                _rr = await db.get(BrImportRun, run_id)
                if _rr is not None:
                    _rr.counters = dict(counters)
                    await db.commit()
    except Exception as exc:
        async with async_session() as db:
            run_row = await db.get(BrImportRun, run_id)
            if run_row is not None:
                run_row.status = "failed"
                run_row.finished_at = _now()
                run_row.counters = dict(counters)
                run_row.erro = str(exc)[:2000]
                await db.commit()
        raise
    finally:
        con.close()

    async with async_session() as db:
        run_row = await db.get(BrImportRun, run_id)
        if run_row is not None:
            run_row.status = "done"
            run_row.finished_at = _now()
            run_row.counters = dict(counters)
            await db.commit()
    return counters


__all__ = [
    "ATIVA_SITUACOES",
    "CNAE_PRESETS",
    "EI_NATUREZA_CODES",
    "is_ei_empresa",
    "is_spe_shell",
    "BrContato",
    "BrEmpresa",
    "BrEmpresaPessoa",
    "BrImportRun",
    "BrSuppression",
    "archive_stale_contatos",
    "canonical_contact",
    "claim_due_empresas",
    "load_socios_for",
    "purge_archived",
    "record_crawl_result",
    "run_receita_import",
    "servable_contacts",
    "suppress",
    "suppression_hash",
    "sweep_crm_suppression",
    "touch_demand",
]
