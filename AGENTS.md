## pending work handoff

`pendingwork.md` holds OPEN items only (cap ~200 lines). Done items move to
`pendingwork-archive.md` in the same turn they verify done — never deleted.
Retrieve done items via `graphify query` or grep; never read the archive full
at session start. Session start: read only the top section of `pendingwork.md`
and finish those tasks before new ones. Unfinished work at turn end (including
quota out): 1 bullet in the OPEN list + entry with done/left, exact file/
command to resume, and decisions the next session must not re-litigate.

## graphify (always-on, token-saving protocol)

Knowledge graph at `graphify-out/` with god nodes, community structure, and
cross-file relationships. Freshness: "Built from commit" in the
`GRAPH_REPORT.md` header vs `git rev-parse --short HEAD`; mismatch →
`graphify update .` first (AST-only, 0 LLM tokens).

Session start (cheap, deterministic):
- Run `graphify reflect --if-stale`, then read
  `graphify-out/reflections/LESSONS.md` if it exists (preferred sources /
  dead ends / corrections).

Codebase questions — query FIRST, always budget-capped:
- Expand the question to ≤12 tokens from the graph vocabulary (node labels).
  Build the vocab file once if `graphify-out/.vocab.txt` is missing (see the
  graphify skill's query.md Step 0). Never invent tokens not in the vocab.
- `graphify query "<tokens>" --budget 1200` (broad) or `--dfs` (trace a
  chain); `graphify explain "<symbol>"` and `graphify path "<A>" "<B>"`
  for targeted context.
- Broad navigation only: `graphify-out/wiki/index.md`. Full
  `GRAPH_REPORT.md` only for explicit architecture review.
- Quality guard: empty/noisy/stale graph result → fall back to grep +
  targeted reads (offset/limit). Graphify first, never the only source.
  Cite `source_location` from results.
- After answering from the graph, save it back:
  `graphify save-result --question "…" --answer "…" --type query --nodes A B
  --outcome useful|dead_end|corrected` (add `--correction "…"` when
  correcting). This builds cross-session memory.

Never read or inject full: `graphify-out/graph.json` (19MB),
`graphify-out/GRAPH_REPORT.md` (170KB), `pendingwork-archive.md`,
manifest/cost JSON.

After modifying code: run `graphify update .`. Post-commit hook installed
per-clone (`graphify hook install`) keeps the graph fresh; reinstall if
missing. Skip graphify only when: the user says so, the task is about the
graph itself, or update fails / graph output is stale. Dirty
`graphify-out/` files are expected after hooks/updates — not a reason to
skip.

## não re-litigar

Limites em home/pricing/docs = só os reais (`aios/config.py:PLANS` +
`aios/core/limits.py:check_org_limits`). Nunca inventar limite não implementado.
