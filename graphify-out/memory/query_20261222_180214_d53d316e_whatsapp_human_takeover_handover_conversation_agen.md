---
type: "query"
date: "2026-12-22T18:02:14.534535+00:00"
question: "whatsapp human takeover handover conversation agent pause"
contributor: "graphify"
outcome: "useful"
source_nodes: ["handoff", "get_handover", "post_handover", "human_reply", "_process_inbound_once", "human_handover_needed"]
---

# Q: whatsapp human takeover handover conversation agent pause

## Answer

handover state machine conv.extra_data handover status human/bot; POST /api/conversations/{id}/handover take/return; send_message/send_message_stream honor status human; human_reply records human msg; evolution webhook fromMe drop; _process_inbound_once ignores handover status; human_handover_needed keyword list in whatsapp_guard

## Outcome

- Signal: useful

## Source Nodes

- handoff
- get_handover
- post_handover
- human_reply
- _process_inbound_once
- human_handover_needed