"""Brazilian company prospecting tools — br_search + br_enrich.

br_search scans the shared global base (`aios.core.br_empresas`, built by
another workstream) for active matriz companies by CNAE preset/free code,
UF, município and porte. br_enrich takes one company (8-digit raiz or full
14-digit CNPJ), refreshes Receita Federal data via BrasilAPI on cache miss,
crawls the company's own site (robots-respecting, SSRF-guarded) for public
person emails/phones/LinkedIn, learns the site email pattern from paired
socio<->email examples, probes inferred candidates over SMTP (never public
emails), and stores everything through `record_crawl_result` so the intel is
shared across orgs — org suppressions are applied only at serve time.

Contract assumptions (aios.core.br_empresas): BrEmpresa(cnpj_raiz PK8,
razao_social, nome_fantasia, porte, situacao, situacao_codigo, is_active, uf,
municipio, cnae_principal formatted "4120-4/00", cnaes_secundarios JSON list,
email_receita, telefone_receita, website, last_crawled_at),
BrEmpresaPessoa(cnpj_raiz, nome, nome_norm, qualificacao, qualificacao_codigo,
tipo_pessoa, is_admin, data_entrada, id), BrContato(cnpj_raiz, pessoa_id,
tipo, valor, person_name, person_role, domain, source, source_url,
confidence, pattern, status, first_seen_at, last_seen_at), CNAE_PRESETS,
canonical_contact, servable_contacts, record_crawl_result, touch_demand.
Imports are guarded inside functions: when the module is absent the tools
answer {"ok": False, ...} instead of breaking the registry.
"""

import asyncio
import difflib
import html as _html
import logging
import random
import re
import smtplib
import string
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY
from aios.tools.ssrf import check_url

logger = logging.getLogger(__name__)

_UA = "AIOS-BRProspector/1.0"
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# Generic/role localparts are never people: normalized (dots/underscores/hyphens
# removed) membership rejects them as person-email candidates.
_ROLE_LOCALPARTS = {
    "contato", "info", "vendas", "comercial", "financeiro", "rh", "suporte",
    "atendimento", "faleconosco", "noreply", "noresponda", "naoresponda",
    "marketing", "imprensa", "privacidade", "privacy", "juridico", "ouvidoria",
    "sac", "help", "admin", "webmaster", "postmaster", "atendimento2",
    "contato2", "comercial2", "equipe", "time", "geral", "office",
}
_PATTERNS = ("first.last", "firstlast", "first_last", "flast", "firstl", "f.last", "first", "last.first")
_SUFFIX_TOKENS = {"jr", "junior", "neto", "filho", "sobrinho"}
_SEED_PATHS = ("/", "/contato", "/contact", "/fale-conosco", "/sobre", "/about",
               "/quem-somos", "/equipe", "/team", "/nossa-equipe")
_KEYWORD_RE = re.compile(r"contato|contact|sobre|about|equipe|team|time|pessoas|socio", re.I)
_ASSET_RE = re.compile(r"\.(pdf|png|jpe?g|gif|webp|svg|ico|css|js|zip|rar|mp4|mp3|woff2?|ttf)$", re.I)
_CNAE_DIGITS = (2, 3, 5, 7)
_PORTE_MAP = {
    "ME": "MICRO EMPRESA",
    "EPP": "EMPRESA DE PEQUENO PORTE",
    "DEMAIS": "DEMAIS",
    "MICRO EMPRESA": "MICRO EMPRESA",
    "EMPRESA DE PEQUENO PORTE": "EMPRESA DE PEQUENO PORTE",
}
_CACHE_DAYS = 90
_BODY_CAP = 256 * 1024


class ReceitaNotFound(Exception):
    """CNPJ not present at Receita Federal (BrasilAPI 404)."""


class ReceitaUnavailable(Exception):
    """BrasilAPI unreachable/5xx/429 — `status` carries the HTTP status when known."""

    def __init__(self, status: int | None = None):
        super().__init__(f"receita indisponível (status {status})")
        self.status = status


# --- small pure helpers (unit-tested) ---------------------------------------

def _digits(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def _cnpj_matriz(raiz: str) -> str:
    """14-digit matriz CNPJ for an 8-digit root (mod-11 check digits)."""
    base = (raiz or "")[:8].ljust(8, "0") + "0001"

    def _dv(nums: str, weights: list[int]) -> str:
        rest = sum(int(d) * w for d, w in zip(nums, weights)) % 11
        return "0" if rest < 2 else str(11 - rest)

    d1 = _dv(base, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    d2 = _dv(base + d1, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return base + d1 + d2


def _norm_cnae(v) -> str | None:
    """Digits-only CNAE prefix/code; valid lengths are 2/3/5/7 (CNAE hierarchy)."""
    d = _digits(v)
    return d if len(d) in _CNAE_DIGITS else None


def _fmt_cnae(digits7: str) -> str:
    """7 CNAE digits -> IBGE formatted form, e.g. 4120400 -> '4120-4/00'."""
    d = _digits(digits7).zfill(7)
    return f"{d[:4]}-{d[4]}/{d[5:]}"


def _norm_name(s) -> str:
    """NFKD ascii-folded lowercase name, whitespace collapsed."""
    txt = unicodedata.normalize("NFKD", str(s or ""))
    txt = txt.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"\s+", " ", txt).strip()


def _name_score(a, b) -> float:
    """Token-set ratio (0..1): fuzzywuzzy-style over difflib on normalized names."""
    na, nb = _norm_name(a), _norm_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    common = " ".join(sorted(ta & tb))
    only_a = " ".join(sorted(ta - tb))
    only_b = " ".join(sorted(tb - ta))
    s1 = " ".join(x for x in (common, only_a) if x).strip()
    s2 = " ".join(x for x in (common, only_b) if x).strip()
    return max(
        difflib.SequenceMatcher(None, common, s1).ratio(),
        difflib.SequenceMatcher(None, common, s2).ratio(),
        difflib.SequenceMatcher(None, s1, s2).ratio(),
    )


def _name_parts(name) -> tuple[str, str] | None:
    """(first, last) ascii tokens, trailing lineage suffixes (Jr/Neto/...) dropped."""
    tokens = [t for t in _norm_name(name).split() if t.isalpha()]
    while len(tokens) > 2 and tokens[-1] in _SUFFIX_TOKENS:
        tokens.pop()
    if len(tokens) < 2:
        return None
    return tokens[0], tokens[-1]


def _apply_pattern(name, pattern: str) -> str | None:
    """Localpart for `pattern` applied to a person name, or None when not derivable."""
    parts = _name_parts(name)
    if parts is None:
        toks = _norm_name(name).split()
        return toks[0] if toks and pattern == "first" else None
    first, last = parts
    return {
        "first.last": f"{first}.{last}",
        "firstlast": f"{first}{last}",
        "first_last": f"{first}_{last}",
        "flast": f"{first[0]}{last}",
        "firstl": f"{first}{last[0]}",
        "f.last": f"{first[0]}.{last}",
        "first": first,
        "last.first": f"{last}.{first}",
    }.get(pattern)


def _learn_patterns(pairs: list[dict]) -> dict[str, list[dict]]:
    """Learn per-domain localpart templates from [{person_name, email}] pairs.

    A template wins iff it explains >=2 distinct persons on the domain without a
    tie at the top, or it is the single pair on the domain. Ties learn nothing.
    Returns {domain: [{pattern, count}]} with learned templates only.
    """
    by_domain: dict[str, dict[str, set[str]]] = {}
    persons: dict[str, set[str]] = {}
    for p in pairs:
        name, email = (p.get("person_name") or "").strip(), (p.get("email") or "").strip().lower()
        if not name or "@" not in email:
            continue
        domain = email.rsplit("@", 1)[1]
        local = email.split("@", 1)[0]
        matched = [t for t in _PATTERNS if _apply_pattern(name, t) == local]
        if not matched:
            continue
        persons.setdefault(domain, set()).add(_norm_name(name))
        slot = by_domain.setdefault(domain, {})
        for t in matched:
            slot.setdefault(t, set()).add(_norm_name(name))
    learned: dict[str, list[dict]] = {}
    for domain, slot in by_domain.items():
        ranked = sorted(((len(v), t) for t, v in slot.items()), reverse=True)
        top_count, top = ranked[0]
        if len(ranked) > 1 and ranked[1][0] == top_count and top_count > 1:
            continue  # tie at the top: ambiguous, learn nothing
        if top_count >= 2 or (top_count == 1 and len(persons.get(domain, ())) == 1):
            learned[domain] = [{"pattern": top, "count": top_count}]
    return learned


def _is_role_email(email: str) -> bool:
    local = (email or "").split("@", 1)[0].lower()
    flat = re.sub(r"[._\-+]", "", local)
    return local in _ROLE_LOCALPARTS or flat in _ROLE_LOCALPARTS


def _norm_phone(raw) -> str | None:
    """BR phone -> '55'+DDD+number digits; drops empty/all-same-digit junk."""
    d = _digits(raw)
    if not d or len(set(d)) == 1:
        return None
    if len(d) in (10, 11):
        d = "55" + d
    if len(d) not in (12, 13) or not d.startswith("55"):
        return None
    return d


def _deobfuscate(text: str) -> str:
    t = text or ""
    t = re.sub(r"\s*[\(\[]\s*at\s*[\)\]]\s*", "@", t, flags=re.I)
    t = re.sub(r"\s*[\(\[]\s*dot\s*[\)\]]\s*", ".", t, flags=re.I)
    t = re.sub(r"\s+at\s+(?=[A-Za-z0-9.\-]+\.[A-Za-z]{2,})", "@", t, flags=re.I)
    return t


def _find_emails(text: str) -> list[str]:
    """All valid emails in `text` (unescaped + deobfuscated), lowercased, deduped."""
    found = _EMAIL_RE.findall(_deobfuscate(_html.unescape(text or "")))
    out: list[str] = []
    seen: set[str] = set()
    for e in found:
        e = e.lower().strip(".,;:")
        if e not in seen:
            seen.add(e)
            out.append(e)
    return out


def _org(tool) -> str:
    return getattr(tool, "_org_id", "") or ""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _br_module():
    """aios.core.br_empresas or None — guarded so registry never breaks on absence."""
    import importlib

    try:
        return importlib.import_module("aios.core.br_empresas")
    except Exception:
        return None


async def _maybe(awaitable):
    if asyncio.iscoroutine(awaitable):
        return await awaitable
    return awaitable


async def _load_suppressions(db, org_id: str) -> dict[str, set[str]]:
    """Org suppression sets by kind: email|phone|domain|cnpj (cnpj stored as raiz8)."""
    out: dict[str, set[str]] = {"email": set(), "phone": set(), "domain": set(), "cnpj": set()}
    if not org_id:
        return out
    try:
        from aios.core.lia import SuppressionEntry
    except Exception:
        return out
    rows = (await db.execute(
        select(SuppressionEntry).where(SuppressionEntry.org_id == org_id)
    )).scalars().all()
    for r in rows:
        val = str(getattr(r, "value", "") or "").strip()
        kind = str(getattr(r, "kind", "") or "")
        if kind == "email":
            out["email"].add(val.lower())
        elif kind == "domain":
            host = urlparse(val if "://" in val else f"//{val}").hostname or val
            out["domain"].add(host.lower().removeprefix("www."))
        elif kind == "phone":
            out["phone"].add(_digits(val))
        elif kind == "cnpj":
            d = _digits(val)
            if d:
                out["cnpj"].add(d[:8])
    return out


def _domain_of(email: str) -> str:
    return (email or "").rsplit("@", 1)[-1].lower()


_FREEMAIL_SUFFIXES = ("gmail.", "outlook.", "hotmail.", "yahoo.", "bol.com.br", "uol.com.br", "icloud.", "proton.")


def _usable_email_domain(email: str) -> bool:
    dom = _domain_of(email or "")
    return bool(dom and "." in dom
                and not any(x in dom for x in ("contab", "assessoria", "escritorio"))
                and not any(x in dom for x in _FREEMAIL_SUFFIXES))


def _pick_disc_email(emails) -> str:
    """First cadastral email whose domain can host a site discovery attempt
    (corporate domain; freemail/accountant domains skipped). A raiz may
    carry several Receita emails — an arbitrary .first() can pick gmail."""
    vals = [str(e or "") for e in (emails or []) if e]
    for e in vals:
        if _usable_email_domain(e):
            return e
    return vals[0] if vals else ""


def _suppressed(suppr: dict, *, email="", phone="", domain="", raiz="") -> bool:
    if email and email.lower() in suppr["email"]:
        return True
    dom = (domain or _domain_of(email)).lower().removeprefix("www.")
    if dom and (dom in suppr["domain"] or dom.split(".", 1)[-1] in suppr["domain"]):
        return True
    if phone and _digits(phone) in suppr["phone"]:
        return True
    if raiz and raiz in suppr["cnpj"]:
        return True
    return False


def _site_domain(website: str) -> str:
    host = urlparse(website if "://" in (website or "") else f"//{website or ''}").hostname or ""
    return host.lower().removeprefix("www.")


_RAZAO_SUFFIX_TOKENS = {
    "ltda", "eireli", "me", "epp", "sa", "cia", "ei", "mei",
    "de", "da", "do", "dos", "das", "e", "em",
}


def _razao_tokens(nome: str) -> list[str]:
    return [t for t in _norm_name(nome).split() if t.isalnum() and len(t) >= 2 and t not in _RAZAO_SUFFIX_TOKENS]


def _discover_candidates(razao: str, email: str = "") -> list[str]:
    """Domain guesses ordered by likelihood: cadastral e-mail domain first
    (unless an accountant's), then razao-slug variants (.com.br before .com).
    Every candidate is verified against the live page before use."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(dom: str) -> None:
        dom = (dom or "").lower().removeprefix("www.")
        if dom and "." in dom and dom not in seen:
            seen.add(dom)
            out.append(dom)

    dom = _domain_of(email or "")
    if _usable_email_domain(email or ""):
        _add(dom)
        _add("lp." + dom)   # landing-page subdomain (campaign sites, e.g. TECHNE)
    toks = _razao_tokens(razao)
    variants: list[str] = []
    if toks:
        variants.append("".join(toks))
        if len(toks) >= 2:
            variants.append("".join(toks[:2]))
        variants.append(toks[0])
        if "incorporadora" in toks:
            variants.append("".join("inc" if t == "incorporadora" else t for t in toks))
    for v in variants:
        for suf in (".com.br", ".com"):
            _add(v + suf)
    return out[:10]


def _site_matches(html: str, razao: str, cnpj_digits: str = "", municipio: str = "") -> bool:
    """True when a fetched homepage plausibly belongs to this company.
    Strict: CNPJ (or root) on the page, OR most significant razao tokens
    PLUS the company's city on the page. Token overlap alone lets homonym
    sites pass (e.g. "Aliança" logistics vs "Aliança Empreendimentos"),
    so a city-less token match is never enough without the CNPJ."""
    if not html:
        return False
    if cnpj_digits:
        d = _digits(html)
        if cnpj_digits in d or cnpj_digits[:8] in d:
            return True
    toks = [t for t in _razao_tokens(razao) if len(t) > 2]
    if not toks:
        return False
    text = _norm_name(html)
    hits = sum(1 for t in toks if t in text)
    if hits / len(toks) < 0.6:
        return False
    if len(toks) >= 2 and hits < 2:
        return False
    muni = _norm_name(municipio)
    if muni and muni.split()[0] not in text:
        return False
    return True


async def _discover_website(razao: str, cnpj14: str = "", email: str = "", deadline: float | None = None, municipio: str = "") -> str:
    """Deterministic site discovery (search engines are unreliable/poisoned
    from datacenter IPs): try candidate domains, fetch, verify CNPJ/razao."""
    page = await _discover_website_page(razao, cnpj14, email, deadline, municipio)
    return (page or {}).get("url") or ""


async def _discover_website_page(razao: str, cnpj14: str = "", email: str = "", deadline: float | None = None, municipio: str = "", phones: list[str] | None = None) -> dict | None:
    """Like _discover_website but returns the verified page (url + html).

    Parent-brand acceptance (owner rule 2026-12-23): the cadastral-email
    domain is the business's own domain by definition; when that domain's
    homepage publishes this CNPJ's cadastral phone, the page counts as
    verified even if the razao tokens do not match (SPE razao != parent
    brand). Returned with phone_match=True so callers can pass
    extra_verified to _apply_phone_validation."""
    if deadline is None:
        deadline = time.monotonic() + 15
    candidates = _discover_candidates(razao, email)
    email_dom = _domain_of(email or "").lower().removeprefix("www.")
    phone_vars: set[str] = set()
    for ph in phones or []:
        d = _digits(ph)
        if d:
            phone_vars.add(d)
            if d.startswith("55") and len(d) > 11:
                phone_vars.add(d[2:])
    async with httpx.AsyncClient(headers={"User-Agent": _UA}, follow_redirects=False) as client:
        for cand in candidates:
            if time.monotonic() > deadline - 6:
                break
            got = await _get(client, f"https://{cand}")
            if got.get("status") != 200:
                continue
            body = got.get("body") or ""
            if _site_matches(body, razao, cnpj14, municipio):
                return {"url": got.get("url") or f"https://{cand}", "html": body}
            if email_dom and (cand == email_dom or cand.endswith("." + email_dom)):
                # Domain-family acceptance (owner rule 2026-12-23): the
                # cadastral-email domain (and its subdomains, e.g. lp.*)
                # belongs to this business by definition; brand token +
                # city on the page tie it to this company even when the
                # full razao tokens do not match (campaign landing pages).
                toks = [t for t in _razao_tokens(razao) if len(t) >= 4]
                text = _norm_name(body)
                muni_first = _norm_name(municipio).split()[0] if _norm_name(municipio) else ""
                if toks and toks[0] in text and (not muni_first or muni_first in text):
                    return {"url": got.get("url") or f"https://{cand}", "html": body, "domain_match": True}
                if cand == email_dom and phone_vars:
                    digs = _digits(body)
                    if any(v and v in digs for v in phone_vars):
                        return {"url": got.get("url") or f"https://{cand}", "html": body, "phone_match": True}
    return None


# --- Receita via BrasilAPI ---------------------------------------------------

def _parse_date(v) -> date | None:
    try:
        return datetime.strptime(str(v or "")[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _owner_name(razao: str) -> str:
    """EI/MEI owner: razao_social minus masked-CPF suffix (' ***123456**')."""
    n = re.sub(r"\s*\*.*$", "", razao or "").strip()
    n = re.sub(r"\s*\d{3}\.?\d{3}\.?\d{3}-?\d{2}\s*$", "", n).strip()
    return n or (razao or "").strip()


def _normalize_receita(payload: dict, cnpj14: str) -> dict:
    """BrasilAPI CNPJ payload (verified shape) -> normalized empresa+socios dict.

    Socio CPF/faixa fields from the payload are deliberately dropped.
    """
    def _fmt_code(v) -> str:
        d = _digits(v)
        return _fmt_cnae(d.zfill(7)) if len(d) == 7 else ""

    socios: list[dict] = []
    for q in payload.get("qsa") or []:
        if not isinstance(q, dict):
            continue
        nome = (q.get("nome_socio") or "").strip()
        if not nome:
            continue
        qual = (q.get("qualificacao_socio") or "").strip()
        socios.append({
            "nome": nome,
            "nome_norm": _norm_name(nome).upper(),  # landed importer uppercases nome_norm
            "qualificacao": qual,
            "qualificacao_codigo": str(q.get("codigo_qualificacao_socio") or ""),
            "tipo_pessoa": str(q.get("identificador_de_socio") or "").strip().upper(),
            "is_admin": "admin" in _norm_name(qual),
            "data_entrada": _parse_date(q.get("data_entrada_sociedade")),
        })
    natureza = (payload.get("natureza_juridica") or "").strip()
    if not socios:
        owner = _owner_name(payload.get("razao_social") or "")
        if owner:
            socios.append({
                "nome": owner,
                "nome_norm": _norm_name(owner).upper(),
                "qualificacao": "Empresário (Individual)" if "empresario" in _norm_name(natureza) else "Titular",
                "qualificacao_codigo": "",
                "tipo_pessoa": "PF",
                "is_admin": True,
                "data_entrada": None,
            })
    phones = [p for p in (_norm_phone(payload.get("ddd_telefone_1")), _norm_phone(payload.get("ddd_telefone_2"))) if p]
    situacao = (payload.get("descricao_situacao_cadastral") or "").strip()
    try:
        capital_cents = round(float(payload.get("capital_social") or 0) * 100)
    except (TypeError, ValueError):
        capital_cents = 0
    return {
        "razao_social": (payload.get("razao_social") or "").strip(),
        "nome_fantasia": (payload.get("nome_fantasia") or "").strip(),
        "porte": str(payload.get("porte") or "").strip(),
        "situacao": situacao,
        "situacao_codigo": (_digits(payload.get("codigo_situacao_cadastral")) or "").zfill(2)[:2],
        "capital_social_cents": capital_cents,
        "is_active": situacao.upper() == "ATIVA",
        "uf": (payload.get("uf") or "").strip().upper(),
        "municipio": (payload.get("municipio") or "").strip(),
        "cnae_principal": _fmt_code(payload.get("cnae_fiscal")),
        "cnaes_secundarios": [c for c in (_fmt_code(s.get("codigo")) for s in (payload.get("cnaes_secundarios") or []) if isinstance(s, dict)) if c],
        "email_receita": (payload.get("email") or "").strip().lower(),
        "telefone_receita": phones[0] if phones else "",
        "natureza_juridica": natureza[:10],  # BrEmpresa.natureza_juridica is String(10) (code)
        "socios": socios,
        "_phones": phones,
        "_cnpj14": cnpj14,
    }


async def _fetch_receita(cnpj14: str) -> dict:
    """GET BrasilAPI CNPJ; 404 -> ReceitaNotFound, 5xx/429 retried once -> ReceitaUnavailable."""
    url = f"https://brasilapi.com.br/api/cnpj/v1/{cnpj14}"
    if check_url(url):
        raise ReceitaUnavailable(None)
    async with httpx.AsyncClient(timeout=10, headers={"User-Agent": _UA}) as client:
        for attempt in range(2):
            try:
                r = await client.get(url, follow_redirects=False)
            except httpx.HTTPError as e:
                raise ReceitaUnavailable(None) from e
            if r.status_code == 200:
                return _normalize_receita(r.json(), cnpj14)
            if r.status_code == 404:
                raise ReceitaNotFound(cnpj14)
            if (r.status_code == 429 or r.status_code >= 500) and attempt == 0:
                await asyncio.sleep(0.5)
                continue
            raise ReceitaUnavailable(r.status_code)
    raise ReceitaUnavailable(None)  # unreachable; loop always returns/raises


# ----site crawl ---------------------------------------------------------------

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}

_pw_browser = None
_pw_lock: asyncio.Lock | None = None


async def _get_browser(url: str) -> dict | None:
    """Headless-Chromium fetch for WAF/Cloudflare-challenge pages (403 to
    httpx). Graceful no-op when playwright/browser is unavailable in the
    runtime (prod container today) — returns None and callers keep the
    httpx result. Disable with AIOS_CRAWLER_BROWSER=0."""
    import os as _os

    if _os.environ.get("AIOS_CRAWLER_BROWSER", "auto").lower() in ("0", "off", "false"):
        return None
    if check_url(url):
        return None
    global _pw_browser, _pw_lock
    try:
        from playwright.async_api import async_playwright
    except Exception:
        return None
    try:
        if _pw_lock is None:
            _pw_lock = asyncio.Lock()
        async with _pw_lock:
            if _pw_browser is None:
                _pw = await async_playwright().start()
                _pw_browser = await _pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = await _pw_browser.new_page(user_agent=_BROWSER_HEADERS["User-Agent"])
            try:
                resp = await page.goto(url, wait_until="load", timeout=20000)
                body = await page.content()
                status = resp.status if resp is not None else 200
                return {"status": status, "body": body[:_BODY_CAP], "url": page.url or url,
                        "content_type": "text/html"}
            finally:
                await page.close()
    except Exception:
        return None


async def _get(client: httpx.AsyncClient, url: str) -> dict:
    """Fetch one URL: manual redirects (<=3, SSRF-checked each hop), 256KB body cap.
    On 401/403/429 (bot/WAF block) retry once with full browser headers, then
    once via headless Chromium when available (_get_browser)."""
    res = await _get_chain(client, url)
    if res.get("status") in (401, 403, 429):
        res2 = await _get_chain(client, url, extra_headers=_BROWSER_HEADERS)
        if res2.get("status") == 200:
            return res2
        browsed = await _get_browser(res2.get("url") or url)
        if browsed is not None and browsed.get("status") == 200:
            return browsed
        return res2 if res2.get("status") is not None else res
    return res


async def _get_chain(client: httpx.AsyncClient, url: str, extra_headers: dict | None = None) -> dict:
    current = url
    for _ in range(4):
        if check_url(current):
            return {"status": None, "body": "", "url": current, "content_type": ""}
        try:
            async with client.stream("GET", current, follow_redirects=False, timeout=8, headers=extra_headers) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    current = urljoin(current, r.headers["location"])
                    continue
                chunks: list[bytes] = []
                size = 0
                async for chunk in r.aiter_bytes():
                    chunks.append(chunk)
                    size += len(chunk)
                    if size >= _BODY_CAP:
                        break
                body = b"".join(chunks)[:_BODY_CAP].decode("utf-8", "ignore")
                return {"status": r.status_code, "body": body, "url": current,
                        "content_type": r.headers.get("content-type", "")}
        except Exception:
            return {"status": None, "body": "", "url": current, "content_type": ""}
    return {"status": None, "body": "", "url": current, "content_type": ""}


def _origin_key(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.")


def _norm_url(url: str) -> str:
    p = urlparse(url)
    path = p.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return f"{p.scheme}://{(p.hostname or '').lower()}{path}"


def _page_text(html_text: str) -> str:
    """Readable page text (prospectcrawl scrape-lite): drop script/style/nav/
    header/footer/aside/form boilerplate, collapse whitespace."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text or "", "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()


async def map_site(website: str, deadline: float | None = None) -> dict:
    """Enumerate same-origin URLs (Firecrawl /map equivalent): sitemap.xml
    (with one index level) + robots.txt Sitemap refs; homepage keyworded
    links as fallback. Returns {website, urls, source}."""
    if deadline is None:
        deadline = time.monotonic() + 15
    site = (website or "").strip()
    if not site:
        return {"website": "", "urls": [], "source": "none"}
    if "://" not in site:
        site = "https://" + site
    parsed = urlparse(site)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    origin_key = _origin_key(site)
    urls: list[str] = []
    seen: set[str] = set()

    def _add(u: str) -> None:
        nu = _norm_url(u)
        if nu and nu not in seen and _origin_key(u) == origin_key and not _ASSET_RE.search(urlparse(u).path):
            seen.add(nu)
            urls.append(_html.unescape(u).strip())

    async with httpx.AsyncClient(headers={"User-Agent": _UA}, follow_redirects=False) as client:
        sm_urls = [urljoin(origin, "/sitemap.xml")]
        try:
            rb = await _get(client, urljoin(origin, "/robots.txt"))
            for line in (rb.get("body") or "").splitlines():
                if line.lower().startswith("sitemap:"):
                    ref = line.split(":", 1)[1].strip()
                    if ref and ref not in sm_urls:
                        sm_urls.append(ref)
        except Exception:
            pass
        source = "sitemap"
        fetched = 0
        queue = list(sm_urls)
        while queue and fetched < 6 and time.monotonic() < deadline and len(urls) < 2000:
            sm_url = queue.pop(0)
            got = await _get(client, sm_url)
            fetched += 1
            if got.get("status") != 200:
                continue
            body = got.get("body") or ""
            locs = [_html.unescape(x).strip() for x in re.findall(r"<loc>\s*(.*?)</loc>", body, re.I)]
            if "<sitemapindex" in body.lower():
                for loc in locs[:10]:
                    if loc not in queue:
                        queue.append(loc)
                continue
            for loc in locs:
                _add(loc)
                if len(urls) >= 2000:
                    break
        if not urls and time.monotonic() < deadline:
            source = "links"
            home = await _get(client, urljoin(origin, "/"))
            if home.get("status") == 200:
                _add(home.get("url") or urljoin(origin, "/"))
                for href in re.findall(r'href\s*=\s*"([^"]+)"', home.get("body") or "", re.I):
                    _add(urljoin(home.get("url") or origin, _html.unescape(href)))
    return {"website": origin, "urls": urls, "source": source if urls else "none"}


async def _crawl_site(website: str, deadline: float | None = None, max_pages: int = 8) -> dict:
    """Robots-respecting same-origin crawl: seeds + sitemap + keyworded homepage links.

    Returns {status: ok|site_unreachable|robots_blocked, website, pages:
    [{url, html, text}], pages_fetched, pages_skipped_robots}. At most
    max_pages fetches (default 8, cap 60).
    """
    if deadline is None:
        deadline = time.monotonic() + 15
    site = website.strip()
    if not site:
        return {"status": "site_unreachable", "website": "", "pages": [],
                "pages_fetched": 0, "pages_skipped_robots": 0}
    if "://" not in site:
        site = "https://" + site
    parsed = urlparse(site)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    origin_key = _origin_key(site)
    result = {"status": "site_unreachable", "website": site, "pages": [],
              "pages_fetched": 0, "pages_skipped_robots": 0}
    async with httpx.AsyncClient(headers={"User-Agent": _UA}, follow_redirects=False) as client:
        robots = RobotFileParser()
        robots.set_url(urljoin(origin, "/robots.txt"))
        try:
            rb = await _get(client, urljoin(origin, "/robots.txt"))
            robots.parse((rb.get("body") or "").splitlines())
        except Exception:
            robots.parse([])  # failure = allow
        queue: list[str] = []
        queued: set[str] = set()

        def _enqueue(u: str) -> None:
            nu = _norm_url(u)
            if nu not in queued and _origin_key(u) == origin_key and not _ASSET_RE.search(urlparse(u).path):
                queued.add(nu)
                queue.append(u)

        for path in _SEED_PATHS:
            _enqueue(urljoin(origin, path))
        # sitemap keywords join the queue behind the home seeds
        try:
            sm = await _get(client, urljoin(origin, "/sitemap.xml"))
            for loc in re.findall(r"<loc>\s*(.*?)</loc>", sm.get("body") or "", re.I)[:200]:
                if _KEYWORD_RE.search(loc):
                    _enqueue(_html.unescape(loc).strip())
        except Exception:
            pass
        attempts = 0
        disallowed = 0
        _max = max(1, min(60, int(max_pages or 8)))
        while queue and attempts < _max and time.monotonic() < deadline:
            url = queue.pop(0)
            if not robots.can_fetch(_UA, url):
                result["pages_skipped_robots"] += 1
                disallowed += 1
                continue
            attempts += 1
            got = await _get(client, url)
            if got.get("status") != 200:
                continue
            ctype = (got.get("content_type") or "").lower()
            if ctype and "html" not in ctype:
                continue
            result["pages"].append({"url": got.get("url") or url, "html": got.get("body") or "",
                                    "text": _page_text(got.get("body") or "")})
            result["pages_fetched"] += 1
            if result["pages_fetched"] == 1:
                result["website"] = got.get("url") or url
            # homepage-style discovery: same-origin keyworded links
            for href in re.findall(r'href\s*=\s*"([^"]+)"', got.get("body") or "", re.I):
                full = urljoin(got.get("url") or url, _html.unescape(href))
                if _origin_key(full) == origin_key and _KEYWORD_RE.search(full):
                    _enqueue(full)
    if result["pages_fetched"] > 0:
        result["status"] = "ok"
    elif disallowed > 0:
        result["status"] = "robots_blocked"
    return result


# --- page extraction ----------------------------------------------------------

def _jsonld_nodes(payload) -> list[dict]:
    nodes: list[dict] = []
    if isinstance(payload, list):
        for item in payload:
            nodes.extend(_jsonld_nodes(item))
    elif isinstance(payload, dict):
        graph = payload.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                nodes.extend(_jsonld_nodes(item))
        nodes.append(payload)
    return nodes


def _jsonld_people(soup) -> list[dict]:
    import json

    people: list[dict] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            payload = json.loads(script.string or script.get_text() or "")
        except Exception:
            continue
        for node in _jsonld_nodes(payload):
            types = node.get("@type") or []
            types = [types] if isinstance(types, str) else list(types)
            if "Person" in types:
                people.append({
                    "name": (node.get("name") or "").strip(),
                    "role": (node.get("jobTitle") or "").strip(),
                    "email": (node.get("email") or "").strip().lower(),
                })
            elif "Organization" in types or "LocalBusiness" in types:
                email = (node.get("email") or "").strip().lower()
                if not email:
                    cp = node.get("contactPoint")
                    cps = cp if isinstance(cp, list) else ([cp] if isinstance(cp, dict) else [])
                    for c in cps:
                        if isinstance(c, dict) and c.get("email"):
                            email = str(c["email"]).strip().lower()
                            break
                if email:
                    people.append({"name": "", "role": "", "email": email})
    return people


def _match_socio(text: str, socios: list[dict]) -> tuple[dict | None, float]:
    best: dict | None = None
    best_score = 0.0
    for s in socios:
        sc = _name_score(s.get("nome", ""), text)
        if sc > best_score:
            best, best_score = s, sc
    return (best, best_score) if best_score >= 0.8 else (None, best_score)


def _extract_page(page_url: str, html_text: str, socios: list[dict]) -> dict:
    """Public intel from one page: person emails (role rejected, socio-paired),
    phones/whatsapp from hrefs, LinkedIn profile/company links, JSON-LD people."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text or "", "html.parser")
    emails: list[dict] = []
    by_email: dict[str, dict] = {}
    elements: dict[str, object] = {}
    for a in soup.find_all("a", href=re.compile(r"mailto:", re.I)):
        addr = unquote(str(a.get("href"))[7:]).split("?", 1)[0].strip().lower()
        if addr and _EMAIL_RE.fullmatch(addr):
            elements.setdefault(addr, a)
    for node in soup.find_all(string=True):
        for e in _find_emails(str(node)):
            elements.setdefault(e, node.parent)
    jsonld = _jsonld_people(soup)
    for person in jsonld:
        if person.get("email") and _EMAIL_RE.fullmatch(person["email"]):
            elements.setdefault(person["email"], None)
    for email, el in elements.items():
        if _is_role_email(email):
            continue
        rec = {"email": email, "person_name": "", "person_role": "", "source_url": page_url}
        # JSON-LD identity wins; role from matched Receita socio when scorched >=0.8
        for person in jsonld:
            if person.get("email") == email and person.get("name"):
                rec["person_name"] = person["name"]
                rec["person_role"] = person.get("role", "")
                break
        # ancestor walk (<=4 levels) looking for a socio name near the email
        if el is not None:
            cur = el
            for _ in range(4):
                if cur is None:
                    break
                socio, _sc = _match_socio(cur.get_text(" ", strip=True), socios)
                if socio:
                    rec["person_name"] = rec["person_name"] or socio.get("nome", "")
                    rec["person_role"] = rec["person_role"] or socio.get("qualificacao", "")
                    break
                cur = cur.parent
        if not rec["person_name"]:
            for person in jsonld:
                if person.get("email") == email and person.get("name"):
                    rec["person_name"] = person["name"]
                    break
        if rec["person_name"]:
            socio, _sc = _match_socio(rec["person_name"], socios)
            if socio:
                rec["person_name"] = socio.get("nome", rec["person_name"])
                rec["person_role"] = rec["person_role"] or socio.get("qualificacao", "")
        by_email[email] = rec
    emails = list(by_email.values())

    phones: list[dict] = []
    seen_phones: set[tuple[str, str]] = set()
    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "")
        hl = href.lower()
        kind, raw = "", ""
        if "wa.me/" in hl:
            kind, raw = "whatsapp", hl.split("wa.me/", 1)[1].split("?", 1)[0]
        elif "api.whatsapp.com" in hl:
            m = re.search(r"[?&]phone=([+\d]+)", href)
            kind, raw = "whatsapp", (m.group(1) if m else "")
        elif hl.startswith("tel:"):
            kind, raw = "phone", href[4:]
        if kind:
            valor = _norm_phone(unquote(raw))
            if valor and (kind, valor) not in seen_phones:
                seen_phones.add((kind, valor))
                phones.append({"tipo": kind, "valor": valor, "source_url": page_url})

    linkedin: list[dict] = []
    seen_li: set[str] = set()
    for a in soup.find_all("a", href=re.compile(r"linkedin\.com/(in|company)/", re.I)):
        url = str(a.get("href") or "").split("?", 1)[0].strip()
        if not url or url in seen_li:
            continue
        seen_li.add(url)
        socio, _sc = _match_socio(a.get_text(" ", strip=True), socios)
        linkedin.append({"url": url, "person_name": socio.get("nome", "") if socio else "",
                         "source_url": page_url})

    persons = [{"name": p["name"], "role": p.get("role", "")} for p in jsonld if p.get("name")]
    return {"emails": emails, "phones": phones, "linkedin": linkedin, "jsonld_persons": persons}


_EXTRACT_MODEL = "openai/gpt-4o-mini"


async def _llm_chat(messages: list[dict], model: str = _EXTRACT_MODEL) -> str:
    from aios.core.providers import get_provider

    prov = get_provider(model)
    res = await prov.chat(messages, model=model, temperature=0, max_tokens=1500)
    return (res or {}).get("content") or ""


async def _llm_extract_contacts(pages: list[dict], razao: str = "") -> list[dict]:
    """LLM extraction over cleaned page text -> typed contact proposals with
    source_url. Proposals ONLY: callers must run them through the strict
    validators (_site_matches / _apply_phone_validation) before persisting.
    Facts whose source_url was not a fetched page, or whose value fails
    format checks, are dropped."""
    import json as _json

    chunks: list[str] = []
    urls: set[str] = set()
    budget = 30000
    for pg in pages or []:
        txt = ((pg.get("text") or "") or _page_text(pg.get("html", "")))[:6000]
        if not txt.strip():
            continue
        url = pg.get("url", "") or ""
        urls.add(url)
        chunks.append(f"URL: {url}\n{txt}")
        budget -= len(txt)
        if budget <= 0:
            break
    if not chunks:
        return []
    system = (
        "Você extrai contatos públicos de páginas de empresa. Responda SOMENTE JSON: "
        '{"contatos": [{"tipo": "email|phone|whatsapp", "valor": "...", '
        '"person_name": "...", "person_role": "...", "source_url": "<URL da página>"}]}. '
        "Só inclua contatos literalmente presentes no texto; nunca invente. "
        "source_url deve ser exatamente a URL do bloco onde o contato aparece."
    )
    user = (f"Empresa: {razao or '(desconhecida)'}\n\n" + "\n\n".join(chunks))
    try:
        raw = await _llm_chat([{"role": "system", "content": system},
                               {"role": "user", "content": user}])
    except Exception:
        return []
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        return []
    try:
        data = _json.loads(raw[i:j + 1])
    except Exception:
        return []
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for f in data.get("contatos") or []:
        if not isinstance(f, dict):
            continue
        tipo = str(f.get("tipo") or "").strip().lower()
        valor = str(f.get("valor") or "").strip()
        surl = str(f.get("source_url") or "").strip()
        if surl not in urls or not valor:
            continue  # evidence must be a fetched page
        if tipo == "email":
            valor = valor.lower()
            if not _EMAIL_RE.fullmatch(valor):
                continue
        elif tipo in ("phone", "whatsapp"):
            valor = _norm_phone(valor) or ""
            if not valor:
                continue
        else:
            continue
        key = (tipo, valor)
        if key in seen:
            continue
        seen.add(key)
        out.append({"tipo": tipo, "valor": valor,
                    "person_name": str(f.get("person_name") or "").strip()[:200],
                    "person_role": str(f.get("person_role") or "").strip()[:200],
                    "source_url": surl})
    return out


# --- SMTP probing (sync smtplib, run in a thread) ------------------------------

def _smtp_labels(bogus_code, cand_codes: dict[str, int | None]) -> dict[str, str]:
    """Pure matrix: bogus-probe code x candidate RCPT codes -> verified|catchall|dropped|inconclusive."""
    reject = {550, 551, 553}
    labels: dict[str, str] = {}
    for email, code in cand_codes.items():
        if bogus_code is None or code is None:
            labels[email] = "inconclusive"
        elif bogus_code == 250:
            labels[email] = "catchall" if code == 250 else "inconclusive"
        elif bogus_code in reject:
            labels[email] = "verified" if code == 250 else ("dropped" if code in reject else "inconclusive")
        else:  # bogus 4xx/other: server not answering meaningfully
            labels[email] = "inconclusive"
    return labels


def _smtp_probe_sync(domain: str, emails: list[str]) -> dict:
    """Probe candidates on the domain's MX hosts (<=2, fallback: domain itself).

    Returns {"labels": {email: label}, "mx_missing": bool}. Public emails are
    never passed here by the caller.
    """
    import dns.resolver

    hosts: list[str] = []
    mx_missing = False
    try:
        answers = dns.resolver.resolve(domain, "MX", lifetime=4)
        hosts = [str(r.exchange).rstrip(".") for r in sorted(answers, key=lambda r: r.preference)[:2]]
    except dns.resolver.NXDOMAIN:
        mx_missing = True
    except Exception:
        pass  # timeout/no-answer: fall back to the domain host below
    if not hosts:
        hosts = [domain]
    bogus_local = "".join(random.choices(string.ascii_lowercase + string.digits, k=18))
    for host in hosts:
        try:
            with smtplib.SMTP(host, 25, timeout=6) as server:
                try:
                    server.ehlo()
                except Exception:
                    server.helo()
                server.mail(f"verifica@{domain}")
                bogus_code, _ = server.rcpt(f"{bogus_local}@{domain}")
                cand_codes: dict[str, int | None] = {}
                for email in emails:
                    try:
                        code, _ = server.rcpt(email)
                        cand_codes[email] = int(code)
                    except Exception:
                        cand_codes[email] = None
                return {"labels": _smtp_labels(int(bogus_code), cand_codes), "mx_missing": mx_missing}
        except Exception:
            continue
    return {"labels": {e: "inconclusive" for e in emails}, "mx_missing": mx_missing}


async def _smtp_probe(domain: str, emails: list[str]) -> dict:
    return await asyncio.to_thread(_smtp_probe_sync, domain, list(emails))


# --- output mapping -----------------------------------------------------------

def _field(obj, key, default=""):
    if isinstance(obj, dict):
        return obj.get(key, default) or default
    return getattr(obj, key, default) or default


def _company_out(row) -> dict:
    secs = _field(row, "cnaes_secundarios", []) or []
    return {
        "cnpj_raiz": _field(row, "cnpj_raiz"),
        "razao_social": _field(row, "razao_social"),
        "nome_fantasia": _field(row, "nome_fantasia"),
        "cnae_principal": _field(row, "cnae_principal"),
        "cnaes_secundarios": list(secs)[:5] if isinstance(secs, (list, tuple)) else secs,
        "uf": _field(row, "uf"),
        "municipio": _field(row, "municipio"),
        "porte": _field(row, "porte"),
        "situacao": _field(row, "situacao"),
        "website": _field(row, "website"),
        "enriched": getattr(row, "last_crawled_at", None) is not None if row is not None else False,
    }


def _wa_items(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("response", "data", "numbers", "results"):
            v = payload.get(k)
            if isinstance(v, list):
                return v
        if any(k in payload for k in ("exists", "isBusiness", "number", "remoteJid")):
            return [payload]
    return []


def _parse_wa_response(payload, wanted: dict) -> dict:
    """Evolution /chat/whatsappNumbers payload -> {valor_canonico: (exists, is_business|None)}."""
    by_key: dict[str, str] = {}
    for valor in wanted:
        d = _digits(valor)
        by_key[d] = valor
        if len(d) > 11:
            by_key[d[-11:]] = valor
    out: dict[str, tuple[bool, bool | None]] = {}
    for it in _wa_items(payload):
        if not isinstance(it, dict):
            continue
        num = _digits(it.get("number") or it.get("remoteJid") or it.get("jid") or "")
        valor = by_key.get(num) or (by_key.get(num[-11:]) if len(num) > 11 else None)
        if valor is None:
            continue
        exists = it.get("exists", it.get("isExists", it.get("onWhatsApp")))
        if not isinstance(exists, bool):
            continue
        biz = it.get("isBusiness", it.get("is_business", it.get("business")))
        out[valor] = (exists, biz if isinstance(biz, bool) else None)
    return out


def _apply_wa_validation(contatos: list, wa: dict) -> None:
    """Owner rule 2026-12-23: a phone/whatsapp contato counts as valid even
    without a verified site when WhatsApp confirms it (exists + isBusiness).
    The contacto already belongs to this raiz (bound at collection), so the
    number "belongs to the business". Mutates contatos in place."""
    for c in contatos:
        hit = wa.get(c.get("valor", ""))
        if not hit:
            continue
        c["whatsapp"], c["whatsapp_business"] = hit
        if hit[0] is True and hit[1] is True:
            c["validated"] = True


async def _wa_check(db, org_id: str, phones: list[dict], deadline: float) -> dict:
    """WhatsApp existence/business via the caller org's Evolution instance.
    Returns {} when no connection configured or unreachable (caller labels unknown)."""
    wanted: dict[str, str] = {}
    for c in phones or []:
        d = _digits(c.get("valor", ""))
        if len(d) >= 12 and c["valor"] not in wanted and len(wanted) < 10:
            wanted[c["valor"]] = d
    if not wanted or time.monotonic() > deadline - 2:
        return {}
    try:
        from aios.db.models import ChannelConnection

        conn = (
            await db.execute(
                select(ChannelConnection).where(
                    ChannelConnection.org_id == org_id,
                    ChannelConnection.channel_type == "evolution",
                    ChannelConnection.is_active.is_(True),
                )
            )
        ).scalars().first()
    except Exception:
        return {}
    if conn is None:
        return {}
    cfg = getattr(conn, "config", None) or {}
    if not isinstance(cfg, dict):
        return {}
    instance = str(cfg.get("instance") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()
    server_urls = [str(cfg.get("server_url") or "http://evolution:8080").rstrip("/")]
    try:
        from aios.config import settings

        _env_url = str(getattr(settings, "evolution_server_url", "") or "").rstrip("/")
        if _env_url and _env_url not in server_urls:
            server_urls.append(_env_url)
    except Exception:
        pass
    if not instance or not api_key:
        return {}
    # Stale per-connection server_url (short docker alias) may not resolve from
    # the app container while the env URL (full container name) does — retry next.
    for server_url in server_urls:
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                resp = await client.post(
                    f"{server_url}/chat/whatsappNumbers/{instance}",
                    headers={"apikey": api_key, "Content-Type": "application/json"},
                    json={"numbers": list(wanted.values())},
                )
                if resp.status_code not in (200, 201):
                    continue
                parsed = _parse_wa_response(resp.json(), wanted)
                if parsed:
                    return parsed
        except Exception:
            continue
    return {}


def _apply_phone_validation(contatos, pages, razao: str, cnpj14: str = "", municipio: str = "", extra_verified: bool = False) -> bool:
    """Stamp `validated` on phone/whatsapp contatos (in place). Strict rule:
    a number is publishable only when proven to belong to this business —
    published on its verified official site (site passes _site_matches), or a
    Receita number whose DDD+subscriber digits literally appear on that
    verified site. Everything else stays unvalidated (hidden from leads).
    Returns whether the site itself verified."""
    bodies = [p.get("html", "") for p in (pages or []) if p.get("html")]
    site_verified = bool(extra_verified) or any(_site_matches(b, razao, cnpj14, municipio) for b in bodies)
    joined_digits = _digits(" ".join(bodies))
    for c in contatos:
        if c.get("tipo") not in ("phone", "whatsapp"):
            continue
        if c.get("source") == "site":
            c["validated"] = bool(site_verified)
            continue
        if not site_verified:
            c["validated"] = False
            continue
        d = _digits(c.get("valor", ""))
        variants = {d}
        if d.startswith("55") and len(d) > 11:
            variants.add(d[2:])
        c["validated"] = any(v and v in joined_digits for v in variants)
    return site_verified


def _contato_out(c) -> dict:
    confidence = _field(c, "confidence")
    out = {
        "kind": _field(c, "tipo"),
        "value": _field(c, "valor"),
        "person_name": _field(c, "person_name"),
        "person_role": _field(c, "person_role"),
        "confidence": "catchall_risk" if confidence == "catchall" else confidence,
        "source_url": _field(c, "source_url"),
    }
    if _field(c, "pattern"):
        out["pattern"] = _field(c, "pattern")
    wa = c.get("whatsapp") if isinstance(c, dict) else getattr(c, "whatsapp", None)
    biz = c.get("whatsapp_business") if isinstance(c, dict) else getattr(c, "whatsapp_business", None)
    _val = c.get("validated") if isinstance(c, dict) else getattr(c, "validated", None)
    if isinstance(_val, bool):
        out["validated"] = _val
    # Phone confidentiality rule: unvalidated numbers are masked in tool output
    # so downstream agents cannot list/publish them by mistake.
    if out.get("kind") in ("phone", "whatsapp") and _val is not True:
        out["value"] = ""
        out["hidden_unvalidated"] = True
    if isinstance(wa, bool) or isinstance(biz, bool):
        out["whatsapp"] = wa if isinstance(wa, bool) else None
        out["whatsapp_business"] = biz if isinstance(biz, bool) else None
        out["whatsapp_label"] = (
            "business" if wa and biz else "active" if wa else "not_found" if wa is False else "unknown"
        )
    return out


async def _servable(br, db, raiz: str, org_id: str) -> list:
    fn = getattr(br, "servable_contacts", None)
    if fn is not None:
        return await _maybe(fn(db, cnpj_raiz=raiz, org_id=org_id, limit=500))
    # fallback when the contract fn is absent: stored non-catchall rows, org filter in-python
    rows = (await db.execute(
        select(br.BrContato).where(br.BrContato.cnpj_raiz == raiz)
    )).scalars().all()
    suppr = await _load_suppressions(db, org_id)
    return [r for r in rows if (getattr(r, "confidence", "") or "") != "catchall" and not _suppressed(
        suppr, email=(getattr(r, "valor", "") if getattr(r, "tipo", "") == "email" else ""),
        phone=(getattr(r, "valor", "") if getattr(r, "tipo", "") in ("phone", "whatsapp") else ""),
        domain=getattr(r, "domain", "") or "", raiz=raiz)]


def _patterns_from_contatos(rows) -> dict[str, list[dict]]:
    grouped: dict[str, dict[str, set[str]]] = {}
    for c in rows:
        domain, pattern = _field(c, "domain"), _field(c, "pattern")
        if domain and pattern:
            grouped.setdefault(domain, {}).setdefault(pattern, set()).add(_field(c, "valor"))
    return {d: [{"pattern": p, "count": len(v)} for p, v in slot.items()] for d, slot in grouped.items()}


async def _record(br, db, raiz: str, contatos: list[dict], website, ok: bool, now: datetime) -> None:
    fn = getattr(br, "record_crawl_result", None)
    if fn is not None:
        await _maybe(fn(db, raiz, contatos=contatos, website=website, ok=ok, now=now))
        return
    # fallback: plain insert (no upsert/upgrade semantics) when contract fn absent
    empresa = await db.get(br.BrEmpresa, raiz)
    if empresa is not None:
        if website:
            empresa.website = website
        if ok:
            empresa.last_crawled_at = now
    for c in contatos:
        db.add(br.BrContato(cnpj_raiz=raiz, **{k: v for k, v in c.items() if hasattr(br.BrContato, k)}))
    await db.flush()


async def _touch(br, db, raiz: str) -> None:
    fn = getattr(br, "touch_demand", None)
    if fn is not None:
        try:
            await _maybe(fn(db, raiz))
        except Exception:
            logger.debug("touch_demand failed for %s", raiz, exc_info=True)


async def _socios(db, br, raiz: str) -> list:
    return (await db.execute(
        select(br.BrEmpresaPessoa).where(br.BrEmpresaPessoa.cnpj_raiz == raiz)
    )).scalars().all()


def _socio_out(p) -> dict:
    return {"nome": _field(p, "nome"), "qualificacao": _field(p, "qualificacao")}


def _is_recent(dt, days: int) -> bool:
    if dt is None:
        return False
    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt >= _now() - timedelta(days=days)


async def _cached_enrich_result(br, db, empresa, raiz: str, org_id: str, warnings: list[str]) -> dict:
    servable = await _servable(br, db, raiz, org_id)
    rows = await _socios(db, br, raiz)
    if not rows:
        # Import-seeded companies have contatos but no QSA rows (socios load
        # lazily). Backfill socios from BrasilAPI once, then serve cached.
        try:
            norm = await _fetch_receita(_cnpj_matriz(raiz))
            for s in norm.get("socios") or []:
                kwargs = {k: v for k, v in s.items() if hasattr(br.BrEmpresaPessoa, k)}
                kwargs["cnpj_raiz"] = raiz
                db.add(br.BrEmpresaPessoa(**kwargs))
            await db.commit()
            rows = await _socios(db, br, raiz)
        except Exception:
            await db.rollback()
            rows = []
    try:
        await db.refresh(empresa)
    except Exception:
        pass
    return {
        "ok": True,
        "cached": True,
        "company": _company_out(empresa),
        "socios": [_socio_out(p) for p in rows],
        "contacts": [_contato_out(c) for c in servable],
        "domain_patterns": _patterns_from_contatos(servable),
        "crawl": {"status": "cached", "pages_fetched": 0, "pages_skipped_robots": 0},
        "warnings": list(dict.fromkeys(warnings)),
    }


def _canonical(br, tipo: str, valor: str) -> str:
    fn = getattr(br, "canonical_contact", None)
    if fn is not None:
        try:
            return fn(tipo, valor)
        except Exception:
            pass
    return valor.lower() if tipo == "email" else _digits(valor)


# --- br_search ----------------------------------------------------------------

class BrSearchInput(BaseModel):
    area: str = Field(default="", description="Área/preset do CNAE_PRESETS (ex.: clínicas, laboratórios)")
    cnae: list[str] = Field(default=[], description="Códigos/prefixos CNAE com 2, 3, 5 ou 7 dígitos")
    uf: str = Field(default="", description="UF com 2 letras (ex.: SP)")
    municipio: str = Field(default="", description="Trecho do nome do município")
    porte: str = Field(default="", description="ME, EPP ou DEMAIS (ou nome completo do porte)")
    situacao: str = Field(default="ativa", description="ativa, todas ou a situação específica (ex.: baixada)")
    include_secondary_cnae: bool = Field(default=False, description="Incluir match nos CNAEs secundários (mais lento)")
    limit: int = Field(default=20, ge=1, le=100, description="Máximo de empresas retornadas")


class BrSearchTool(BaseTool):
    name = "br_search"
    description = (
        "Busca empresas BR matriz (ativa) por setor/CNAE + UF/município/porte. "
        "Retorna shortlist p/ escolher quais enriquecer."
    )
    input_model = BrSearchInput

    async def run(
        self,
        area: str = "",
        cnae: list[str] | None = None,
        uf: str = "",
        municipio: str = "",
        porte: str = "",
        situacao: str = "ativa",
        include_secondary_cnae: bool = False,
        limit: int = 20,
    ) -> dict:
        org_id = _org(self)
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        br = _br_module()
        if br is None:
            return {"ok": False, "error": "base de empresas BR indisponível"}
        presets = getattr(br, "CNAE_PRESETS", {}) or {}
        area = (area or "").strip()
        cnae = list(cnae or [])
        if not area and not cnae:
            return {"ok": False, "error": "informe area OU cnae"}
        prefixes: list[str] = []
        if area:
            key = next((k for k in presets if k == area), None)
            if key is None:
                key = next((k for k in presets if k.strip().lower() == area.lower()), None)
            if key is None:
                return {"ok": False, "error": f"área desconhecida: {area}. Áreas válidas: {', '.join(sorted(presets))}"}
            for code in presets[key] or ():
                d = _norm_cnae(code)
                if d:
                    prefixes.append(d)
        for raw in cnae:
            d = _norm_cnae(raw)
            if d is None:
                return {"ok": False, "error": f"cnae inválido: {raw!r} (use 2, 3, 5 ou 7 dígitos, ex.: 4120 ou 4120-4/00)"}
            prefixes.append(d)
        prefixes = list(dict.fromkeys(prefixes))
        uf_u = (uf or "").strip().upper()
        if uf_u and (len(uf_u) != 2 or not uf_u.isalpha()):
            return {"ok": False, "error": f"uf inválida: {uf!r} (use 2 letras, ex.: SP)"}
        porte_u = (porte or "").strip().upper()
        porte_mapped = ""
        if porte_u:
            porte_mapped = _PORTE_MAP.get(porte_u, "")
            if not porte_mapped:
                return {"ok": False, "error": f"porte inválido: {porte!r} (use ME, EPP ou DEMAIS)"}
        sit = (situacao or "ativa").strip().lower()
        limit = max(1, min(100, int(limit or 20)))

        from aios.db.engine import async_session

        async with async_session() as db:
            suppr = await _load_suppressions(db, org_id)
            BrEmpresa = br.BrEmpresa
            # CNAE stored formatted ("4120-4/00"): strip punctuation in SQL for digit-prefix match.
            dig = func.replace(func.replace(func.replace(
                func.replace(BrEmpresa.cnae_principal, "-", ""), "/", ""), ".", ""), " ", "")
            conds = [dig.like(f"{p}%") for p in prefixes]
            stmt = select(BrEmpresa)
            if sit == "ativa":
                stmt = stmt.where(BrEmpresa.is_active.is_(True))
            elif sit != "todas":
                stmt = stmt.where(func.upper(BrEmpresa.situacao) == sit.upper())
            if uf_u:
                stmt = stmt.where(func.upper(BrEmpresa.uf) == uf_u)
            _muni_q = _norm_name(municipio) if (municipio or "").strip() else ""
            if _muni_q:
                stmt = stmt.where(func.upper(BrEmpresa.municipio).like(f"{_muni_q.split()[0].upper()}%"))
            if porte_mapped:
                stmt = stmt.where(BrEmpresa.porte == porte_mapped)
            if suppr["cnpj"]:
                stmt = stmt.where(BrEmpresa.cnpj_raiz.notin_(sorted(suppr["cnpj"])))
            _ei_codes = getattr(br, "EI_NATUREZA_CODES", ("2135", "2143"))
            stmt = stmt.where(or_(BrEmpresa.natureza_juridica.is_(None),
                                   BrEmpresa.natureza_juridica.notin_(tuple(_ei_codes))))
            stmt = stmt.order_by(BrEmpresa.capital_social_cents.desc(), BrEmpresa.razao_social)
            if include_secondary_cnae or _muni_q:
                # Python-side filters (secondary CNAE, accent-folded municipio):
                # fetch a wider candidate set by the SQL filters, then narrow.
                _fetch_stmt = stmt if _muni_q else stmt
                if _muni_q and conds and not include_secondary_cnae:
                    _fetch_stmt = stmt.where(or_(*conds))
                rows = (await db.execute(_fetch_stmt.limit(2000))).scalars().all()
                if include_secondary_cnae:

                    def _sec_match(r) -> bool:
                        vals = [getattr(r, "cnae_principal", "") or ""]
                        secs = getattr(r, "cnaes_secundarios", None) or []
                        if isinstance(secs, (list, tuple)):
                            vals.extend(str(s) for s in secs)
                        return any(_digits(v).startswith(p) for v in vals for p in prefixes)

                    rows = [r for r in rows if _sec_match(r)]
                if _muni_q:
                    def _mmatch(_r):
                        _sm = _norm_name(getattr(_r, "municipio", "") or "")
                        return _sm == _muni_q or _sm.startswith(_muni_q + " ")

                    rows = [r for r in rows if _mmatch(r)]
                truncated = len(rows) > limit
            else:
                if conds:
                    stmt = stmt.where(or_(*conds))
                rows = (await db.execute(stmt.limit(limit * 4 + 1))).scalars().all()
                truncated = len(rows) > limit
            _is_ei = getattr(br, "is_ei_empresa", None)
            if _is_ei:
                rows = [r for r in rows if not _is_ei(r)]
            rows = [r for r in rows if not _suppressed(
                suppr, domain=_site_domain(getattr(r, "website", "") or ""))]
            _is_spe2 = getattr(br, "is_spe_shell", None)
            if _is_spe2:
                # Similar names: operating company first, SPE vehicle last.
                rows.sort(key=lambda r: (_is_spe2(getattr(r, "razao_social", "") or ""),
                                         -(int(getattr(r, "capital_social_cents", 0) or 0))))
            truncated = len(rows) > limit
            rows = rows[:limit]
            raizs = [r.cnpj_raiz for r in rows]
            enriched: set[str] = {r.cnpj_raiz for r in rows if getattr(r, "last_crawled_at", None) is not None}
            if raizs:
                have = (await db.execute(
                    select(br.BrContato.cnpj_raiz).where(br.BrContato.cnpj_raiz.in_(raizs)).distinct()
                )).scalars().all()
                enriched.update(have)
            companies = []
            for r in rows:
                out = _company_out(r)
                out["enriched"] = r.cnpj_raiz in enriched
                out["cnaes_secundarios"] = out["cnaes_secundarios"][:5]
                companies.append(out)
        out = {"ok": True, "count": len(companies), "truncated": truncated, "companies": companies}
        if not companies:
            out["warnings"] = ["index_empty_or_no_match: use web_search fallback e http_get nos sites"]
        return out


# --- br_enrich ----------------------------------------------------------------

class BrEnrichInput(BaseModel):
    cnpj: str = Field(description="CNPJ completo (14 dígitos) ou raiz de 8 dígitos, com ou sem máscara")
    force: bool = Field(default=False, description="Ignora o cache de 90 dias e refaz Receita + site")
    website: str = Field(default="", description="Site oficial descoberto via web_search p/ crawlar (persiste na base compartilhada)")
    max_pages: int = Field(default=8, description="Páginas do site a crawlar (1-60; default 8)")


class BrEnrichTool(BaseTool):
    name = "br_enrich"
    description = (
        "Enriquece 1 empresa BR: sócios Receita + contatos públicos do site "
        "(email/fone/LinkedIn), confidence+source_url. Cache global compartilhado. ~20s."
    )
    input_model = BrEnrichInput

    async def run(self, cnpj: str, force: bool = False, website: str = "", max_pages: int = 8) -> dict:
        org_id = _org(self)
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        br = _br_module()
        if br is None:
            return {"ok": False, "error": "base de empresas BR indisponível"}
        digits = _digits(cnpj)
        if len(digits) == 8:
            # Every root has a matriz branch 0001: derive its full CNPJ (check digits) for fetching.
            raiz, cnpj14 = digits, _cnpj_matriz(digits)
        elif len(digits) == 14:
            raiz, cnpj14 = digits[:8], digits
        else:
            return {"ok": False, "error": "cnpj inválido (use 8 dígitos da raiz ou CNPJ completo de 14 dígitos)"}
        website = (website or "").strip()
        deadline = time.monotonic() + 25

        from aios.db.engine import async_session

        async with async_session() as db:
            empresa = await db.get(br.BrEmpresa, raiz)
            fresh = (
                empresa is not None
                and not force
                and not website
                and _is_recent(getattr(empresa, "last_crawled_at", None), _CACHE_DAYS)
                and bool((getattr(empresa, "razao_social", "") or "").strip())
            )
            if fresh:
                await _touch(br, db, raiz)
                await db.commit()
                return await _cached_enrich_result(br, db, empresa, raiz, org_id, [])
            if not cnpj14:
                if empresa is not None and (getattr(empresa, "razao_social", "") or "").strip():
                    await _touch(br, db, raiz)
                    await db.commit()
                    return await _cached_enrich_result(
                        br, db, empresa, raiz, org_id, ["receita_stale_cache"])
                return {"ok": False, "error": "informe CNPJ completo (14 dígitos) p/ primeira consulta"}
            if _suppressed(await _load_suppressions(db, org_id), raiz=raiz):
                return {"ok": False, "error": "empresa suprimida nesta organização"}

            warnings: list[str] = []
            try:
                norm = await _fetch_receita(cnpj14)
            except ReceitaNotFound:
                return {"ok": False, "error": "cnpj não encontrado na Receita"}
            except ReceitaUnavailable as e:
                if empresa is not None and (getattr(empresa, "razao_social", "") or "").strip():
                    await _touch(br, db, raiz)
                    await db.commit()
                    return await _cached_enrich_result(
                        br, db, empresa, raiz, org_id, ["receita_stale_cache"])
                return {"ok": False, "error": f"receita indisponível (status {e.status})"}

            # persist empresa (contract fields only) + socios (delete+insert)
            _cached_email = str(getattr(empresa, "email_receita", "") or "") if empresa is not None else ""
            if empresa is None:
                empresa = br.BrEmpresa(cnpj_raiz=raiz)
                db.add(empresa)
            for k, v in norm.items():
                if k.startswith("_") or k == "socios":
                    continue
                if hasattr(br.BrEmpresa, k):
                    setattr(empresa, k, v)
            if website:
                empresa.website = website[:500]
            old_socios = (await db.execute(
                select(br.BrEmpresaPessoa).where(br.BrEmpresaPessoa.cnpj_raiz == raiz)
            )).scalars().all()
            for old in old_socios:
                await db.delete(old)
            await db.flush()  # flush deletes before re-insert (unique cnpj_raiz+nome_norm+qualificacao)
            socio_rows = []
            for s in norm["socios"]:
                kwargs = {k: v for k, v in s.items() if hasattr(br.BrEmpresaPessoa, k)}
                kwargs["cnpj_raiz"] = raiz
                row = br.BrEmpresaPessoa(**kwargs)
                db.add(row)
                socio_rows.append(row)
            await db.flush()
            await db.commit()
            await db.refresh(empresa)
            for row in socio_rows:
                await db.refresh(row)
            pessoa_id_by_norm = {
                _norm_name(getattr(r, "nome", "")): getattr(r, "id", None) for r in socio_rows
            }
            socios_list = norm["socios"]
            suppr = await _load_suppressions(db, org_id)
            now = _now()
            brasilapi_url = f"https://brasilapi.com.br/api/cnpj/v1/{cnpj14}"
            contatos: list[dict] = []

            def _add(tipo, valor, source, source_url, confidence="public_found",
                     pattern="", person_name="", person_role="", pessoa_id=None,
                     whatsapp=None, whatsapp_business=None):
                valor_c = _canonical(br, tipo, valor)
                if not valor_c:
                    return
                contatos.append({
                    "tipo": tipo, "valor": valor_c, "source": source, "source_url": source_url,
                    "confidence": confidence, "pattern": pattern or "",
                    "person_name": person_name or "", "person_role": person_role or "",
                    "domain": _domain_of(valor_c) if tipo == "email" else "",
                    "pessoa_id": pessoa_id,
                    "whatsapp": whatsapp if isinstance(whatsapp, bool) else None,
                    "whatsapp_business": whatsapp_business if isinstance(whatsapp_business, bool) else None,
                })

            if norm.get("email_receita"):
                _add("email", norm["email_receita"], "receita", brasilapi_url)
            for ph in norm.get("_phones") or []:
                _add("phone", ph, "receita", brasilapi_url)

            website = (getattr(empresa, "website", "") or "").strip()
            _parent_verified = False
            if not website and time.monotonic() < deadline - 8:
                # BrasilAPI often returns email="" even when the cadastral
                # email is already in our base — discovery must still try
                # its domain (parent-brand sites for SPEs live there).
                _disc_email = str(norm.get("email_receita") or _cached_email or "")
                if not _disc_email or not _usable_email_domain(_disc_email):
                    _rows = (
                        await db.execute(
                            select(br.BrContato).where(
                                br.BrContato.cnpj_raiz == raiz,
                                br.BrContato.tipo == "email",
                                br.BrContato.source == "receita",
                                br.BrContato.status == "active",
                            )
                        )
                    ).scalars().all()
                    _picked = _pick_disc_email([getattr(r, "valor", "") for r in _rows])
                    if _picked:
                        _disc_email = _picked
                _found_page = await _discover_website_page(
                    str(norm.get("razao_social") or getattr(empresa, "razao_social", "") or ""),
                    cnpj14, _disc_email, deadline,
                    str(norm.get("municipio") or getattr(empresa, "municipio", "") or ""),
                    phones=list(norm.get("_phones") or []),
                )
                _found = (_found_page or {}).get("url") or ""
                if _found_page and (_found_page.get("phone_match") or _found_page.get("domain_match")):
                    _parent_verified = True
                if _found:
                    website = _found
                    empresa.website = _found[:500]
                    await db.commit()
            crawl = {"status": "no_site", "website": website, "pages": [],
                     "pages_fetched": 0, "pages_skipped_robots": 0}
            if website:
                crawl = await _crawl_site(website, deadline, max_pages=max_pages)
            crawl_status = crawl.get("status") or "no_site"
            if crawl_status != "ok":
                warnings.append(crawl_status if crawl_status in
                                ("no_site", "site_unreachable", "robots_blocked") else "site_unreachable")

            public_emails: list[dict] = []
            public_phones: list[dict] = []
            linkedin_found: list[dict] = []
            jsonld_persons: list[dict] = []
            for page in crawl.get("pages") or []:
                ext = _extract_page(page.get("url", ""), page.get("html", ""), socios_list)
                public_emails.extend(ext["emails"])
                public_phones.extend(ext["phones"])
                linkedin_found.extend(ext["linkedin"])
                jsonld_persons.extend(ext["jsonld_persons"])
            if crawl_status == "ok" and not public_emails:
                warnings.append("no_public_email")
            # LLM extract fallback (prospectcrawl): only when deterministic
            # extraction found nothing on a fetched site. Facts are proposals
            # — they join the same _add/_apply_phone_validation pipeline.
            if crawl_status == "ok" and not public_emails and not public_phones:
                try:
                    _facts = await _llm_extract_contacts(
                        crawl.get("pages") or [],
                        str(norm.get("razao_social") or getattr(empresa, "razao_social", "") or ""))
                except Exception:
                    _facts = []
                for _f in _facts:
                    if _f["tipo"] == "email":
                        public_emails.append({"email": _f["valor"], "person_name": _f.get("person_name", ""),
                                              "person_role": _f.get("person_role", ""), "source_url": _f["source_url"]})
                    else:
                        public_phones.append({"tipo": _f["tipo"], "valor": _f["valor"], "source_url": _f["source_url"]})

            for rec in public_emails:
                socio, _sc = _match_socio(rec.get("person_name", ""), socios_list) if rec.get("person_name") else (None, 0.0)
                _add("email", rec["email"], "site", rec.get("source_url", ""),
                     person_name=rec.get("person_name", ""), person_role=rec.get("person_role", ""),
                     pessoa_id=pessoa_id_by_norm.get(_norm_name(socio["nome"])) if socio else None)
            for ph in public_phones:
                _add(ph["tipo"], ph["valor"], "site", ph.get("source_url", ""),
                     whatsapp=True if ph.get("tipo") == "whatsapp" else None)

            # pattern learning from socio<->email pairs (incl. JSON-LD identities)
            pairs = [{"person_name": r["person_name"], "email": r["email"]}
                     for r in public_emails if r.get("person_name")]
            learned = _learn_patterns(pairs)
            site_domain = _site_domain(crawl.get("website") or website)
            matched_norms = {_norm_name(r["person_name"]) for r in public_emails if r.get("person_name")}
            unmatched = [s for s in socios_list
                         if _norm_name(s.get("nome", "")) not in matched_norms
                         and all(_name_score(s.get("nome", ""), p.get("name", "")) < 0.8
                                 for p in jsonld_persons)]
            domain_patterns = learned
            candidates: list[dict] = []
            learned_site = learned.get(site_domain) or []
            if learned_site and site_domain and unmatched:
                pattern = learned_site[0]["pattern"]
                for s in unmatched[:8]:
                    local = _apply_pattern(s.get("nome", ""), pattern)
                    if not local:
                        continue
                    cand_email = f"{local}@{site_domain}"
                    if _suppressed(suppr, email=cand_email, raiz=raiz):
                        continue  # suppression point (a): never probe suppressed candidates
                    candidates.append({"email": cand_email, "person_name": s.get("nome", ""),
                                       "person_role": s.get("qualificacao", ""), "pattern": pattern})
            if crawl_status == "ok" and unmatched and not learned_site:
                warnings.append("no_pattern_learned")

            catchall_return: list[dict] = []
            if candidates and time.monotonic() < deadline - 3:
                probe = await _smtp_probe(site_domain, [c["email"] for c in candidates])
                if probe.get("mx_missing"):
                    warnings.append("mx_missing")
                labels = probe.get("labels") or {}
                for cand in candidates:
                    label = labels.get(cand["email"], "inconclusive")
                    pid = pessoa_id_by_norm.get(_norm_name(cand["person_name"]))
                    if label == "verified":
                        _add("email", cand["email"], "pattern_inferred",
                             crawl.get("website") or website, confidence="inferred_verified",
                             pattern=cand["pattern"], person_name=cand["person_name"],
                             person_role=cand["person_role"], pessoa_id=pid)
                    elif label in ("catchall", "inconclusive"):
                        _add("email", cand["email"], "pattern_inferred",
                             crawl.get("website") or website, confidence="catchall",
                             pattern=cand["pattern"], person_name=cand["person_name"],
                             person_role=cand["person_role"], pessoa_id=pid)
                        catchall_return.append({
                            "kind": "email", "value": _canonical(br, "email", cand["email"]),
                            "person_name": cand["person_name"], "person_role": cand["person_role"],
                            "confidence": "catchall_risk",
                            "source_url": crawl.get("website") or website,
                            "pattern": cand["pattern"],
                        })
                        if label == "inconclusive":
                            warnings.append("smtp_inconclusive")
                    # dropped: excluded everywhere

            # dedupe before record: public > inferred > catchall wins per (tipo, valor)
            rank = {"public_found": 3, "inferred_verified": 2, "catchall": 1}
            deduped: dict[tuple[str, str], dict] = {}
            for c in contatos:
                key = (c["tipo"], c["valor"])
                cur = deduped.get(key)
                if cur is None or rank.get(c["confidence"], 0) > rank.get(cur["confidence"], 0):
                    deduped[key] = c
            _site_ok = _apply_phone_validation(
                list(deduped.values()), crawl.get("pages") or [],
                str(norm.get("razao_social") or getattr(empresa, "razao_social", "") or ""), cnpj14,
                str(norm.get("municipio") or getattr(empresa, "municipio", "") or ""),
                extra_verified=_parent_verified,
            )
            if not _site_ok and any(c["tipo"] in ("phone", "whatsapp") for c in deduped.values()):
                warnings.append("site_unverified_phones_hidden")
            # WhatsApp verification via caller org's Evolution (batched, <=10 numbers).
            _phone_contatos = [c for c in deduped.values() if c["tipo"] in ("phone", "whatsapp")]
            if _phone_contatos:
                _wa = await _wa_check(db, org_id, _phone_contatos, deadline)
                _apply_wa_validation(_phone_contatos, _wa)
                if not _wa:
                    warnings.append("whatsapp_unverified")
            crawl_ok = crawl_status in ("ok", "no_site")
            final_website = crawl.get("website") or website or None
            await _record(br, db, raiz, list(deduped.values()),
                          website=final_website, ok=crawl_ok, now=now)
            await _touch(br, db, raiz)
            await db.commit()
            await db.refresh(empresa)

            servable = await _servable(br, db, raiz, org_id)
            out_contacts = [_contato_out(c) for c in servable]
            if not crawl_ok:
                # record_crawl_result(ok=False) only schedules the retry — it does
                # not store contatos. Receita contacts are still public intel:
                # surface them in this run's output (empresa cols already persisted).
                for c in deduped.values():
                    if c["source"] == "receita":
                        out_contacts.append(_contato_out(c))
            seen_vals = {(c.get("kind"), c.get("value")) for c in out_contacts}
            for c in catchall_return:
                if ("email", c["value"]) not in seen_vals:
                    out_contacts.append(c)
            for li in linkedin_found:
                out_contacts.append({
                    "kind": "linkedin", "value": li["url"],
                    "person_name": li.get("person_name", ""), "person_role": "",
                    "confidence": "public_found", "source_url": li.get("source_url", ""),
                })
            if not domain_patterns:
                domain_patterns = _patterns_from_contatos(servable)
            rows = await _socios(db, br, raiz)
            return {
                "ok": True,
                "cached": False,
                "company": _company_out(empresa),
                "socios": [_socio_out(p) for p in rows],
                "contacts": out_contacts,
                "domain_patterns": domain_patterns,
                "crawl": {"status": crawl_status,
                          "pages_fetched": crawl.get("pages_fetched", 0),
                          "pages_skipped_robots": crawl.get("pages_skipped_robots", 0)},
                "site_verified": bool(_site_ok),
                "warnings": list(dict.fromkeys(warnings)),
            }


class WebExtractInput(BaseModel):
    urls: list[str] = Field(description="1-5 URLs públicas p/ extrair contatos (páginas já públicas)")
    razao: str = Field(default="", description="Razão social da empresa (contexto p/ casar pessoas)")


class WebExtractTool(BaseTool):
    name = "web_extract"
    description = (
        "ProspectCrawl extract: busca páginas, limpa o texto e extrai contatos tipados "
        "(email/fone/WhatsApp/pessoas) via LLM, com source_url por fato. São PROPOSTAS — "
        "persista via br_enrich(website=...) p/ validar na base. ~15s."
    )
    input_model = WebExtractInput

    async def run(self, urls: list[str] | None = None, razao: str = "") -> dict:
        targets = [u.strip() for u in (urls or []) if (u or "").strip()][:5]
        if not targets:
            return {"ok": False, "error": "informe ao menos 1 URL"}
        pages: list[dict] = []
        async with httpx.AsyncClient(headers={"User-Agent": _UA}, follow_redirects=False) as client:
            for u in targets:
                url = u if "://" in u else "https://" + u
                got = await _get(client, url)
                if got.get("status") != 200:
                    continue
                body = got.get("body") or ""
                pages.append({"url": got.get("url") or url, "html": body, "text": _page_text(body)})
        if not pages:
            return {"ok": False, "error": "nenhuma URL acessível (status != 200)"}
        facts = await _llm_extract_contacts(pages, razao or "")
        return {"ok": True, "facts": facts,
                "pages": [{"url": pg["url"], "chars": len(pg.get("text") or "")} for pg in pages]}


TOOL_REGISTRY["br_search"] = {"code_reference": "aios.tools.br_enrich.BrSearchTool"}
TOOL_REGISTRY["br_enrich"] = {"code_reference": "aios.tools.br_enrich.BrEnrichTool"}
TOOL_REGISTRY["web_extract"] = {"code_reference": "aios.tools.br_enrich.WebExtractTool"}