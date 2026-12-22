## OPEN NOW
- [owner] Secretária pessoal (código já em prod, ship 12/dez a2f7097): conferir canal Slack privado (owner+bot) + agente template personal_assistant na org pixor; resto do ship verificado.
- [owner retest] Telegram conversa longa (fix 4e567e9): próxima mensagem deve usar as respostas anteriores, sem repetir pergunta.
- [owner go-ahead] Kokoro/voice: ligar COMPOSE_PROFILES=voice no app Coolify (bug URL /v1 já corrigido em d4fc71b) e redeploy.

# pendingwork — OPEN only (cap ~200 lines). Done items: `pendingwork-archive.md` (verbatim, retrieve via graphify query / grep). Session start: read ONLY the top section. When an item verifies done: move its entry to archive same turn.

### 2026-12-20 Repeat-question Telegram: history froze at first 50 msgs (4e567e9 DEPLOYED)
- Sintoma owner (screenshot): bot perguntou % fora do horário 12:18, usuário respondeu 20-40%, ticket R$350k, bot repetiu a mesma pergunta 12:22. Conversa prod `af2e0640…` (aios-test-bot) tem 431 msgs desde 09/12.
- Causa raiz: `MemoryManager._load_from_db` (aios/core/memory.py) fazia `order_by created_at ASC limit 50` = 50 mensagens MAIS ANTIGAS sempre; após 50 o agente só via essas (09-10/12) + msg atual appendada. Fix: `desc limit 50` + `role != "tool"` no SQL + reverse p/ ordem cronológica; `_build_context` get_recent 20→50 (aios/core/agent.py). Bug irmão: `context_manager.save` salvava contexto SEM a resposta final do assistente (bloco cache terminava na msg do cliente → próximo turno re-perguntava) — save agora inclui `[*context, assistant response_content]`.
- Testes: regressão real-DB `test_history_loads_newest_messages_not_first_ever` (>50 msgs: newest presente, msg-0 ausente, ordem cronológica) + fakes atualizados p/ newest-first; test_context_cache+test_agent_autonomy_regressions 14✓, test_shared_state 7✓, ruff limpo.
- Deploy: worktree limpo origin cae57c7 → commit 4e567e9 push main → Coolify s5yy4abf finished, /health/ready 200 all-ok, fix conferido no container novo (`/app/aios/core/memory.py` desc). NÃO re-litigar: histórico = últimas 50 não-tool (compressão corta antigas se >budget); duplicação da msg atual no contexto corrigida depois em 443aad9 (ver entrada acima).
- PENDENTE só owner: retestar no Telegram (conversa longa) — próxima msg deve usar respostas anteriores sem repetir.


### 2026-12-10 Kokoro/voice diagnosis (not lost, not deployed) — fix awaits owner go-ahead
- Code intact: `aios/core/voice.py` (synthesize/_openai_compat_tts/_elevenlabs_tts), `aios/channels/voice.py`, `aios/api/voice.py`, dashboard voice wizard, compose service `voice-tts-kokoro` (profile `voice`, pinned digest) in `docker-compose.coolify.yml:302`.
- Runtime absent in prod: no kokoro container/volume on host, prod app container (`rvsqlox...`) has empty `COMPOSE_PROFILES` and no VOICE/ELEVENLABS/VAPI/RETELL env; DNS `voice-tts-kokoro` fails (curl rc6/HTTP 000). Host socat forwarder since Oct01 still points at stale `10.0.2.3:8880` (empty reply/refused) — dead, app never depended on it.
- Fix per `.claude/skills/kokoro-tts-server`: set `COMPOSE_PROFILES=voice` in Coolify env for pixor-aios + redeploy (manual `docker compose up` fights Coolify and vanishes next deploy). No volume exists → first start re-downloads model weights; 2GB RAM limit on this host.
- Latent bug: settings default `AIOS_VOICE_TTS_URL=http://voice-tts-kokoro:8880/v1` + code appends `/v1/audio/speech` = `/v1/v1/...` 404; smoke script bypassa a URL do app. FIXADO 2026-12-22 em d4fc71b: `voice_config` normaliza (`.removesuffix('/v1')`), default e .env exemplos sem /v1, teste `tests/test_voice_tts_url.py`. Deploy do Kokoro segue aguardando go-ahead do owner (item acima); verificar via synthesize do app, não só `/health`.
- Cloud fallbacks (ElevenLabs/Vapi/Retell) code intact but no global keys in prod env; per-channel DB configs not checked. STT whisper also not running (external/OpenAI fallback in code).
