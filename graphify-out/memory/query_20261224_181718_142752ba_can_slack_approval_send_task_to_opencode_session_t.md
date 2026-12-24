---
type: "query"
date: "2026-12-24T18:17:18.402767+00:00"
question: "Can Slack approval send task to opencode session to start work?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["request_build", "ApprovalManager", "_replay_orphan", "dev_api"]
---

# Q: Can Slack approval send task to opencode session to start work?

## Answer

No. Slack/dashboard approval triggers aios runtime replay (ToolEngine in aios/core/approval.py:_replay_orphan) or agent wake via agent.approval_decided job. OpenCode session creation only via tools.opencode.session.create on explicit user request; /api/dev/* subagent endpoints need superadmin + AIOS_DEV_SUBPROCESS_ENABLED (default off). No aios→OpenCode bridge exists.

## Outcome

- Signal: useful

## Source Nodes

- request_build
- ApprovalManager
- _replay_orphan
- dev_api