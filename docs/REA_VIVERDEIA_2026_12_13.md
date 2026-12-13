# REA vs Viver de IA sales machine (public) — mapped to AIOS Sales Coach build

Date: 2026-12-13. Scope: `https://viverdeia.ai/` + Segredos da Escala ep.180
page (logged-out, public) + public web sources below. No credentials used.
Spec input for AIOS Sales Coach (call analysis + objection drills).

## Verdict up front

- **REA ran successfully** on both pages (launch-mode
  `capture-browser-scenario`, Chromium 159, completeness `complete`).
- The "sales coach call" is **not a public product page** — homepage has zero
  "coach" mentions **[REA-observed]**. It is Viver de IA's *internal sales
  machine*, described publicly in the ep.180 episode page **[REA-observed as
  published claims]** and Zoho podcast **[docs-observed]**:
  1. **Collective calls**: 5–10 companies of the same profile per call, with
     the best-converting seller for that niche; an AI builds the script in
     real time from **8,000 hours of recorded meetings**.
  2. **Morning error simulations**: sellers' real errors become AI
     simulations every morning; **whoever scores below 8 (of 10) does not
     receive calls**.
  3. ~400 bookings/day, show rate 22%→46%, meeting→sale cycle ~3 days;
     WhatsApp agent "Nina" confirms meetings + sends segment cases.
- AIOS today: Meet exists (video + bot transcript shell), STT **off** (no
  key, owner decision), no call analysis, no drills → build spec §4.

## Evidence labels

| Label | Meaning |
|---|---|
| `[REA-observed]` | Directly returned by REA (Appendix A) or published copy captured by it. |
| `[docs-observed]` | Public web sources fetched (Appendix B). |
| `[unknown]` | Not established publicly. |

## 1. Viver de IA platform surface (homepage) `[REA-observed]`

- Nav: Plataforma, Mentorias, Soluções, Formações, Comunidade, Builder,
  Consultor IA, Cases, Planos, Blog, Extensões, Entrar.
- H1: "A plataforma B2B para implementar Inteligência Artificial na sua
  empresa." Pillars: Consultor IA / Soluções / Mentorias / Formações /
  Comunidade / AI Builder.
- Plans (3): Faça sozinho / Fazemos com você / Fazemos para você
  (Starter/Pro/Enterprise framing).
- Proof: "O Viver de IA em números reais", numbered metric stat cards
  (agent-browser snapshot showed stat placeholders), video testimonials.

## 2. The sales machine (episode page) `[REA-observed]` published claims

Verbatim claims captured (translation mine in brackets):
- "Cada call junta de 5 a 10 empresas do mesmo perfil com o vendedor que
  mais converte naquele nicho, e uma IA monta o roteiro em tempo real a
  partir de 8.000 horas de reuniões gravadas." [collective calls + realtime
  AI script from 8,000h recordings]
- "Os erros dos vendedores viram simulações com IA toda manhã, e quem não
  tira nota acima de 8 não recebe call." [errors → morning AI simulations;
  score >8 gate]
- "um agente de IA no WhatsApp, a Nina, confirma a reunião e manda cases do
  segmento do lead. São cerca de 400 agendamentos por dia, e o show rate
  subiu de 22% para 46%." [Nina agent]
- "Da reunião à venda, o ciclo médio é de 3 dias."
- Zoho "Vamos de Vendas #75" chapter list includes "AI as a real-time
  performance coach" **[docs-observed]** — coach feedback during the call,
  not only after.

Internal thresholds, exact scoring rubric, simulation persona design:
`[unknown]` (not public).

## 3. AIOS today (mapped)

| Capability | AIOS | Source |
|---|---|---|
| Video calls + bot participant | DONE | `aios/api/meet.py`, `core/meet_agent.py` |
| Call transcript (STT) | PARTIAL (off: no STT key) | `core/voice.transcribe_audio` unconfigured in prod |
| Post-call summary + tasks | DONE (no segments until STT on) | `meet_agent.post_meeting` |
| Collective calls (multi-prospect room) | PARTIAL (room admits many guests; no cohort/script logic) | Meet rooms |
| Call scoring/coaching analysis | MISSING | §4.1 |
| Objection simulation drills + ≥8 gate | MISSING | §4.2 |
| Realtime script/coach during call | MISSING (possible via bot + panel later) | §5 |

## 4. Build spec → AIOS Sales Coach v1

- **4.1 Analyze**: dashboard `/dashboard/coach` — paste transcript or pick
  an ended Meet session → LLM structured analysis (scores per dimension,
  objections detected + handling, errors, wins, next steps) → `CoachReport`
  + action items as `PersonalTask`s. Works today on pasted text (no STT
  dependency); session picker lights up when STT key is added.
- **4.2 Drill**: objection roleplay vs AI prospect (types: preço, timing,
  concorrente, "vou pensar", sem objeção) in chat; finish → coach grade
  (0–10) with ≥8 "liberado" gate badge, persisted in `CoachDrill`.
- **4.3 Limits**: `check_org_limits` gate on analyze/drill messages;
  scores are coaching signals, never sold as certified metrics.

Explicitly out of v1: realtime in-call script coaching (bot panel feed),
collective-call orchestration (grouping companies/sellers), Nina-style
WhatsApp confirmation agent (secretary + WhatsApp infra already exist —
compose later), audio upload transcription (needs STT key decision).

## Appendix A — REA run log

Env: repo pixor_aios, `node rea/scripts/rea.mjs` (rea@7.0.0), Node v24.22.3,
existing Chrome 159.0.8154.59. Scratch `/tmp/opencode/rea-viver/`.

1. `capture-browser-scenario` home (`https://viverdeia.ai/`, wait 6s,
   dom/accessibility/url/screenshot) → exit 0, 10,819 ms, completeness
   complete; accessibility 17,791 chars sha256 `958d7b09…`; evidence
   `ev_3117dc42…` (bundle ff30bad0…). Headings inventoried §1.
2. Same for episode page (12,819 ms, complete; 27,436 chars sha256
   `5973467b…`; `ev_dd4203ad…`, bundle f0187a5d…). Claims §2 extracted
   verbatim from `Sobre este episódio` paragraphs.
3. agent-browser (owner-requested) navigated homepage interactively:
   nav/merges enumerated; text scan: "coach" 0×, "vendas" 2× on homepage.

## Appendix B — Sources

- REA runs above (local clone unmodified).
- Segredos da Escala ep.180 page (also REA-captured).
- Zoho CRM "Vamos de Vendas #75" chapter list (websearch result):
  "AI as a real-time performance coach" segment.
- eesier.com.br concorrentes review snippet on recorded calls + objection
  simulation (corroboration unattributed — treated as secondary).
