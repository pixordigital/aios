"""TTS base URL is normalized: /v1/audio/speech is appended exactly once."""


def test_voice_tts_url_strips_trailing_v1(monkeypatch):
    from aios.core import voice

    monkeypatch.setattr(voice.settings, "voice_tts_url", "http://kokoro:8880/v1")
    assert voice.voice_config()["tts_url"] == "http://kokoro:8880"
    assert voice.voice_config({"tts_url": "http://x:1/v1/"})["tts_url"] == "http://x:1"

    monkeypatch.setattr(voice.settings, "voice_tts_url", "http://kokoro:8880")
    assert voice.voice_config()["tts_url"] == "http://kokoro:8880"
