---
type: "query"
date: "2026-12-23T19:57:03.808156+00:00"
question: "What is the missing prospect-to-SDR handoff step in the lead workflow?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["CrmInternalAdapter", "CrmDeal", "CRM HITL Approvals Panel", "ApprovalManager"]
---

# Q: What is the missing prospect-to-SDR handoff step in the lead workflow?

## Answer

The dashboard leads/send route previously marked leads sent_to_sdr and moved them to MQL but did not create or enqueue SDR work. The controlled CRM adapter is retired/unregistered, so stage writes should use crm_service. A safe handoff is an org-scoped SharedTask owned by an active SDR, transitioned to ready and enqueued through the OCP task dispatcher; it should request qualification and an unsent draft only. The dashboard route and template now do this, store sdr_task_id for replay safety, use crm_service for the stage change, audit the event, and show dispatch/unavailable states. Tests/deploy remain pending.

## Outcome

- Signal: useful

## Source Nodes

- CrmInternalAdapter
- CrmDeal
- CRM HITL Approvals Panel
- ApprovalManager