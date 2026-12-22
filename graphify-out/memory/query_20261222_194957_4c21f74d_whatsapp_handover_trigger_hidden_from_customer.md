---
type: "query"
date: "2026-12-22T19:49:57.064154+00:00"
question: "whatsapp handover trigger hidden from customer"
contributor: "graphify"
outcome: "useful"
source_nodes: ["apply_inbound_handover", "is_handover_return", "_process_inbound_once"]
---

# Q: whatsapp handover trigger hidden from customer

## Answer

trigger 'volta pro bot' while handover status human: dropped before Message insert in _process_inbound_once, handover reset to bot, job returns; not saved as user message

## Outcome

- Signal: useful

## Source Nodes

- apply_inbound_handover
- is_handover_return
- _process_inbound_once