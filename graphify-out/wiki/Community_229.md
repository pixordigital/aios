# Community 229

> 25 nodes · cohesion 0.12

## Key Concepts

- **Channel** (26 connections) — `aios/channels/base.py`
- **ChannelManager** (13 connections) — `aios/channels/manager.py`
- **TestEvolutionChannel** (6 connections) — `tests/test_whatsapp_webhook.py`
- **.stop()** (6 connections) — `aios/channels/manager.py`
- **.sync()** (6 connections) — `aios/channels/manager.py`
- **.start()** (5 connections) — `aios/channels/manager.py`
- **.build()** (4 connections) — `aios/channels/manager.py`
- **.register()** (4 connections) — `aios/channels/manager.py`
- **.stop_by_id()** (3 connections) — `aios/channels/manager.py`
- **.unregister()** (3 connections) — `aios/channels/manager.py`
- **.send()** (2 connections) — `aios/channels/base.py`
- **.start()** (2 connections) — `aios/channels/base.py`
- **.stop()** (2 connections) — `aios/channels/base.py`
- **.test()** (2 connections) — `aios/channels/base.py`
- **.test_missing_meta_credentials_is_safe()** (2 connections) — `tests/test_whatsapp_webhook.py`
- **.test_provides_both_providers()** (2 connections) — `tests/test_whatsapp_webhook.py`
- **.__init__()** (1 connections) — `aios/channels/manager.py`
- **.test_implements_base_contract()** (1 connections) — `tests/test_whatsapp_webhook.py`
- **Test connection. Returns {"ok": True/False, "message": "..."}.** (1 connections) — `aios/channels/base.py`
- **Manages active channel instances.** (1 connections) — `aios/channels/manager.py`
- **Track a live adapter so it can be started/stopped on demand. `main.py` started…** (1 connections) — `aios/channels/manager.py`
- **Stop a live adapter by connection id, even if its DB row is gone.** (1 connections) — `aios/channels/manager.py`
- **Start or stop one connection's adapter. Returns True when running. Self-…** (1 connections) — `aios/channels/manager.py`
- **The consolidation's whole point: Baileys by default, Meta optional.** (1 connections) — `tests/test_whatsapp_webhook.py`
- **Must report, not raise, when Meta env is absent.** (1 connections) — `tests/test_whatsapp_webhook.py`

## Relationships

- [Community 216](Community_216.md) (8 shared connections)
- [Community 90](Community_90.md) (4 shared connections)
- [Community 87](Community_87.md) (3 shared connections)
- [Community 119](Community_119.md) (2 shared connections)
- [Community 364](Community_364.md) (2 shared connections)
- [Community 512](Community_512.md) (2 shared connections)
- [Community 114](Community_114.md) (1 shared connections)
- [Community 733](Community_733.md) (1 shared connections)

## Source Files

- `aios/channels/base.py`
- `aios/channels/manager.py`
- `tests/test_whatsapp_webhook.py`

## Audit Trail

- EXTRACTED: 54 (90%)
- INFERRED: 6 (10%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*