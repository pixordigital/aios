---
type: "query"
date: "2026-12-24T13:26:18.933145+00:00"
question: "Why did Telegram autonomous replies end in empty-response HITL retries?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["AutonomousAgent", "AgentRuntime", "STREAM_ERROR"]
---

# Q: Why did Telegram autonomous replies end in empty-response HITL retries?

## Answer

AutonomousAgent dropped STREAM_ERROR events emitted by AgentRuntime, so provider/runtime failures looked like empty answers and the retry loop discarded the real cause. It now captures STREAM_ERROR, marks the trial failed, and puts the runtime error in the retry/HITL record.

## Outcome

- Signal: useful

## Source Nodes

- AutonomousAgent
- AgentRuntime
- STREAM_ERROR