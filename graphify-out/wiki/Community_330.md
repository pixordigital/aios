# Community 330

> 24 nodes · cohesion 0.15

## Key Concepts

- **send_whatsapp.py** (20 connections) — `aios/tools/send_whatsapp.py`
- **test_send_whatsapp_guard.py** (12 connections) — `tests/test_send_whatsapp_guard.py`
- **_install()** (11 connections) — `tests/test_send_whatsapp_guard.py`
- **_tool()** (8 connections) — `tests/test_send_whatsapp_guard.py`
- **evo_send_text()** (7 connections) — `aios/core/evolution_api.py`
- **asyncio** (6 connections)
- **_instance_is_owned()** (5 connections) — `aios/tools/send_whatsapp.py`
- **test_guard_error_fails_closed()** (5 connections) — `tests/test_send_whatsapp_guard.py`
- **test_invalid_number_rejected()** (5 connections) — `tests/test_send_whatsapp_guard.py`
- **test_missing_or_unsafe_instance_rejected()** (5 connections) — `tests/test_send_whatsapp_guard.py`
- **test_guard_denial_blocks_send()** (4 connections) — `tests/test_send_whatsapp_guard.py`
- **test_happy_path_sends_through_guard()** (4 connections) — `tests/test_send_whatsapp_guard.py`
- **test_quarantined_instance_blocks_send()** (4 connections) — `tests/test_send_whatsapp_guard.py`
- **parametrize** (3 connections)
- **SendWhatsAppInput** (2 connections) — `aios/tools/send_whatsapp.py`
- **_guard()** (1 connections) — `tests/test_send_whatsapp_guard.py`
- **_owned()** (1 connections) — `tests/test_send_whatsapp_guard.py`
- **_quarantine()** (1 connections) — `tests/test_send_whatsapp_guard.py`
- **_send()** (1 connections) — `tests/test_send_whatsapp_guard.py`
- **BaseModel** (1 connections)
- **C4: Envia texto simples via Evolution Baileys.** (1 connections) — `aios/core/evolution_api.py`
- **Send WhatsApp text via Evolution API.** (1 connections) — `aios/tools/send_whatsapp.py`
- **True only for an active Evolution/WhatsApp connection in this org.** (1 connections) — `aios/tools/send_whatsapp.py`
- **send_whatsapp must not bypass the WhatsApp channel safety path.** (1 connections) — `tests/test_send_whatsapp_guard.py`

## Relationships

- [Hybrid Search](Hybrid_Search.md) (6 shared connections)
- [Community 226](Community_226.md) (5 shared connections)
- [Community 327](Community_327.md) (3 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 230](Community_230.md) (2 shared connections)
- [Community 156](Community_156.md) (2 shared connections)
- [Community 364](Community_364.md) (1 shared connections)
- [Community 225](Community_225.md) (1 shared connections)
- [Community 459](Community_459.md) (1 shared connections)
- [Community 418](Community_418.md) (1 shared connections)
- [Community 584](Community_584.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `aios/core/evolution_api.py`
- `aios/tools/send_whatsapp.py`
- `tests/test_send_whatsapp_guard.py`

## Audit Trail

- EXTRACTED: 63 (93%)
- INFERRED: 5 (7%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*