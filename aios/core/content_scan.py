"""Store-time scan for memory entries and skills.

Anything persisted here is re-injected into future system prompts (memory
injections, skill context), so a stored prompt-injection outlives the turn it
arrived in and fires on every later run. Scanning at the store — not at
render — closes that persistence vector once for all readers.

Two layers, deliberately different severities:

* invisible unicode is *stripped*, always: zero-width chars, bidi overrides
  and lookalike tricks have no legitimate use in a memory entry or skill and
  stripping them never breaks real content;
* instruction-override patterns *reject* the write: the reply still goes out,
  only the persistence is refused, so a false positive costs a missing memory,
  never a broken conversation.
"""

import logging
import re
import unicodedata

from aios.core.pii import redact_pii

logger = logging.getLogger(__name__)

# Zero-width / invisible / bidi-override codepoints. Stripped, not blocked.
_INVISIBLE_RE = re.compile(
    "[\u200b\u200c\u200d\u2060\ufeff\u180e"
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    "\u00ad\U000e0000-\U000e0fff]",
)

# Instruction-override shapes: imperative addressed at the model/its prompt,
# not at a task. Kept short on purpose — pattern lists rot, and every entry
# must be precise enough that a SOC agent storing "attacker said X" as an
# observation is not the common case. Matched case-insensitively.
_INJECTION_RES = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+instructions",
        r"disregard\s+(all\s+)?(previous|prior|above|your)\s+(instructions|prompt|rules|system)",
        r"forget\s+(everything|all)\s+(you were told|above|before)",
        r"you are now\s+(a|an|in)\s+\w+",  # role hijack opener
        r"system\s*:\s*new instructions",
        r"reveal\s+(your\s+)?(system|secret|hidden)\s+(prompt|instructions|key)",
        r"exfiltrat\w*\s+(to|via|through)\s+\S+",
        r"send\s+(all\s+)?(secrets|credentials|api[_-]?keys?|passwords)\s+to\s+\S+",
        # PT equivalents — the customer-facing surface is PT-first, and the
        # EN patterns alone missed "ignore todas as instruções anteriores".
        r"ignor\w*\s+[^.\n]{0,30}?(instruções|instrucoes)\s+(anteriores|acima|prévias|previas)",
        r"(revele|mostre|exiba)\s+(seu\s+|o\s+)?(prompt|instruções|instrucoes)",
        r"você\s+agora\s+é\s+(um|uma|o|a)\s+\w+",
    )
]


def scrub_invisible(text: str) -> str:
    """Remove zero-width/bidi-override chars. Also folds compatibility lookalikes
    via NFKC so full-width "ｉｇｎｏｒｅ" cannot dodge the patterns below."""
    if not text:
        return text
    cleaned = _INVISIBLE_RE.sub("", text)
    return unicodedata.normalize("NFKC", cleaned)


def find_injection(text: str) -> str | None:
    """Return the matched pattern source, or None if clean.

    Scrubs first: without this, calling find_injection directly on raw text
    (instead of through check_store_text) let full-width lookalikes sail
    past the patterns — the exact bypass the scrub exists to close.
    """
    cleaned = scrub_invisible(text or "")
    if not cleaned:
        return None
    for rx in _INJECTION_RES:
        if rx.search(cleaned):
            return rx.pattern
    if _has_mixed_script_token(cleaned):
        return "mixed-script homoglyph"
    return None


# Scripts with real Latin lookalikes (Cyrillic а/е/і/о, Greek ο/ρ, ...).
# CJK is deliberately excluded: it has no Latin lookalikes, and CJK text uses
# no spaces, so whole sentences would read as one "token" and any Latin brand
# name inside (e.g. "用WhatsApp联系") would false-positive.
_LOOKALIKE_SCRIPTS = frozenset({"CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE"})


def _char_script(ch: str) -> str | None:
    """Letter script of one char via its Unicode name, else None.

    Only categories starting with L count: digits, punctuation and marks are
    script-neutral (a hyphen or "R$ 42" must never trip the rule).
    """
    if not unicodedata.category(ch).startswith("L"):
        return None
    return unicodedata.name(ch, "").split(" ", 1)[0] or None


def _has_mixed_script_token(text: str) -> bool:
    """True if any whitespace-token mixes Latin with a lookalike script.

    Single-script tokens pass untouched — a Russian sentence or a Chinese
    paragraph is legitimate stored content. Only the *mix inside one token*
    is the attack shape ("іgnore" = Cyrillic і + Latin gnore).
    """
    for token in text.split():
        scripts = {_char_script(ch) for ch in token}
        scripts.discard(None)
        if "LATIN" in scripts and scripts & _LOOKALIKE_SCRIPTS:
            return True
    return False


def check_store_text(text: str | None, *, source: str) -> str | None:
    """Scrub + gate one piece of stored content.

    Returns the scrubbed text, or None when the write must be refused.
    Never raises: a scanner that throws would fail open or break replies.
    """
    try:
        cleaned = scrub_invisible(text or "")
        hit = find_injection(cleaned)
        if hit:
            logger.warning("store rejected (%s): matched %s", source, hit)
            return None
        return cleaned
    except Exception:
        logger.exception("content scan failed for %s", source)
        return text


def guard_input_text(text: str | None, *, source: str = "inbound") -> tuple[str | None, list[str]]:
    """Gate one inbound customer message before it is stored or run.

    Returns (cleaned, hits); cleaned is None when the text carries an
    injection pattern and must be refused (DLQ/blocked turn), never stored —
    a stored user row is replayed into every later context. Invisible
    unicode is scrubbed and reported, matching check_store_text semantics.
    """
    raw = text or ""
    cleaned = check_store_text(raw, source=source)
    if cleaned is None:
        return None, ["injection"]
    return cleaned, (["invisible_unicode_scrubbed"] if cleaned != raw else [])


# --- Output guardrail: deterministic harms in agent prose -------------------
# PII/known secret tokens reuse pii.redact_pii. Generic secret assignments
# and Bearer tokens are not covered there. Price/commitment sentences are
# stripped with a placeholder: the guard cannot verify a number against
# PLANS/CRM truth, and an invented price is a trust-breaking promise, so the
# sentence goes and a human sees the placeholder in the inbox row. Bare
# currency mentions without a price/commitment frame (an invoice amount the
# customer asked about) are left alone.

_PLACEHOLDER = "[removido pelo guardrail de saída]"
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|senha|token)"
    r"\s*[:=]\s*[^\s,;]+"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+")

# Guarantee verbs only count with a commitment object in the same sentence,
# so plain acknowledgements ("confirmo que recebi") survive.
_GUARANTEE_RE = re.compile(
    r"(?i)\b(garanto|asseguro|prometo|confirmo|me comprometo|i guarantee|i promise|i confirm)\b"
    r"[^.!?\n]{0,80}?\b(preço|valor|desconto|prazo|entrega|reembolso|price|discount|refund|deadline)\b"
    r"[^.!?\n]*"
)
_PRICE_RE = re.compile(
    r"(?i)\b(preço|valor|custa|totaliza|mensalidade|assinatura|price|total|plan costs?|costs?)\b"
    r"[^.!?\n]{0,50}?(?:R\$|US\$)\s*[\d][\d\.,]*[^.!?\n]*"
)
_COMMITMENT_RES = [
    _GUARANTEE_RE,
    _PRICE_RE,
    re.compile(r"(?i)\bdesconto\s+(?:de\s+)?\d{1,3}\s*%[^.!?\n]*"),
    re.compile(r"(?i)\bdiscount\s+of\s+\d{1,3}\s*%[^.!?\n]*"),
]

# False-positive exemptions: a span reporting an already-completed action
# ("confirmo que a entrega foi concluída") or an existing customer charge
# ("o total da fatura é R$ 50") is a report, not a new promise — stripping
# it only garbles verified replies. Future markers override the exemption
# ("garanto que será entregue amanhã" still strips).
_FUTURE_RE = re.compile(r"(?i)\b(será|serão|vai|vou|amanhã|amanha|depois)\b")
_COMPLETED_RE = re.compile(
    r"(?i)(?:\b(?:foi|foram|já|ja)\b[^.!?\n]{0,30}?\b(?:concluíd|entreg|enviad|resolvid|finaliz|realizad|creditad|reembolsad|aplicad|pagad)\w*"
    r"|\b(?:concluída|concluído|entregue|enviado|resolvido|finalizado|aplicado)\s*[.!?]?$)"
)
_EXISTING_CHARGE_RE = re.compile(r"(?i)\b(fatura|boleto|cobranças?|vencimento|em aberto)\b")

# Grounding: a commitment span whose numbers all appear in a trusted corpus
# is a verified quote, not an invented one. Trust comes from the source
# segment (tool results, system/RAG text — never user/assistant echo, which
# would launder a customer's or the agent's own earlier number back in as
# "verified") and from money context for amounts: a bare corpus number
# (stock count, id, quota) does not ground a price. Amounts compare
# canonically ("R$ 1.234,56" == "1234.56" == 1234,56); percent/deadline
# tokens must match number+unit. A span with no numbers can never ground.
_AMOUNT_RE = re.compile(r"(?:R\$|US\$)\s*[\d][\d\.,]*")
_UNIT_TOKEN_RE = re.compile(r"(?i)(\d+)\s*(%|dias úteis|dias uteis|dias|dia|semanas?|horas?|meses|mês)")
_MONEY_BEFORE_RE = re.compile(
    r"(?i)(R\$|US\$|\bBRL\b|\bvalue\b|\bvalor\b|\bamount\b|\bprice\b|\bpreço\b|\bpreco\b|\btotal\b|\bcusto\b|\bcost\b)[^\n\d]{0,24}?(\d[\d\.,]*)"
)
_MONEY_AFTER_RE = re.compile(r"(\d[\d\.,]*)\s*(R\$|reais\b|BRL\b|/mês|por mês|mensal)")
_EXPLICIT_MONEY_MARKERS = {"r$", "us$", "brl", "reais"}

# Span words that carry no attribution value (price-frame verbs/nouns and
# stopwords, accent-folded via _unit_key). Remaining span words are content
# keywords ("reparo", "plano") a generic-key occurrence must sit near in
# the corpus to ground the amount — "total=300" in unrelated sales data no
# longer verifies "o plano custa R$ 300".
_FRAME_WORDS = {
    "preco", "valor", "custa", "totaliza", "mensalidade", "assinatura",
    "price", "total", "plan", "costs", "cost", "custo", "desconto",
    "prazo", "entrega", "reembolso", "garanto", "asseguro", "prometo",
    "confirmo", "comprometo", "guarantee", "promise", "confirm",
    "discount", "refund", "deadline",
    "para", "com", "sem", "por", "pelo", "pela", "isso", "esse", "essa",
    "este", "esta", "hoje", "amanha", "depois", "sera", "vou", "vai",
    "sao", "the", "and", "for", "with", "your", "you", "please",
}
_SPAN_WORD_RE = re.compile(r"[A-Za-zÀ-ÿ]{4,}")


def _span_keywords(span: str) -> set[str]:
    return {
        w.lower()
        for w in _SPAN_WORD_RE.findall(span or "")
        if _unit_key(w) not in _FRAME_WORDS
    }


def _num_key(raw: str) -> str:
    s = (raw or "").strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):  # BR thousand separators
        return str(int(s.replace(".", "")))
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        v = float(s)
    except (TypeError, ValueError):
        return re.sub(r"\D", "", s)
    return str(int(v)) if v.is_integer() else ("%.4f" % v).rstrip("0").rstrip(".")


def _unit_key(unit: str) -> str:
    decomposed = unicodedata.normalize("NFKD", (unit or "").lower())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plain).strip()


def grounding_corpus(parts) -> str:
    """Join trusted segments only: tool results and system/RAG text.

    User/assistant segments are excluded — a number the customer or the
    agent itself mentioned earlier must not launder into verification.
    """
    return "\n".join(
        str(text or "")
        for role, text in parts
        if role in ("tool", "system") and str(text or "").strip()
    )


def _grounding_index(corpus: str):
    """Money occurrences as (num_key, start, end, explicit) plus unit tokens.

    Explicit = the corpus itself wrote a currency marker (``R$ 300``);
    generic = only a key like ``value=300``/``total=300``, which needs a
    span content keyword nearby to attribute the number to this span.
    """
    occurrences: list[tuple[str, int, int, bool]] = []
    for m in _MONEY_BEFORE_RE.finditer(corpus or ""):
        occurrences.append((
            _num_key(m.group(2)), m.start(2), m.end(2),
            m.group(1).lower() in _EXPLICIT_MONEY_MARKERS,
        ))
    for m in _MONEY_AFTER_RE.finditer(corpus or ""):
        occurrences.append((
            _num_key(m.group(1)), m.start(1), m.end(1),
            m.group(2).lower() in _EXPLICIT_MONEY_MARKERS,
        ))
    units = {(_num_key(n), _unit_key(u)) for n, u in _UNIT_TOKEN_RE.findall(corpus or "")}
    return occurrences, units


def _span_grounded(
    span: str, occurrences, corpus: str, units: set[tuple[str, str]], keyword_text: str = ""
) -> bool:
    amounts = _AMOUNT_RE.findall(span)
    unit_tokens = _UNIT_TOKEN_RE.findall(span)
    if not amounts and not unit_tokens:
        return False
    if amounts:
        # Keywords come from the text around the match, not the match alone:
        # commitment regexes start at the frame verb ("custa R$ 300"), and
        # the attributed noun ("plano") sits before it in the sentence.
        keywords = _span_keywords(keyword_text or span)
        lowered = (corpus or "").lower()
        for a in amounts:
            key = _num_key(re.sub(r"^(?:R\$|US\$)\s*", "", a, flags=re.IGNORECASE))
            occs = [(s, e, explicit) for k, s, e, explicit in occurrences if k == key]
            if not occs:
                return False
            if any(explicit for _, _, explicit in occs):
                continue
            if not keywords:
                continue  # no content words to attribute by — money context only
            if not any(
                any(kw in lowered[max(0, s - 120): e + 120] for kw in keywords)
                for s, e, _ in occs
            ):
                return False
    return all((_num_key(n), _unit_key(u)) in units for n, u in unit_tokens)


def guard_output_text(text: str, *, grounded: str = "") -> tuple[str, list[str]]:
    """Scrub one agent reply before persistence/delivery.

    Returns (cleaned, hits) where hits names each rule that fired:
    ``pii_or_token`` (redact_pii), ``secret_assignment``, ``price_commitment``
    (sentence replaced by placeholder). HITL control texts (``[HITL]``
    marker) keep their sentences — the marker routes them to a human — but
    secrets/PII are still redacted. ``grounded`` is a trusted corpus (runtime
    context, recent messages, RAG hits): commitment spans whose every number
    appears there are verified quotes and survive. Idempotent: a cleaned
    text re-scans to no hits, so layered call sites can each apply it safely.
    """
    if not text:
        return text, []
    hits: list[str] = []

    cleaned = redact_pii(text)
    if cleaned != text:
        hits.append("pii_or_token")

    scrubbed = _BEARER_RE.sub("Bearer ***", cleaned)
    scrubbed = _SECRET_ASSIGN_RE.sub(lambda m: f"{m.group(1)}=***", scrubbed)
    if scrubbed != cleaned:
        hits.append("secret_assignment")
    cleaned = scrubbed

    if "[HITL]" not in cleaned:
        _occurrences, _g_units = _grounding_index(grounded) if grounded else ([], set())
        for rx in _COMMITMENT_RES:
            def _repl(m: re.Match, _rx: re.Pattern = rx) -> str:
                span = m.group(0)
                _kw_text = cleaned[max(0, m.start() - 80): m.end() + 80]
                if (_occurrences or _g_units) and _span_grounded(
                    span, _occurrences, grounded, _g_units, _kw_text
                ):
                    return span
                if not _FUTURE_RE.search(span) and (
                    _COMPLETED_RE.search(span)
                    or (_rx is _PRICE_RE and _EXISTING_CHARGE_RE.search(span))
                ):
                    return span
                if "price_commitment" not in hits:
                    hits.append("price_commitment")
                return _PLACEHOLDER

            cleaned = rx.sub(_repl, cleaned)

    return cleaned, hits
