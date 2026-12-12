# OpenBot (openbot.run) — análise completa + o que dá pra usar no AIOS

Data: 2026-12-12. Fontes: site openbot.run (home, pricing, teams, news,
guides, providers, marketplace, changelog — crawl sitemap 416 URLs EN),
repo público github.com/nightly-labs/openbot (árvore completa 14.438
arquivos + README + docs/architecture/* + renderer source).

**Licença: PolyForm Noncommercial 1.0.** Código NÃO pode ser copiado pra
produto comercial. Copiar padrões/ideias/layout/copy curto — nunca código,
assets ou textos longos.

## 1. O que é

- Workspace local-first de "AI teammates": não treina modelo, roda CLIs
  de terceiros (Codex, Claude Code, Grok, Gemini/Antigravity, OpenCode,
  Cursor, Cline, Kimi, Devin, Copilot, Mistral Vibe, Hermes via ACP,
  Muse, Pi, Mercury/Inception) + endpoint OpenAI-compatible/Ollama/
  LM Studio + qualquer agente ACP custom.
- Cada agente: workspace próprio em disco, conversa persistente, fila
  FIFO, memória, skills, routines, browser próprio. Agentes mandam
  mensagem entre si (mailbox), trabalham em canais compartilhados com
  1 task owner e delegação explícita.
- 16,4k stars, 1.6k forks, release quase diária (v0.88.0 em 10/dez,
  147 releases desde ago/2026).
- Superfícies: Electron desktop (mac/win/linux), web client em
  openbot.run/app, iOS/Android, Chrome extension, Slack app, status
  page. Stack: Bun workspace, SolidJS + Tailwind, packages/ui
  compartilhado entre desktop/web/storybook, Cloudflare Workers+D1
  (conta/billing), Signal service E2E pro remote, "boats" = VM de
  hosted server.

## 2. Site público (UI/marketing) — anatomia

### Header fixo, 5 mega-menus
News / Guides / Compare / Plugins / Resources. Cada painel: item
"Latest" com data + 3 itens recentes + tagline de 1 linha ("What
shipped, and why it matters." / "How OpenBot differs…"). Direita:
For Teams, Pricing, botão primário Download + ghost App.
Plugins menu lista 6 apps com logo+1-liner. Resources: Download,
Changelog, Discord, Docs, Brand, Status + frase "source code on GitHub".

### Home (seções, nesta ordem)
1. Pill "NEW · Available on macOS Windows Linux iOS Android", H1 curto
   "Meet OpenBot", subtítulo de 1 frase com o benefício inteiro,
   CTA primário detecta o SO (Download for macOS) + ghost Contact.
2. **Preview interativo do app**: roda a UI real (mesmo @openbot/ui)
   com runtime mockado e cenas roteirizadas (landing-demo.ts):
   digitar/streaming de resposta, agente trocando mensagem com outro,
   prompt de aprovação clicável — sensação de produto vivo sem backend.
3. "Your agents work together." + grid honeycomb de avatares de agentes
   (efeito visual de "muitos agentes vivos").
4. "What OpenBot does" — 6 cards, título+2 linhas cada: agents as team,
   use your AI plan, stored on your computer, workflows, multiplayer,
   change provider keep agent.
5. Card Free $0 (3 bullets) ao lado de "OpenBot for Teams" (4 itens
   numerados). Preço-âncora zero explícito.
6. FAQ acordeão, respostas curtas (preço, open source, planos, modelos,
   limite de plano, como começar, dados, SO, segurança).
7. "Compare OpenBot" — fileira de 11 páginas vs concorrente com logos.
8. Download — 1 card por plataforma (macOS arm/intel, Windows, Linux
   AppImage, iPhone, Android+APK, Chrome) com requisito em 1 linha.
9. CTA final + footer-sitemap gigante (Product/Resources/Providers/
   Compare) + 9 redes sociais.

### Templates de página (padrão repetido = máquina de SEO)
- **Provider** (13): setup em 3 passos numerados → "What OpenBot adds"
  (6 bullets) → tabela "official apps" → lista "every plan an agent
  can use" → FAQ → **Sources com data de checagem** → cards dos demais
  providers.
- **Plugin/app** (267): logo, 1-liner, deep link duplo
  `openbot://plugins/x` + `/app?plugin=x`, seção "What an agent can
  do" enumera tools do MCP server, "How to connect" 3 passos, 3
  example prompts com ícone, tabela Information (dev, categoria,
  versão, site, privacidade, termos), FAQ, Sources datadas.
- **Marketplace list** (267 apps + 41 skills + 29 agents curados):
  tabs Agents/Skills/Apps, chips de filtro por tag, contador honesto
  "Apps shown: 267 of 267", card = categoria·vendor·versão / nome /
  1-liner.
- **News/Guides/Compare**: artigo com arte em gradiente no topo,
  autor+data, cards "More from OpenBot" no fim, CTA único repetido.
- **Changelog**: rail sticky por mês→versão, toggle Desktop&web/Mobile,
  release = New/Improved/Fixed + "Action needed after you upgrade".
- **Pricing**: toggle Monthly/Yearly + moeda (EUR/USD/PLN/BRL); separa
  Hosted server (Starter €24, Standard €40, Pro €80 /mês anual) de
  License (€0/7,20/18) com calculadora "Your plan" somando itens e
  descontos ao vivo; Enterprise = contact.
- i18n: 15 locales completos (pt incluso), 416 URLs EN.

## 3. App (a UI "simples mas útil") — anatomia

### Shell (WorkspaceShell + layout.tsx)
Esquerda→direita: **server rail** (coluna de ícones de servidores,
alternável rail/menu) · **sidebar de chats** (largura redimensionável
persistida, colapsa, fecha, auto-compacta quando faltar largura pro
chat) · **painel central** (um modo por vez: chat do agente | canal |
DM com pessoa | setup de agente | tasks) · **side panel** opcional
(browser/files) · **page rail** de ícones fixáveis à direita.
Tudo lazy-loaded com preload em hover/focus do botão. Back = histórico
de chats/páginas (seta na sidebar volta 1 view).

### Page rail (o que substitui menu de módulos)
Entrada pinável: Dashboard, Tasks, Workflows, Usage, Library, CRM,
Email (default pinned), Marketplace, Memory… Usuário fixa/esconde;
storage local. Usage = anéis de % restante do plano do provider com
tick de ritmo (pace), popover no hover com detalhe por janela.
Ou seja: módulo vira página de ícone, não item de menu textual eterno.

### Sidebar = chat-first (a diferença central vs AIOS)
- Seções/folders custom, drag-reorder, pin e pin-em-folder de agentes
  e canais; ordenação default "unread-group".
- Linha do agente: avatar, nome, estado (working/waiting/unread),
  dot de presença de pessoas, threads/tasks filhas aninhadas.
- Agente oculto/mudo/pausado pelo usuário ≠ deletado (some da lista,
  perguntas/aprovações dele ainda furam pro Dynamic Island).
- Cards promocionais dispensáveis embaixo (mobile app, Chrome ext,
  comunidade, Wrapped) + alert cards (update do servidor, storage,
  máquina).
- Busca global (atalho) sobre agents/messages/channels/tasks
  incluindo side threads; resultado salta pra mensagem exata.

### Chat do agente (Conversation*)
- Header: avatar/nome/modelo inline; toggles de painel.
- Timeline por turnos: **steps recolhidos acima da resposta**
  (thinking+tools em lista colapsável, "Working… 42s"), depois a
  resposta em bolha (regra explícita: resposta de agente sempre em
  bolha). Itens especiais: plan, subagents, memory-changes,
  agent-exchange (troca agente↔agente visível).
- Tudo acionável vira **card na conversa**: pergunta (múltipla
  escolha), aprovação Approve/Deny (só o dono da requisição responde
  fora do app), routine run, webhook, MCP sign-in, sugestão de
  skill/marketplace (dispensável), pagamento NEAR, credits-hold
  (mostra custo+saldo+Confirm antes de gastar), vault de segredo
  (agente recebe só o nome, nunca o valor), browser takeover.
- Render inline: chart/diagrama/página que o agente escreve aparece
  desenhado na conversa, não como texto técnico.
- Side thread: citar mensagem (Quote/Explain/Improve) abre thread
  lateral com composer+fila próprios, sem poluir o chat principal.
- Composer: editor rico, draft por agente persistido, `$` abre lista
  de skills, `/model` troca modelo, paste/drop de arquivo = chip,
  atalho de envio configurável. Fila visível: mensagem em iteration
  entra na fila FIFO editável (pausa/retoma/cancela/reordena) e
  mensagens do mesmo usuário durante turno podem mergear.
- Confirmação de envio: sem ACK em ~10s vira "Not confirmed" com
  Edit/Dismiss. Streaming reconciliado (sem duplicar texto).
- Voz: dictation, talk-mode (push-to-talk), live voice (Gemini/Codex),
  voz por agente, encerra ao trocar de chat.

### Setup/Settings do agente
- Criação **prompt-first**: descreve o trabalho → chips de sugestão
  (FIRST_AGENT_SUGGESTIONS) → revisão por seção antes de salvar
  (instruções editáveis, avatar, provider/modelo/effort/conta).
  Provider pode ser baixado/conectado dentro do próprio form.
- Settings por seção: Instructions, Memories, Skills, Routines,
  Session (modelo + **cadeia de backup models** quando o plano bate
  no limite, múltiplas contas pool, % de auto-compaction de contexto,
  browser, computer-use, voz, nível de notificação, hidden/muted,
  Local scripts).
- Ações: duplicar (por seção), deletar com undo-toast, importar zip
  (Grok Bot/Hermes: nome/instruções/avatar/skills/routines/memórias;
  histórico vira memória, arquivos vão pra `imported/`).

### Canais + messaging connections
- Canal = sala com pessoas+agentes, 1 dono de task, delegação
  explícita, controles Stop/Resume/Reassign/Archive/Restore,
  memória do canal, routines do canal, folders na sidebar.
  Agente pode ler histórico com janela limitada por requisição
  (ex.: daily audit não vê threads privadas).
- Slack/Discord/Telegram/WhatsApp: 1 agente "Orchestrator" por
  plataforma roteia pro melhor agente; thread = conversa; reações
  👀 (chegou) → ✅/❌/⏹ (fim); "Working on it…" substituída pela
  resposta; aprovação com botões só pro autor; `stop` cancela;
  WhatsApp oficial via Agent Platform (paralelo: 1 key = 1 agente
  respondente, até 5) ou legacy QR device.

### Páginas (page rail)
- **Dashboard**: páginas HTML custom (agente/usuário constrói),
  abas próprias, card de chat embutido na página com model picker.
- **Workflows**: canvas nós/arestas + chat de builder do lado —
  o builder move um cursor animado entre steps que altera (cursor
  colorido secundário quando mexe em step distante); steps de
  aprovação esperam a run atual; histórico de runs.
- **Tasks**: tasks do agente com threads.
- **Usage**: % por provider/janela, pace, e cálculo "quanto seu
  plano economiza vs API" (editável por provider, ocultável).
- **Library/Files**: storage do servidor + Shared Tables (SQL que
  agentes compartilham).
- **CRM** e **Email**: existem (email multi-mailbox Gmail etc.,
  default mailbox). Mais genéricos que os nossos.
- **Marketplace** (modal + sidebar): Apps = 267 MCP plugins com
  sign-in no browser do host; Skills = pasta SKILL.md, campo
  `example-prompt` no frontmatter, botão **Try skill** anexa ao
  draft (não envia); Agents = 29 templates curados instaláveis.
  Local skills: agente cria via tool `create_skill`, biblioteca local
  versionada (revisão exige versão lida; cópia instalada só atualiza
  por chip Update; arquivo modificado é protegido).

### Browser / Computer Use / extras
Browser embutido persistente por agente (CDP): tabs visíveis em
qualquer cliente, full view, pin de nota em elemento, form de
segredo, mensagem de notas da página pro agente, takeover com barra
"Take over → I'm done" (também na Chrome extension, que roda agentes
ao lado de qualquer página e responde @OpenBot no X). Computer Use
via cua-driver (mac/win/linux) e remote desktop. Agent Dock = chat
flutuante sobre outros apps com paste de arquivos. Dynamic Island
(mac) = fila "needs me" acionável fora do app. Sons de conclusão/
ação, níveis de notificação ("Needs me" etc.) por agente. Wrapped
anual animado. Referral por créditos. Créditos = moeda pra mídia
gerada (imagem/vídeo de vários modelos, preço por item no chat).

### Providers/routing (backend)
CLI gerenciado/pinado com download in-app ou uso do instalado
(override por env), detecção de Ollama/LM Studio, endpoints
custom, ACP genérico; múltiplas contas por provider + pool; troca
de provider mantém workspace+conversa; limite de plano → backup
model em outra conta; compaction automática; push quando conta
atinge limite. Segurança oposta à nossa: agents rodam
`danger-full-access` + `approvalPolicy: never` após 1 consentimento.

### Routines (backend, item mais copiável)
Schedule/webhook/script/local-script trigger; **check script**:
script determinístico roda antes — saída `{"wakeAgent": false}` =
run succeeded sem turn, sem custo de modelo, sem mensagem no chat.
**Quiet runs**: `routine_no_update`/`[[no-update]]` = fim silencioso
(sem notificação, sem unread, sem sujar preview). Falha declara
motivo via tool. Local scripts API loopback com token 0600, rate
limit por agente, CLI `openbot-cli` com exit codes semânticos.

## 4. Sistema visual (app + site)

Tokens em packages/brand; app mapeia paleta JSON (12 cores nomeadas:
canvas/frame/sidebar/surface/text/textMuted/border/accent/
accentForeground/success/warning/danger) → ~40 vars com color-mix
(tints 5–45%). Dark padrão: canvas #1a1a1a, frame #0d0d0d, surface
#212121, raised #242424, bordas white 8–18%, radius grouped 16px,
glass overlay 92%. Fonte única Inter Variable 100–900. Simplicidade
vem de: 1 acento, hairline borders (sem card-dentro-de-card),
listas agrupadas estilo iOS Settings, pill ativa sobre barra
rebaixada, avatar+nome em tudo, status como dot/badge/cor — texto
de estado quase nunca escrito. Paleta customizável por arquivo JSON
na pasta de dados com live-reload; logo colorizável; bolha/backdrop
do chat configuráveis. Motion: popovers 250ms/75ms, tooltips sem
flash, reduced-motion respeitado (logo pisca/olha em loop — fofura
dispensável).

## 5. Mapa vs AIOS hoje

### AIOS já tem mais forte (não copiar OpenBot aqui)
CRM completo (service unificado, deal desk, contratos, import),
funis/leads, WhatsApp atendimento (instâncias, templates, risco,
handover humano), times BR com presets/hire/autoscale/manager,
aprovações+autonomia com caps cumulativos e HITL, missions/business
runs com evidência, billing por PLANS real (aios/config.py +
check_org_limits), analytics, cost calculator, ARVO, voz (pixor-only
por decisão), PWA instalável com banner/offline (deployado).

### AIOS tem mais fraco / fino
Sidebar de módulos fixos com ~30 itens em 2 modos (simples/pro já
existe em base.html — bom começo, mas modo pro é despejo de páginas);
`agent_form.html` 104KB monolito vs setup prompt-first por seção;
conversas = página lista+detalhe separadas, não chat-first;
`skills.html` 2KB e `connectors.html` 3KB vs biblioteca+marketplace;
settings página única 18KB vs modal por abas; workflows sem canvas
de builder (automations = lista; canvas existe só em teams_map);
sem busca global; sem estado/unread/waiting na navegação; site =
index.html único 107KB, sem preview, sem pricing (só calculadora),
sem changelog/news/guides; routines sem quiet/check-script.

### AIOS não tem
Agente-como-conversa na sidebar com pins/folders; agent dock e
dynamic island; side threads por citação; fila de mensagens visível
editável no chat; browser embutido controlável + computer use;
multi-provider por agente com backup automático e contas pool
(localmente modelo é por agente via model_select, sem cadeia);
marketplace instalável; email dedicado por agente; shared tables;
créditos de mídia com aprovação de gasto inline; apps nativos
mobile/desktop e extension (só PWA); tema por paleta JSON.

## 6. Recomendação — o que importar, por ordem (padrões, não código)

### P0 — maior ganho de simplicidade, custo baixo/médio
1. **Sidebar chat-first**: seção fixa no topo de base.html com
   agentes/atendentes como conversas (avatar, dot de estado, badge
   unread, badge "precisa de você" pra aprovação/pergunta
   pendente), pins no topo; navegação de módulos vira seção
   recolhível abaixo. Reusa conversations/approvals que já existem.
2. **Busca global (Ctrl+K)**: modal único sobre conversas, mensagens,
   agentes, deals CRM, arquivos; Enter salta pra entidade.
3. **Preview interativo na home**: widget estático em website/index.html
   com chat mockado roteirizado (typing→resposta→card de aprovação),
   zero backend. Mesmo truque do landing-demo deles, ~150 linhas JS.
4. **Página de planos honesta**: gerar de PLANS (agentes/times/
   msgs/dia/tokens/mês/canais por plano) — preço monetário só se
   existir em billing/Stripe (stripe_price_* pode estar vazio:
   não inventar R$, princípio da verdade). Toggle mensal/anual só
   com preço real.
5. **Cards acionáveis + steps recolhidos no conversation_detail**:
   `<details>` de steps/tool-calls acima da resposta; pergunta e
   aprovação como card inline (já temos approvals — só mudar a forma).
6. **Marketplace sobre o que já temos**: página única com abas
   Agentes (nossos 8+ presets de time como templates instaláveis),
   Skills (skills.py já existe; adicionar example-prompt + botão
   "Testar" que pré-preenche o form/draft sem enviar), Apps/
   Conectores (substituir connectors.html 3KB por cards com
   categoria/vendor/versão/1-liner + conectar).
7. **Routines quiet + check script**: gate determinístico
   pré-turno (script retorna não-acordar = run ok silenciosa) e
   token/tool de "sem novidade" que não notifica nem marca unread.

### P1 — estrutura que imita o page-rail deles
8. **Page rail pinável** em vez de menu eterno: ícones à direita (ou
   grupo pinável na sidebar) com pin/hide persistido; default enxuto.
9. **Agent dock**: botão flutuante "Perguntar" no dashboard abrindo
   modal de chat rápido com qualquer agente (chips de arquivo,
   draft por agente em localStorage).
10. **Settings em abas** (mesma página, abas JS): Geral/Aparência/
    Notificações/Teclado/Conta/Cobrança — espelha settings-tabs deles
    sem virar SPA.
11. **Backup model por agente**: lista ordenada de fallback em
    model_select (troca automática com aviso na conversa quando o
    principal atinge limite/custo).
12. **Anéis de uso na home do dashboard**: % restante de cada limite
    de PLANS via check_org_limits (msgs/tokens/custo) com popover.
13. **Fila visível no chat**: enviar enquanto agente ocupado entra
    em lista editável (cancelar/reordenar) — hoje turno é opaco.
14. **Paleta por variáveis**: já usamos CSS vars; adicionar 2–3
    paletas nomeadas (dark padrão deles como referência de token) +
    toggle persistido. Sem editor de paleta completo.

### P2 / não fazer
- Electron desktop, apps móveis nativos, Signal E2E, VM hosted,
  browser/computer-use, extensão Chrome, dynamic island, economia
  de créditos de mídia, spend cripto (NEAR): fora do ICP
  (atendimento WhatsApp BR) ou risco de segurança incompatível com
  nossa governança HITL — o modelo deles é danger-full-access.
- Reescrita SPA (Solid/React): ganho de fluidez, custo de meses;
  o P0/P1 entrega 80% da sensação de simplicidade dentro do Jinja.

## 7. Lições de copy/estrutura de página

- 1 frase = proposta inteira; H1 de 2–4 palavras; 1 CTA primário.
- Toda página responde: o que é (1 linha) → como conecta (3 passos)
  → o que dá pra fazer (bullets com tool names) → exemplo pronto
  (prompt copiável) → FAQ curta → fonte/data.
- Contador honesto de catálogo ("267 of 267") = confiança barata.
- Changelog público com "Action needed" constrói confiança de ops.
- Comparação vs concorrente nomeado, sem FUD: tabela de fatos +
  fontes datadas.

## 8. Addendum 2026-12-12 — verificação em browser real (agent-browser)

Método: agent-browser 0.45.0 instalado local em /tmp/opencode/ab
(npm global sem permissão; Chrome já cacheado em ~/.agent-browser),
launch com `--no-sandbox` (AppArmor bloqueia user namespaces — mesma
nota do README deles). Evidência em /tmp/opencode/openbot-browser/
(snapshots @eN + 20 screenshots). Preview da home é iframe
`https://openbot.run/app-preview` (descoberto via eval no src);
standalone abre o app inteiro clicável.

### Interações verificadas (não só leitura de código)
- **Demo chat funciona**: digitar "What did the team finish so far?"
  + Enter → bolha enviada no topo da conversa, resposta roteirizada
  do Atlas ("Got it. I added this to Friday's launch plan…") e item
  novo na navegação "In this chat" (outline lateral da conversa).
- **Rail do preview é real**: Agents/Dashboard/Workflows/Threads/
  Usage/Library/CRM/Email/Marketplace/Help/Settings clicam e trocam
  a página. Exceções honestas: **CRM abre vazio ("No customers yet")**
  e **Marketplace in-app abre em branco** no preview — mock não seedado.
- **Pricing é calculadora viva**: radios Monthly/Yearly (−20%) e
  EUR/USD/PLN/BRL recalculam na hora com animação de dígitos;
  Monthly+BRL → Starter R$180, Standard R$300, Pro R$600/mês;
  licença Starter R$37,80, Team R$135 (+R$81/membro extra).
  Tiers de servidor e de licença são seleções independentes.
- **/app**: sign-in só por e-mail (código one-time); botão desabilita
  até parecer válido (testado com `pixor@gmial.com` desabilitando/
  habilitando sem enviar nada). Layout: coluna centrada, logo+nome,
  input, rodapé com cadeado "Your chats and files stay on the
  computer that runs OpenBot" + Terms/Privacy; "Invite code" no
  canto inferior esquerdo; idioma no superior direito.
- Mega-menus abrem no **hover** (News expande com Latest + 3 itens +
  All news). Filtro Coding do Marketplace filtra a lista de verdade.
- Mobile (emulação iPhone 14): nav vira botão hambúrguer redondo,
  download vira "Download on the App Store" (device-aware como no
  desktop), CTAs full-width empilhados, pill NEW lista cada SO com ícone.

### Detalhes visuais corrigidos/adicionados às seções 2–4
- Header é **pílula flutuante** inset (blur escuro, borda hairline);
  em subpáginas o nav central vira pílula própria dentro do bar.
- H1 da home tem o logo **como elemento inline da palavra**
  ("Meet [logo] OpenBot"), com animação de piscar/olhar ao redor.
  Subtítulo embute mini-logos dos providers junto aos nomes.
- Botão de download é **split-button** (principal + chevron de
  plataforma) e muda por SO/dispositivo detectado.
- Hero de /teams: fundo em grade de papel, pill com anel em
  gradiente + 3 avatares, e **cursores multiplayer rotulados**
  ("Ada" lilás, "Grace" amarelo, "Linus" verde) flutuando no H1.
- Cards do Marketplace web são **art-first**: tile de gradiente
  grande com logo gigante do vendor centrado (Canva, Linear…),
  texto só abaixo/depois.
- Pricing: banner "Personal use is free" com borda superior em
  gradiente, toggles segmentados em pílula (ativo branco), selos
  verdes "−20% yearly", painéis com glow magenta na borda.

### App — detalhes que só o browser mostrou
- Bolha do usuário: **laranja, à direita**; bolha do agente escura à
  esquerda. Reações (🚀🔥👏) aparecem sobre a própria bolha; ações
  de hover (reagir/responder/mais) à direita das bolhas.
- Meta do turno logo acima da resposta: "3 steps · Memory: 1 saved
  21s ›" + botão "Trace" separado. Preview de arquivo abre painel
  com abas Preview/Code ao lado do chat.
- Composer é pílula completa: "+" à esquerda; direita tem anel de
  contexto %, waveform (dictation), microfone e botão enviar
  redondo branco com seta ↑.
- Base do rail: "+4" (contas), pílula lilás de créditos "1,799"
  (popover: toggle "Ask when credits are needed" ON, "Move
  credits", "What are credits?"), Marketplace (loja), Help `?`,
  Settings (engrenagem, tooltip ao hover), avatar-logo no rodapé.
- **Usage**: cards de preço de plano por provider no topo
  (SuperGrok $30/mês, ChatGPT Plus $20, Google AI Pro $19,99,
  Claude Pro $20) com "API $X vs plan $Y"; total "$20.48 · 4
  sessions · API estimate · 75.0% cache hit rate"; linhas por
  provider com "% of known cost · tokens"; gráfico Daily cost em
  barras empilhadas coloridas por provider; seletores Agent/Metric/
  Period (30 days); tabela Usage by agent com coluna de cache hit.
- **Workflows**: canvas em dot-grid; "Start from a template" com
  cards que mostram mini-diagrama de nós coloridos (trigger laranja
  → verde → …) + nome + descrição de 1 linha com horário/condição.
- **Email**: 3 painéis — pastas (Sent/Archive + Clients, Lumen [1],
  Invoices, Travel), Tags com dots coloridos (Follow up/Urgent/
  Waiting, "+" pra criar), lista de threads (tiles de iniciais
  coloridos, hora azul se não lida, chips de tag), leitura com
  assinatura e barra de compose (mic, anexo, varinha, template,
  assinatura, seletor de remetente hello@…, Send desabilitado).
  Conta/mailbox no rodapé da coluna de pastas.
- **Dashboard ("Needs you")**: página custom com meta
  "Next update 1:11 PM · Updated 12 minutes ago", frase-resumo,
  4 KPI cards (Waiting for you em vermelho / Open invoices $18,420
  com delta verde / Replies sent / Calls today), painel "Needs
  your OK" com linhas de decisão e **2 pills de ação por item**
  (primária branca), painel "Done this week" com checklist.
  É a home ideal que buscávamos: número grande + decisão pendente
  com ação inline, sem navegar pra outra página.
- **Threads**: inbox de hand-offs com composer centrado (seletor de
  agente "Atlas ⌄" + placeholder "What do you want done?") e
  grupos por estado: Needs you / Working / Waiting. Sidebar de
  chats continua visível à esquerda (seções Launch/Research,
  linhas com tile de avatar colorido, chip de papel, hora, preview).
- **Settings**: overlay com busca de settings no topo esquerdo,
  abas agrupadas com labels muted ("Account", "This computer"),
  entrada "OpenBot team server settings ›" separando pessoal de
  servidor, e linhas agrupadas título+descrição+controle à direita
  (select em pílula escura, toggles iOS — ON em azul, não lilás).
  Seções: Conversations (Send shortcut, Sort chats, Show agent
  steps, Compact message actions, Open external links in),
  Permissions…

### Reforço nas recomendações do §6
- P0-1/P0-5 ganham referência concreta: padrão "Needs you"
  (KPI + fila de decisões com 2 ações inline) cabe direto na home
  do dashboard AIOS e nas aprovações — sem SPA.
- Novo candidato P1 a partir de Threads: inbox única de hand-offs/
  missões agrupada por Needs you / Working / Waiting, com composer
  "o que fazer?" no topo delegando pro agente certo — mapa natural
  pras nossas missions + approvals + conversations pendentes.

## 9. Implementação P0 (2026-12-12, owner "Go") — lado dashboard entregue

Owner aprovou o veredito "copiar padrões, não a forma do produto".
Entregue no stack Jinja atual (sem SPA, sem Electron):

- **Sidebar chat-first** (`base.html` + `GET /dashboard/sidebar/chats`):
  seção Conversas no topo das duas visões (simples/pro), últimas 8
  conversas com avatar-inicial, nome do agente, prévia, hora, dot
  âmbar "precisa de você" (handover humano, perguntas sem resposta
  ou aprovação pendente na conversa) e badge de aprovações pendentes
  no rótulo. Polling 30s. Some na sidebar colapsada, como o resto.
- **Ctrl+K** (`base.html` + `GET /dashboard/search`): overlay com
  busca em agentes, conversas (por contato e por conteúdo das
  mensagens), negócios CRM e arquivos; Enter abre o 1º resultado.
- **"Precisa de você"** (`dashboard_home` → `needs_you`):
  aprovações pendentes da org com Aprovar/Rejeitar inline nos dois
  homes (pro: painel "Precisa de você"; simples: "Precisa da sua
  aprovação"), mais contadores de handover/perguntas sem resposta.
  As decisões usam as rotas dashboard existentes (mesma autoridade
  da fila de aprovações).
- **Steps no chat** (`conversation_detail.html`): `tool_calls` e
  `tool_results` da mensagem viram `<details>` recolhidos ("N
  passo(s) do agente — ferramentas usadas") acima do timestamp,
  sem mudar o layout das bolhas.
- **Marketplace** (`/dashboard/marketplace`): sobre ativos reais —
  9 presets de time (instala via `preset-install`, respeita cota e
  reuse), skills da org (uso/contador/tags, link pro skill.md) e
  conectores que já existem (WhatsApp/Evolution, canais, import
  CRM, arquivos). Sem catálogo inventado.
- **Quiet routines** (`aios/core/routine_quiet.py`): token exato
  `[[no-update]]`/`[SILENT]` como resposta inteira = run silenciosa.
  Fiação real: `render_event_instruction` oferece a saída;
  `proactive_event_job` NÃO publica `agent.proactive_completed`
  quando quiet (downstream não acorda por no-op);
  `workflow_run_job` zera outputs quiet (nós seguintes não ecoam o
  token) e o motor de workflow instrui os agentes do nó. Check
  pré-turno determinístico já existe como `node.condition` nos
  workflows — não foi criado executor de shell novo (segurança).
- **Website (preview interativo + seção de planos)**: implementado
  e depois **sobrescrito pela sessão paralela de public web chat**,
  que substituiu `website/index.html` (12:10) por landing própria
  ("Fale com a Pixor"). Fatia adiada de propósito pra não disputar
  o arquivo; reaplicar os dois blocos quando a landing assentar.
  Os limites de planos seguem em `aios/config.py:PLANS` (fonte).
- Testes: `tests/test_openbot_p0_ui.py` 8✓ (quiet helper, instrução,
  sidebar/search JSON, marketplace, home nas duas visões, steps);
  regressão events/routines/hrefs/workflows 79✓; ruff limpo nos
  arquivos novos (1 erro pré-existente em app.py fora dos hunks).
  Smoke visual local (server isolado :8907, DB temporário):
  screenshots em /tmp/opencode/openbot-browser/smoke-*.png.
- Commit por pathspec: `aios/tasks/jobs.py` entrou **só com os 3
  hunks** de quiet (sessão paralela tem hunks de public web chat no
  mesmo arquivo — preservados fora do commit). Deploy do app via
  Coolify manual pós-push; **website NÃO deployado** nesta rodada
  (landing paralela inacabada).
