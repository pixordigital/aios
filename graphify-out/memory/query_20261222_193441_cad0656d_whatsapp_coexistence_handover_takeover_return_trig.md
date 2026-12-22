---
type: "query"
date: "2026-12-22T19:34:41.550550+00:00"
question: "whatsapp coexistence handover takeover return trigger"
contributor: "graphify"
outcome: "useful"
source_nodes: ["apply_inbound_handover", "get_handover", "set_handover", "get_own_number", "is_handover_return"]
---

# Q: whatsapp coexistence handover takeover return trigger

## Answer

aios/core/handover.py: get_handover/set_handover/apply_inbound_handover; whatsapp_guard get_own_number/is_handover_return; jobs._process_inbound_once calls apply_inbound_handover; api/conversations post_handover/get_handover refactored onto shared helpers; tests/test_whatsapp_coexistence.py

## Outcome

- Signal: useful

## Source Nodes

- apply_inbound_handover
- get_handover
- set_handover
- get_own_number
- is_handover_return