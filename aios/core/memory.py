"""Memory manager — working buffer → summary → vector retrieval tiers.

AIOS-inspired pipeline: extractor → injector → formatter → write barrier.

Tier 1: in-memory working buffer (last N messages)
Tier 2: periodic LLM-generated conversation summaries stored in DB
Tier 3: vector store for semantic search across all memories
"""

import json
import logging
import math
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import select

from aios.db.backend import DatabaseBackend

from aios.config import settings
from aios.core import vector_store
from aios.db.models import Message

logger = logging.getLogger(__name__)

# ponytail: lightweight sqlite + brute-force for vector search. Swap for pgvector/FAISS at >10k vectors.
_VEC_DB: dict[str, sqlite3.Connection] = {}
_EMBED_DIM = 384  # matches all-MiniLM-L6-v2 if installed


def _vec_db(agent_id: str) -> sqlite3.Connection:
    """Lazy-init per-agent vector store with FTS5 + RL stats."""
    if agent_id not in _VEC_DB:
        db_path = Path(settings.app_data_dir) / "vectors" / f"{agent_id}.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE IF NOT EXISTS memories (id TEXT PRIMARY KEY, embedding BLOB, content TEXT, created_at TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS memory_stats (id TEXT PRIMARY KEY, usage_count INTEGER DEFAULT 0, success_count INTEGER DEFAULT 0, last_used TEXT)")
        # FTS5 for full-text search alongside vector search
        try:
            conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(id, content, content=memories, content_rowid=rowid)")
        except sqlite3.OperationalError:
            pass  # FTS5 already exists
        _VEC_DB[agent_id] = conn
    return _VEC_DB[agent_id]


# ─── Embedding engine ───

_SENTENCE_TRANSFORMER = None  # lazy-loaded singleton


def _load_sentence_transformer():
    """Try loading sentence-transformers. Returns None if not installed."""
    global _SENTENCE_TRANSFORMER
    if _SENTENCE_TRANSFORMER is None:
        try:
            from sentence_transformers import SentenceTransformer
            _SENTENCE_TRANSFORMER = SentenceTransformer("all-MiniLM-L6-v2")
            logger.info("Loaded sentence-transformers model for embeddings")
        except ImportError:
            _SENTENCE_TRANSFORMER = False  # sentinel
    return _SENTENCE_TRANSFORMER if _SENTENCE_TRANSFORMER is not False else None


def _bow_embed(text: str) -> list[float]:
    """Bag-of-ngrams embedding — no deps, captures semantic signal better than SHA256.

    Uses character n-gram (2-4) frequencies with TF-IDF-like weighting.
    Deterministic, fast, 384-dim output for cosine sim compatibility.
    """
    text = text.lower()
    ngrams: Counter = Counter()
    for n in (2, 3, 4):
        for i in range(len(text) - n + 1):
            ngrams[text[i:i+n]] += 1

    if not ngrams:
        return [0.0] * _EMBED_DIM

    max_freq = max(ngrams.values())
    total = sum(ngrams.values())
    vec = [0.0] * _EMBED_DIM
    for gram, count in ngrams.items():
        idx = hash(gram) % _EMBED_DIM
        tf = count / max_freq
        idf = math.log1p(total / (count + 1))
        vec[idx] += tf * idf

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def _embed(text: str) -> list[float]:
    """Get embedding vector for text. Uses sentence-transformers if available, else BOW fallback."""
    st = _load_sentence_transformer()
    if st:
        return st.encode(text, normalize_embeddings=True).tolist()
    return _bow_embed(text)


# ─── Memory Pipeline ───

class Extractor:
    """Extract key information from conversation messages for memory.

    Three-part memory: classify into skill (how-to), fact (user preference/
    identity), or rubric (expectation/standard). Stores type in DB Memory.type.
    """

    # PT-BR first: the product is Brazilian and every shipped template is in
    # Portuguese, so an English-only list meant the extractor never fired on real
    # traffic and long-term memory stayed empty.
    KEY_PATTERNS = ["lembre", "lembra", "anote", "nota:", "importante", "meu nome",
                    "meu nome é", "eu sou", "não esqueça", "nao esqueça", "guarde",
                    "salve", "prefiro", "sempre que", "chave",
                    "remember", "note", "important", "my name is", "i am",
                    "don't forget", "save this", "key fact", "user prefers"]
    # Explicit corrections are written down immediately, without any memory
    # signal ("não é isso", "corrige...").
    CORRECTION_PATTERNS = ["não é isso", "nao é isso", "não está certo",
                            "nao está certo", "não acertou", "nao acertou",
                            "isso está errado", "is not correct"]
    SKILL_PATTERNS = ["sempre", "nunca", "jamais", "quando ", "como fazer",
                      "passo a passo", "etapas", "fluxo", "você deve",
                      "vc deve", "não esqueça de",
                      "always", "never", "whenever", "how to", "steps", "workflow",
                      "you should", "make sure to", "remember to"]
    RUBRIC_PATTERNS = ["deve", "precisa", "esperado", "padrão", "qualidade",
                       "eu espero", "quero que", "certifique-se",
                       "should", "must", "expected", "standard", "quality",
                       "i expect", "i want you to", "make sure"]

    def extract(self, role: str, content: str) -> dict | None:
        """Return {type, content} extracted info or None if nothing notable."""
        if role != "user":
            return None
        lower = content.lower()
        if any(p in lower for p in self.CORRECTION_PATTERNS):
            return {"type": "correction", "content": content[:300]}
        # require an explicit memory signal (remember/note/prefers...) first
        triggered = any(p in lower for p in self.KEY_PATTERNS)
        if not triggered:
            return None
        memory_type = "fact"
        for pattern in self.SKILL_PATTERNS:
            if pattern in lower:
                memory_type = "skill"
                break
        for pattern in self.RUBRIC_PATTERNS:
            if pattern in lower:
                memory_type = "rubric"
                break
        return {"type": memory_type, "content": content[:300]}


class Injector:
    """Decide what memories to inject into agent context."""

    def select(self, memories: list[dict], recent_top_k: int = 3,
               score_threshold: float = 0.1) -> list[dict]:
        """Select best memories for injection. Filters by score, caps at top_k."""
        scored = [m for m in memories if m.get("score", 0) >= score_threshold]
        scored.sort(key=lambda m: -m.get("score", 0))
        return scored[:recent_top_k]


class Formatter:
    """Render selected memories as system prompt additions."""

    def format(self, memories: list[dict]) -> str:
        if not memories:
            return ""
        lines = []
        for m in memories:
            score = m.get("score", 0)
            content = m.get("content", "")[:200]
            lines.append(f"- [s={score:.2f}] {content}")
        return "Relevant past context:\n" + "\n".join(lines)


class WriteBarrier:
    """Rate-limit and batch memory writes to avoid thrashing.

    ponytail: simple time-based throttle. Upgrade to batch coalescing
    when write throughput grows.
    """

    def __init__(self, min_interval: float = 2.0):
        self._last_write: dict[str, float] = {}
        self._min_interval = min_interval

    def allow(self, key: str) -> bool:
        """Check if write is allowed (not rate-limited)."""
        now = time.time()
        last = self._last_write.get(key, 0.0)
        if now - last < self._min_interval:
            return False
        self._last_write[key] = now
        return True


# ─── MemoryManager ───

class MemoryManager:
    """Three-tier memory with AIOS pipeline: extract → inject → format → write barrier."""

    def __init__(self, agent_id: str, llm_provider=None):
        self.agent_id = agent_id
        self._llm = llm_provider
        self._buffers: dict[str, list[dict]] = defaultdict(list)
        self._loaded: set[str] = set()
        self._summary_interval = 20
        # Count of buffer messages dropped since the last tier-2 summarize.
        # A per-conversation counter would be more precise, but drops are
        # serialized per agent and the summarize itself is LLM-batched.
        self._dropped_since_summary = 0
        # pipeline stages
        self.extractor = Extractor()
        self.injector = Injector()
        self.formatter = Formatter()
        self.write_barrier = WriteBarrier(min_interval=2.0)
        self._org_id: str | None = None

    async def _org(self) -> str:
        """Resolve the agent's org once. The pgvector table is org-scoped."""
        if self._org_id is None:
            from aios.db.backend import db_session
            from aios.db.models import Agent

            async with db_session() as db:
                row = await db.execute(select(Agent.org_id).where(Agent.id == self.agent_id))
                self._org_id = row.scalar_one_or_none() or ""
            if not self._org_id:
                logger.warning("memory: no org for agent %s", self.agent_id)
        return self._org_id

    async def note_user_turn(self, conversation_id: str, content: str) -> None:
        """Extract long-term memory from a user turn without touching the buffer.

        The buffer already holds the user row — it is loaded from the messages
        table by `_load_from_db` and appended again by `_build_context` — so this
        only feeds the extractor. Without it `add()` was the sole extraction
        trigger and every production caller passed "assistant" or "system", while
        `Extractor.extract` returns None for anything but "user": the vector
        store stayed empty, `get_context_injections` always returned [], and the
        whole extract→inject→format pipeline was inert.
        """
        if not content:
            return
        extracted = self.extractor.extract("user", content)
        if extracted and self.write_barrier.allow(f"extract:{conversation_id}"):
            await self._store_vector(f"[{extracted['type']}] {extracted['content']}")

    async def add(self, conversation_id: str, role: str, content: str) -> None:
        if not content:
            return
        self._buffers[conversation_id].append({"role": role, "content": content})

        # extract key info for long-term memory (three-part: skill/fact/rubric)
        extracted = self.extractor.extract(role, content)
        if extracted and self.write_barrier.allow(f"extract:{conversation_id}"):
            mtype = extracted["type"]
            await self._store_vector(f"[{mtype}] {extracted['content']}")

        # tier 1: sliding window
        max_short = 50
        while len(self._buffers[conversation_id]) > max_short:
            removed = self._buffers[conversation_id].pop(0)
            # tier 2: auto-summarize every _summary_interval dropped messages.
            # The old gate was `len(buffer) % 20 == 0`, but the buffer is popped
            # back to exactly 50 every time, and 50 % 20 == 10 — never zero, so
            # summarization never ran once.
            self._dropped_since_summary += 1
            if self._dropped_since_summary >= self._summary_interval:
                self._dropped_since_summary = 0
                await self._summarize(conversation_id, removed["content"])

    async def get_recent(self, conversation_id: str, limit: int = 20,
                         db: DatabaseBackend | None = None) -> list[dict]:
        if conversation_id not in self._loaded:
            if db is not None:
                await self._load_from_db(conversation_id, db)
            else:
                # Open our own session. The ARQ path builds a fresh AgentRuntime
                # per inbound message, so the in-process buffer is always empty
                # there — and the `db is not None` guard made that permanent, so
                # the agent answered every channel message with no history of
                # the conversation it was replying to.
                await self._load_own_session(conversation_id)
        return self._buffers.get(conversation_id, [])[-limit:]

    async def _load_own_session(self, conversation_id: str) -> None:
        try:
            from aios.db.backend import db_session

            async with db_session() as sess:
                await self._load_from_db(conversation_id, sess)
        except Exception:
            logger.debug("memory: could not load history for %s", conversation_id)

    async def get_context_injections(self, query: str, top_k: int = 3) -> list[dict]:
        """Get formatted memory injections — uses SA-CTS when autonomous."""
        # Try SA-CTS first (autonomous), fallback to hybrid
        try:
            sa_results = await self.search_sa_cts(query, top_k=top_k * 2)
            if sa_results:
                selected = self.injector.select(sa_results, recent_top_k=top_k)
                formatted = self.formatter.format(selected)
                if formatted:
                    return [{"role": "system", "content": formatted}]
        except Exception:
            pass
        similar = await self.search_hybrid(query, top_k=top_k * 2)
        selected = self.injector.select(similar, recent_top_k=top_k)
        formatted = self.formatter.format(selected)
        if formatted:
            return [{"role": "system", "content": formatted}]
        return []

    async def search_sa_cts(self, query: str, top_k: int = 5) -> list[dict]:
        """U-Mem SA-CTS: similarity * recency * importance, top-3."""
        vec = _embed(query)
        if vector_store.use_postgres():
            org = await self._org()
            return await vector_store.sa_cts(self.agent_id, org, vec, top_k) if org else []
        import time as _time
        conn = _vec_db(self.agent_id)
        rows = conn.execute("SELECT id, content, embedding, created_at FROM memories ORDER BY rowid DESC LIMIT 100").fetchall()
        scored = []
        now = _time.time()
        for rid, content, emb_bytes, created_at in rows:
            try:
                stored = json.loads(emb_bytes)
                dot = sum(a * b for a, b in zip(vec, stored))
                sim = dot  # already normalized
                # recency: exponential decay, half-life 24h
                try:
                    # created_at is "YYYY-MM-DD HH:MM:SS"
                    import datetime as _dt
                    created = _dt.datetime.fromisoformat(created_at.replace(" ", "T"))
                    age_hours = (now - created.timestamp()) / 3600
                except Exception:
                    age_hours = 24
                recency = math.exp(-age_hours / 24)
                # importance: from content tags (fact/skill/rubric) + length heuristic
                imp = 1.0
                if content.startswith("[skill]"):
                    imp = 1.3
                elif content.startswith("[fact]"):
                    imp = 1.1
                # Injector score will filter, but we boost recency/importance
                sa_score = sim * 0.6 + recency * 0.2 + (imp - 1.0) * 0.2
                scored.append((sa_score, rid, content))
            except Exception:
                continue
        scored.sort(key=lambda x: -x[0])
        return [{"id": r[1], "content": r[2], "score": round(r[0], 3)} for r in scored[:top_k]]

    async def update_memory(self, memory_id: str, success: bool):
        """RL GRPO: success increments usage/success, failure decays (Agentic Memory)."""
        if vector_store.use_postgres():
            await vector_store.update_used(memory_id, success)
            return
        try:
            conn = _vec_db(self.agent_id)
            # Ensure stats row exists
            conn.execute("INSERT OR IGNORE INTO memory_stats (id, usage_count, success_count, last_used) VALUES (?, 0, 0, datetime('now'))", (memory_id,))
            if success:
                conn.execute("UPDATE memory_stats SET usage_count=usage_count+1, success_count=success_count+1, last_used=datetime('now') WHERE id=?", (memory_id,))
                conn.execute("UPDATE memories SET created_at=datetime('now') WHERE id=?", (memory_id,))
                logger.debug("Memory %s RL +1 success", memory_id[:8])
            else:
                conn.execute("UPDATE memory_stats SET usage_count=usage_count+1, last_used=datetime('now') WHERE id=?", (memory_id,))
                # Decay success_rate implicitly via success_count/usage_count
                logger.debug("Memory %s RL +1 usage (failure)", memory_id[:8])
            conn.commit()
        except Exception:
            logger.debug("Memory RL update failed", exc_info=True)

    async def discard_memory(self, memory_id: str):
        """RL discard: delete if success_rate <0.3 after 10 uses."""
        if vector_store.use_postgres():
            await vector_store.discard(memory_id)
            return
        try:
            conn = _vec_db(self.agent_id)
            row = conn.execute("SELECT usage_count, success_count FROM memory_stats WHERE id=?", (memory_id,)).fetchone()
            if row:
                usage, success = row
                if usage >= 10 and (success / usage) < 0.3:
                    conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
                    conn.execute("DELETE FROM memories_fts WHERE id=?", (memory_id,))
                    conn.execute("DELETE FROM memory_stats WHERE id=?", (memory_id,))
                    conn.commit()
                    logger.info("RL discarded low-value memory %s (success %.2f)", memory_id[:8], success/usage if usage else 0)
                    return
            # Fallback: very short content
            row2 = conn.execute("SELECT content FROM memories WHERE id=?", (memory_id,)).fetchone()
            if row2 and len(row2[0]) < 20:
                conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
                conn.execute("DELETE FROM memories_fts WHERE id=?", (memory_id,))
                conn.execute("DELETE FROM memory_stats WHERE id=?", (memory_id,))
                conn.commit()
                logger.info("Discarded low-value memory %s", memory_id[:8])
        except Exception:
            logger.debug("Memory RL discard failed", exc_info=True)

    async def search_similar(self, query: str, top_k: int = 5) -> list[dict]:
        """Tier 3: vector similarity search across stored memories."""
        vec = _embed(query)
        if vector_store.use_postgres():
            org = await self._org()
            return await vector_store.similar(self.agent_id, org, vec, top_k) if org else []
        conn = _vec_db(self.agent_id)
        rows = conn.execute("SELECT id, content, embedding FROM memories ORDER BY rowid").fetchall()
        scored = []
        for rid, content, emb_bytes in rows:
            stored = json.loads(emb_bytes)
            dot = sum(a * b for a, b in zip(vec, stored))
            norm_self = sum(v * v for v in vec) ** 0.5 or 1
            norm_stored = sum(v * v for v in stored) ** 0.5 or 1
            sim = dot / (norm_self * norm_stored)
            scored.append((sim, rid, content))
        scored.sort(key=lambda x: -x[0])
        return [{"id": r[1], "content": r[2], "score": round(r[0], 3)} for r in scored[:top_k]]

    async def search_fts(self, query: str, top_k: int = 5) -> list[dict]:
        """FTS5 full-text search for exact keyword matches."""
        if vector_store.use_postgres():
            org = await self._org()
            return await vector_store.fts(self.agent_id, org, query, top_k) if org else []
        conn = _vec_db(self.agent_id)
        try:
            rows = conn.execute(
                "SELECT id, content, rank FROM memories_fts WHERE memories_fts MATCH ? ORDER BY rank LIMIT ?",
                (query, top_k),
            ).fetchall()
            return [{"id": r[0], "content": r[1], "score": abs(r[2])} for r in rows]
        except sqlite3.OperationalError:
            return []

    async def search_hybrid(self, query: str, top_k: int = 5) -> list[dict]:
        """Hybrid search: merge FTS5 exact + vector semantic results."""
        vec_results = await self.search_similar(query, top_k=top_k)
        fts_results = await self.search_fts(query, top_k=top_k)

        # merge by id, take max score
        merged: dict[str, dict] = {}
        for r in vec_results + fts_results:
            rid = r["id"]
            if rid not in merged or r["score"] > merged[rid]["score"]:
                merged[rid] = r
        results = sorted(merged.values(), key=lambda x: -x["score"])
        return results[:top_k]

    async def get_agent_memories(self, top_k: int = 10) -> list[dict]:
        """Load memories across all conversations for this agent (cross-conversation)."""
        if vector_store.use_postgres():
            org = await self._org()
            return await vector_store.recent(self.agent_id, org, top_k) if org else []
        conn = _vec_db(self.agent_id)
        rows = conn.execute(
            "SELECT id, content, created_at FROM memories ORDER BY rowid DESC LIMIT ?",
            (top_k,),
        ).fetchall()
        return [{"id": r[0], "content": r[1], "created_at": r[2]} for r in rows]

    async def _store_vector(self, content: str) -> None:
        """Store content + embedding in vector DB. Also indexes in FTS5."""
        import uuid

        from aios.core.content_scan import check_store_text

        # Single choke point for all vector writes (user turns, extractions,
        # summaries): a refused write skips persistence only — the reply
        # already went out, so failing closed here can never break a run.
        import logging as _logging

        scanned = check_store_text(content or "", source=f"memory:{self.agent_id}")
        if scanned is None:
            _logging.getLogger(__name__).warning(
                "memory store refused for agent %s", self.agent_id
            )
            return
        content = scanned
        if vector_store.use_postgres():
            org = await self._org()
            if not org:
                return
            await vector_store.store(self.agent_id, org, content, _embed(content))
            return
        conn = _vec_db(self.agent_id)
        vec = _embed(content)
        rid = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO memories (id, embedding, content, created_at) VALUES (?, ?, ?, datetime('now'))",
            (rid, json.dumps(vec), content),
        )
        # FTS5 index
        try:
            conn.execute("INSERT INTO memories_fts(id, content) VALUES (?, ?)", (rid, content))
        except Exception:
            pass
        conn.commit()

    async def _summarize(self, conversation_id: str, dropped_content: str) -> None:
        """Tier 2: store a summary memory for dropped content."""
        if not self._llm:
            await self._store_vector(dropped_content)
            return
        try:
            summary = await self._llm.chat(
                messages=[
                    {"role": "system", "content": "Summarize this message briefly for future retrieval."},
                    {"role": "user", "content": dropped_content},
                ],
                model="openai/gpt-4o-mini",
                max_tokens=200,
            )
            summary_text = summary.get("content", "") or dropped_content[:200]
            await self._store_vector(summary_text)
        except Exception:
            logger.exception("LLM summarization failed, storing raw content")
            await self._store_vector(dropped_content[:200])

    async def _load_from_db(self, conversation_id: str, db: DatabaseBackend) -> None:
        # Newest 50, replayed oldest-first. Asc+limit froze history at the
        # first 50 rows ever: past that the agent never saw later turns and
        # re-asked questions the customer had already answered.
        result = await db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.role != "tool")
            .order_by(Message.created_at.desc())
            .limit(50)
        )
        for msg in reversed(result.scalars().all()):
            # role="tool" rows are an audit trail, not conversation turns. They
            # were replayed here as plain {"role": "tool"} messages with no
            # tool_call_id and no preceding assistant.tool_calls, which every
            # chat-completions API rejects — so any agent that had used one tool
            # broke on its second turn and the customer got the canned apology.
            if msg.role == "tool":
                continue
            self._buffers[conversation_id].append({
                "role": msg.role,
                "content": msg.content,
            })
        self._loaded.add(conversation_id)

    async def clear(self, conversation_id: str) -> None:
        self._buffers.pop(conversation_id, None)
        self._loaded.discard(conversation_id)
