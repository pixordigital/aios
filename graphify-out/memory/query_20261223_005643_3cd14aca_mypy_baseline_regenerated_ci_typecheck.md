---
type: "query"
date: "2026-12-23T00:56:43.532736+00:00"
question: "mypy baseline regenerated ci typecheck"
contributor: "graphify"
outcome: "useful"
source_nodes: ["mypy_baseline_check", "mypy_baseline.json", "ci.yml"]
---

# Q: mypy baseline regenerated ci typecheck

## Answer

mypy_baseline.json regenerated from current mypy run (527 errors in 87 files); ratchet check passes. ci.yml: pinned ruff==0.16.0 and mypy==2.5.0 to stop version drift. auth.py status=303 fixed to status_code=303 (3 mypy call-arg errors gone).

## Outcome

- Signal: useful

## Source Nodes

- mypy_baseline_check
- mypy_baseline.json
- ci.yml