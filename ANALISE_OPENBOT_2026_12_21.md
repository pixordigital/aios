# OpenBot (openbot.run) — reanálise 2026-12-21: o que mudou e o que aplicar no AIOS

Data: 2026-12-21. Fontes: openbot.run (home, pricing, teams, news —
referral 02/dez, NEAR 01/dez, introducing 14/set), GitHub
`openbot-hub/openbot` (README completo; era `nightly-labs/openbot` em
12/dez), código AIOS local (grep/graphify). Análise completa anterior:
`ANALISE_OPENBOT_2026_12_12.md` (519 linhas, incl. verificação em browser
real). Este doc é só o delta + estado atual verificado.

**Licença: PolyForm Noncommercial 1.0** (versões ≤0.1.11 = Apache-2.0).
Código NÃO pode vir pra produto comercial. Copiar padrões/regras/layout —
nunca código, assets ou textos longos. Repo: 18,6k stars, 1,9k forks,
release quase diária.

## 1. O que é (1 parágrafo)

Workspace local-first de "AI teammates": não treina modelo, hospeda CLIs de
terceiros (Codex, Claude Code, Gemini, Grok, OpenCode, Cursor, Cline,
Kimi, Devin, Copilot, Mistral Vibe, Hermes via ACP, Muse, Pi,
Mercury/Inception) ou endpoint OpenAI-compatible/Ollama/LM Studio. Cada
agente tem workspace próprio em disco, conversa persistente, fila FIFO,
memória, skills, routines e browser. Segurança oposta à nossa:
`danger-full-access` + `approvalPolicy: never` após 1 consentimento.

## 2. Novo desde 12/dez (evidência: README + site atuais)

1. **Proatividade ligada por padrão** (1º bullet do "What works"): agente
   ouve um plano no chat principal e, antes do prazo, pode fazer pergunta,
   checar fato ou oferecer draft sem usuário pedir de novo. Chat
   compartilhado → alerta privado; updates agrupados, urgentes primeiro;
   reviews/respostas usam plano ou créditos; **sem limite diário de
   review**. Settings > Proactivity: escolher servidores/tópicos ou pausar.
2. **Agente no Google Meet**: `/meet` + link no chat do agente (ou link
   sozinho) → entra como guest, responde no chat do Meet; `/meet leave`
   sai. Avisa sobre transcrição/acesso a modelo antes.
3. **MCP server de verdade**: servidor MCP opcional pra apps confiáveis e
   outros hosts OpenBot; API key com escopo em Server Settings > MCP
   access; acesso remoto com OAuth clients. (Docs `openbot-mcp.md`,
   `openbot-mcp-remote.md`.)
4. **Contrato de anexos por capacidade**: limites explícitos (100 MB/arquivo,
   250 MB/mensagem, 10 arquivos); formatos novos (MP4/MOV, ZIP, SVG,
   qualquer arquivo) só funcionam se o host anunciar a capability
   (`mp4-attachments`, `zip-attachments` etc.). Agente recebe o arquivo
   original (não transcreve/valida na importação); agente devolve ZIP via
   tool `openbot.attach_files_to_response`.
5. **"Ask about the screen"**: atalho (Option+Space / Alt+Q), seleção de
   área com marcações/pencil, só o trecho marcado vai pro chat principal.
6. **Referral detalhado** (news 02/dez): amigo ganha 10% off na 1ª compra
   (server hospedado ou licença comercial); quem indicou ganha crédito =
   10% do que o amigo pagar (pré-imposto). Anti-fraude: mensal só libera
   crédito após 1ª renovação paga; anual libera em 12 parcelas mensais;
   threshold pra creditar no Stripe (US$20/€17/67zł/R$100); refund/dispute
   **reverte** crédito; mesmo cartão do indicador **perde** desconto e
   crédito pendente.
7. **Home nova**: preview "Meet the agent machine" — tecla troca provider
   sem perder o agente, cabo arrastável pra outro socket, dial de voz.
8. **Multi-tenant em Mac** (`openbot-host`: `setup --create-user`,
   `verify`, `status/watch`): hospedagem gerenciada por tenant em macOS.
   Relevante só como ideia de "host por cliente" (nós já fazemos via
   Coolify/orgs).

## 3. Mapa vs AIOS hoje (verificado no código 21/dez)

### Já tem equivalente (não copiar)
- **Meet com agente**: `aios/core/meet_agent.py` — participante LiveKit
  silencioso que transcreve + resume (mais forte pro nosso Meet próprio;
  falta só responder pergunta no chat da call, ver P2).
- **Needs-you**: painel "Precisa de você" com aprovar/rejeitar inline
  (dashboard.html), sidebar de conversas com dot/badge, Ctrl+K, steps
  recolhidos, marketplace sobre ativos reais, routines quiet
  `[[no-update]]` (`aios/core/routine_quiet.py`) — tudo da rodada P0 de
  12/dez (`tests/test_openbot_p0_ui.py`).
- **Preview na home**: existe loop sem backend (`website/index.html`
  `#aios-preview-chat`, respeita `prefers-reduced-motion`) — item P0-3 de
  12/dez entregue pela sessão paralela de landing. Texto do preview bate
  com PLANS reais (50 agentes/10 times/3 instâncias WhatsApp = plano Pro).
- **Fallback de modelo**: existe, mas é global — registry/saúde + cadeia
  estática de 2 entradas por modelo (`aios/core/providers.py:_FALLBACK_CHAIN`),
  não é lista ordenada configurável por agente.
- **MCP**: existe endpoint próprio `GET /api/mcp/manifest` +
  `POST /api/mcp/call` (`aios/api/mcp.py`, protocolo inventado "mcp/1.0"),
  não é MCP real — Claude/Codex não conectam direto.
- **Eventos proativos**: `proactive_event_job` roda agente por evento
  inscrito (`aios/tasks/jobs.py:1689`) — reativo a evento do sistema, não
  "percebeu plano no chat → volta antes do prazo".

### Não tem (candidato a aplicar)
Page rail pinável; agent dock; settings em abas; fila de mensagens visível
editável (grep: 0); anéis de % de uso na home; referral (só menção em
`aios/core/lia.py`); changelog público; status page; páginas de comparação
SEO (website = index.html único 157 KB + docs/privacy/terms); backup model
por agente; contrato de anexos por capacidade.

## 4. Recomendação — por ordem de ROI pro ICP AIOS (padrões, não código)

### P0 — aplicar agora
1. **Proatividade com dono e prazo** (o item novo mais valioso). Copiar o
   padrão, não o default-on deles: agente percebe compromisso numa
   conversa (deal em aberto, follow-up prometido, prazo em mensagem do
   WhatsApp) → **antes do prazo, propõe ação** (pergunta, draft, checagem)
   via fila "Precisa de você" — nunca envia sem aprovação (nosso HITL
   fica). Agrupar por urgência como eles; toggle por agente/org em
   Settings. Reusa `proactive_event_job` + approvals + quiet token.
   Ganho direto no ICP: follow-up esquecido = deal perdido.
2. **Inbox única "Needs you / Working / Waiting"** (de Threads deles):
   aprovações + handoffs humanos + conversas aguardando resposta +
   missions rodando, agrupadas na home — hoje estão espalhados (painel de
   aprovações, sidebar de chats, missions). Só template sobre dados que já
   existem; é a evolução natural do painel de 12/dez.
3. **Anéis de uso vs PLANS na home**: % restante de mensagens/dia, tokens/
   mês, custo/mês via `check_org_limits` (limites reais de
   `aios/config.py:PLANS` — princípio da verdade). Billing page foi ligada
   em prod hoje (21/dez); anel na home fecha o ciclo "owner vê o gasto".
4. **Page rail pinável** no lugar de menu eterno: grupo de ícones
   fixável/escondível por usuário (localStorage), default enxuto. Sidebar
   já tem simples/pro + chats fold (20/dez) — falta o usuário montar o
   próprio atalho. Barato, sem backend.

### P1 — estrutura
5. **MCP real em cima do que existe**: trocar "mcp/1.0" caseiro por
   JSON-RPC MCP (streamable HTTP) reaproveitando manifest/call + tool
   approval existente; API keys com escopo por app (revogáveis) como as
   deles. Desbloqueia cliente usar Claude/Codex sobre tools AIOS.
6. **Backup model por agente**: lista ordenada em `llm_config` (troca
   automática quando principal bate limite/custo, com aviso na
   conversa). Hoje fallback é global-estático.
7. **Contrato de anexos**: declarar por canal quais tipos o host aceita
   (espelho das capabilities deles) + limites explícitos; agente recebe
   arquivo original e pode devolver arquivo ao usuário via tool. Relevante
   pra WhatsApp (áudio/documento) e uploads do dashboard.
8. **Fila visível no chat**: mensagem enviada com agente ocupado entra em
   fila editável (pausar/cancelar/reordenar) — hoje turno é opaco.
9. **Changelog público + status page**: changelog gerado de `changelog.d`/
   git log com seção "Action needed"; status simples batendo
   `/health/ready`. Confiança de ops barata, padrão deles.

### P2 — só com billing monetizado / conteúdo
10. **Referral copiando as regras anti-fraude deles** (10%/10%, crédito só
    após renovação, anual parcelado 12×, threshold, reversão em
    refund/dispute, mesmo-cartão-perde). Só faz sentido com Stripe ao vivo
    (billing_enabled foi ligado hoje, sem chaves de checkout ainda).
11. **Páginas SEO de comparação/guias**: 1 compare "AIOS gerenciado (BR,
    WhatsApp) vs OpenBot local-first" + guias de caso real (leads BR,
    atendimento), com fontes datadas e só limites reais de PLANS. Sem
    preço R$ público (decisão anti-ancoragem de 20/dez).
12. **Agente respondendo no chat do Meet**: comando na call ("pergunta pro
    agente") reusando `meet_agent` — primo pobre do `/meet` deles, cabe no
    nosso Meet sem guest externo.

### NÃO copiar
- Electron desktop, apps móveis nativos de loja, Signal E2E, VM/`boats`,
  browser/computer-use embarcado, extensão Chrome, Dynamic Island,
  "Ask about the screen", economia de créditos de mídia, spend cripto
  (NEAR): fora do ICP (atendimento WhatsApp BR gerenciado) ou risco de
  segurança incompatível — modelo deles é danger-full-access.
- SPA (Solid/React): meses de reescrita; P0/P1 entregam a mesma sensação
  dentro do Jinja atual.
- Tema por paleta JSON com live-reload e mascote animado: cosmético sem
  retorno pro ICP.

## 5. Lições de copy/estrutura (seguem válidas)

1 frase = proposta inteira; H1 de 2–4 palavras; 1 CTA primário por página.
Página responde: o que é (1 linha) → como conecta (3 passos) → o que dá pra
fazer (bullets com nomes reais) → exemplo copiável → FAQ curta → fonte/data.
Contador honesto de catálogo = confiança barata. Changelog com
"Action needed" constrói confiança de ops. Comparação nomeada, fato +
fonte datada, sem FUD.

## 6. Addendum 2026-12-21 — verificação em browser real (agent-browser)

Método: agent-browser 0.45.0, sessão própria `openbot21-*`, Chrome real.
Evidência: `/tmp/opencode/openbot21/` (7 screenshots do widget). Desta vez
o preview da home é iframe `https://openbot.run/app-preview` carregado
lazy (skeleton → app real); standalone em `/app-preview` abre o app
inteiro clicável (necessário: cliques em overlays dentro do iframe são
barrados pelas checagens de segurança do driver).

Interações verificadas (não só leitura):
- **Demo chat continua roteirizado e funcional**: digitar "What did the
  team finish so far?" + Enter → bolha enviada, resposta do Atlas
  ("Got it. I added this to Friday's launch plan…"), "1 step · 2s ·
  Trace". Detalhes novos no turno: card "Answers sent — Which channels
  should the launch use?" com opções A/B/X + Skip/Done; "Open item: you
  approve the banner in PR #418"; bloco Mermaid Preview/Code; arquivos
  `launch-plan.md` 5 KB / `social-drafts.md` 4 KB com Preview/Download/Open.
- **Rail do preview**: Agents/Dashboard/Workflows/Threads/Usage/Library/
  CRM/Email/Marketplace/Help/Settings, botão de uso com "ChatGPT usage:
  5-hour 73% left, Weekly 60% left", créditos "1,799.5", "+3 contas".
- **Threads**: H1 "Hand off the work. Come back to an answer.", composer
  "What do you want done?" com seletor Atlas, grupos **Needs you 1 /
  Working 1 / Waiting 1** — exatamente o padrão recomendado no P0-2.
- **Usage**: "$20.48 · 4 sessions · API estimate · 75.0% cache hit rate",
  "API $2.93 | plan $20.00", breakdown por provider com % do custo
  conhecido + tokens, seções Daily cost / Totals / Breakdown.
- **Marketplace in-app agora seedado** (12/dez abria em branco): "Your
  apps" (Linear, Local SQLite, Figma Off, Playwright), categorias com
  contadores (Productivity 88), busca, "Add custom"; abas Apps/Agents/Skills.
- **Settings**: abas General/Appearance/**Proactivity**/Notifications/
  Voice/Keyboard/Account (Profile, Billing, **Invite friends**, Mobile
  Connect)/This computer (App behavior, Dynamic Island, Agent dock,
  Computer Use, Updates). Painel Proactivity abre e mostra: tópicos
  Follow-ups/Alerts/Replies/Next steps/Ideas com prompts de exemplo
  ("Your quote is due at 3. Want a draft?"), seletor de servidores
  (2 of 2), aviso de que o provider revisa excertos e pode usar
  plano/créditos. Server settings ("OpenBot team"):
  Profiles/Sites/People/Members/Permissions/**MCP access**/Audit log/
  Storage/Google apps/Remote desktop/Import/Transfer/Experimental.
  Painel MCP access: "Connected apps and servers", New connection,
  "Paste the one-time invitation from a server you trust".
- **Widget "agent machine"** (canvas 1100×619 + botões-hit invisíveis
  acessíveis): trocar provider muda a expressão do mascote pixel
  (Claude→olhos verticais, Codex→olhos felizes, Gemini→corações), acende
  o LED do botão e reordena/atualiza o card "Parallel tasks"
  (Write the docs / Run the tests / Build the page). Extras no widget:
  dial "Live voice" (slider 61), cabos "Change connection · Claude →
  Linus / Codex → Grace / Gemini → Ada", relógio Routines ao vivo
  (07:58→07:59 durante o teste), "Morning brief" com sliders de
  hora/minuto, botões Sound effects e Pause animation. Ressalva: parte
  da animação é autônoma (relógio/tasks ciclam sozinhos) — o clique de
  provider foi isolado por screenshot antes/depois.
- **/app sign-in**: igual a 12/dez — só e-mail (código one-time), botão
  "Send sign-in code" habilita por formato válido (domínio com typo
  também habilita; **não cliquei em enviar**), "Invite code" no canto,
  rodapé com cadeado "Your chats and files stay on the computer…".
- **Pricing é calculadora viva** (reconfirmado): toggles
  Monthly/Yearly + EUR/USD/PLN/BRL recalculam com dígitos animados.
  BRL: Yearly total **R$348/mês billed yearly**; Monthly **R$435/mês**
  (exatamente 348/0,8). Quirk: no modo Monthly as linhas da soma ainda
  dizem "Yearly discount (20%)" — label não acompanha o toggle, mas os
  totais estão consistentes.

Conclusão do addendum: nada em §4 muda. Reforça P0-1 (Proactivity é
produto acabado, não só README), P0-2 (Threads = inbox única já
usável no preview) e P1-5 (MCP access é aba real de server settings).

## 7. Veredito

OpenBot continua sendo o benchmark de "simples mas útil" pra multi-agente
local de desenvolvedor. Pro AIOS, o delta que importa em 21/dez é
**proatividade com prazo + inbox única + visibilidade de uso** — os três
atacam o ICP real (dono vê pouco, follow-up se perde, gasto invisível).
O resto é P1/P2 ou fora do ICP. Nada de código deles (PolyForm).
