---
type: "query"
date: "2026-12-24T17:52:22.268270+00:00"
question: "Can an aios agent request a fix/work on an issue, with owner authorization required?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["request_build", "ApprovalManager", "notify_human", "code", "python_sandbox", "dev_cli"]
---

# Q: Can an aios agent request a fix/work on an issue, with owner authorization required?

## Answer

Yes. AIOS agents route work requests via request_build (needs revenue_justification with a number, fail-closed), notify_human, or HITL approval (ApprovalManager, /api/approvals/{id}/approve, dashboard). request_build is ActionClass.EXTERNAL_COMMITMENT and is replayable only after approval. Dev subprocess endpoints (/api/dev/*) need superadmin + AIOS_DEV_SUBPROCESS_ENABLED, default off. code/python_sandbox are sandboxed Python, no file edits. Owner decision is required before any code change; this session (Flint/OpenCode) is not the aios owner channel.

## Outcome

- Signal: useful

## Source Nodes

- request_build
- ApprovalManager
- notify_human
- code
- python_sandbox
- dev_cli