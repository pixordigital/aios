# Kokoro Text-to-Speech

> 15 nodes · cohesion 0.13

## Key Concepts

- **TestKokoro** (10 connections) — `tests/test_kokoro_voices.py`
- **test_kokoro_voices.py** (7 connections) — `tests/test_kokoro_voices.py`
- **_is_kokoro_reachable()** (2 connections) — `tests/test_kokoro_voices.py`
- **.test_kokoro_is_the_configured_tts()** (2 connections) — `tests/test_kokoro_voices.py`
- **.test_no_livekit_settings_remain()** (2 connections) — `tests/test_kokoro_voices.py`
- **.test_health()** (1 connections) — `tests/test_kokoro_voices.py`
- **.test_models()** (1 connections) — `tests/test_kokoro_voices.py`
- **.test_tts_af_heart_short()** (1 connections) — `tests/test_kokoro_voices.py`
- **.test_tts_pt_voice()** (1 connections) — `tests/test_kokoro_voices.py`
- **.test_tts_response_streaming()** (1 connections) — `tests/test_kokoro_voices.py`
- **.test_voices_count()** (1 connections) — `tests/test_kokoro_voices.py`
- **skipif** (1 connections)
- **Kokoro TTS — 72 voices, health, TTS generation (CPU 1core ~5-10s, warmup 60s).** (1 connections) — `tests/test_kokoro_voices.py`
- **Kokoro is the only TTS engine; there is no streaming transport left.** (1 connections) — `tests/test_kokoro_voices.py`
- **LiveKit was removed: config must not expose a livekit_* knob again.** (1 connections) — `tests/test_kokoro_voices.py`

## Relationships

- [Community 364](Community_364.md) (2 shared connections)
- [Community 218](Community_218.md) (1 shared connections)
- [Community 290](Community_290.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `tests/test_kokoro_voices.py`

## Audit Trail

- EXTRACTED: 19 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*