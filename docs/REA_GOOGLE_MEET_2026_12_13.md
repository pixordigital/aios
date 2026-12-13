# REA vs Google Meet (logged-out) — ease/interaction spec mapped to AIOS Meet

Date: 2026-12-13. Scope: `https://meet.google.com/` + `https://meet.google.com/new`
logged-OUT only, plus public Google Meet Help. No Google credentials used or
requested. Deliverable only; spec input for the AIOS Meet build (LiveKit
self-host, agent-in-meeting v1).

## Verdict up front

- **REA ran successfully** (launch-mode `capture-browser-scenario`, Chromium
  159.0.8154.59, completeness `complete` on both runs). Two different walls:
  - `meet.google.com/` logged-out **redirects to the public product page**
    `https://workspace.google.com/products/meet/` (locale `de` from egress IP)
    — full marketing surface observable. **[REA-observed]**
  - `meet.google.com/new` redirects to `accounts.google.com` sign-in
    (`ltmpl=meet`) in ~10 s — **no in-call or preview UI observable by REA**.
    **[REA-observed]**
- Therefore in-call behavior below is **[docs-observed]** from public Google
  Meet Help (`support.google.com/meet`, screen-reader guide fetched in full),
  or explicitly **[inferred]** / **[unknown]**. Nothing fabricates REA output
  for the signed-in app.
- Feature claims on the product page are vendor marketing **[REA-observed as
  published claims]**, not verified behavior — labeled as such.
- AIOS has **no meeting UI yet**; plumbing exists (`aios/core/meet_link.py`
  provider enum, `CalendarEvent.meeting_url`, native calendar tools). Every
  item below is MISSING → build spec §6. Cheapest parity wins: preview page,
  control bar, one-sidebar-at-a-time panels, join-by-code/link for guests.

## Evidence labels (same as REA Calendar doc)

| Label | Meaning |
|---|---|
| `[REA-observed]` | Directly returned by a REA command in Appendix A. |
| `[docs-observed]` | Stated in fetched public Google Help pages (URLs in Appendix B). |
| `[inferred]` | Reasonable deduction; not directly stated. |
| `[unknown]` | Not established by REA (auth wall) nor fetched help pages. |
| AIOS: MISSING | Not built yet (all items; build spec §6). |

## 1. Landing / entry surfaces

Google `[docs-observed]` (screen-reader guide, "Start a new meeting"):
- Landing page has 3 variations: (a) logged-in + meeting about to start →
  focus on that meeting, Enter joins; (b) logged-in, none imminent → focus on
  first past meeting of the day, Enter opens start menu: **Create a meeting
  for later** (dialog with URL + phone + PIN + Copy joining info), **Start an
  instant meeting** ("Your meeting's ready" dialog, Add others / Copy link),
  **Schedule in Google Calendar**, **Video call options**; (c) not logged-in →
  no initial focus; **Enter code** button or paste host URL in address bar.
- Join routes `[docs-observed]`: Meet landing page, Google Calendar, email
  link. Meeting codes look like `abc-defg-hjk` (end of meeting link).
  `[REA-observed]` tooltip on product page states the same code shape.
- Product page hero `[REA-observed]`: "Jetzt an einer Besprechung teilnehmen"
  (join now) + `Code eingeben` (enter code) button + sign-in links.

AIOS: **MISSING** — build spec §6.1/§6.2 (home card + code/link join).

## 2. Pre-join preview page

Google `[docs-observed]` ("Join a meeting" + quick start):
- Browser permission dialog for camera/mic on first join.
- Preview page: **Turn on/off microphone**, **Turn on/off camera** buttons,
  optional **Apply visual effects** (blur/alternative background), then
  **Join now** button.
- "Other ways to join": present-on-join, companion mode, phone audio,
  conference room device. `[docs-observed]`

AIOS: **MISSING** → §6.2. MVP: cam/mic preview + name field for guests +
agent-presence/consent chip (no Google equivalent; AIOS enhancement).

## 3. In-call controls + sidebars

Google `[docs-observed]` (screen-reader guide, "Learn about the Meet
interface" + shortcuts):
- Participant **tiles**; action buttons: camera toggle, raise hand, content
  presentation ("Present now"), **Leave call** (meeting ends when last person
  leaves).
- **One sidebar at a time**; opening another closes current; Esc closes.
  Sidebars: **Chat** ("Chat with everyone", input "Send a message"),
  **Participants/People** (name+role, search people, "Raised hands" section
  ordered by raise time), **Meeting details** (link, dial-in, PIN, copy
  joining info, attachments, agenda), **Activities**, **Host controls**.
- Dialogs (one at a time): Shortcuts (`Ctrl+/`), **Settings** (More actions →
  Settings; 5 tabs: Audio, Video, General, Captions, Reactions; changes apply
  immediately, no OK/Cancel), Troubleshooting & help.
- Shortcuts `[docs-observed]`: mic `Ctrl+D` (Win) / `Cmd+D` (macOS); camera
  `Ctrl+E`/`Cmd+E`; chat `Ctrl+Alt+C`; people `Ctrl+Alt+P`; raise/lower hand
  `Ctrl+Alt+H`; screen-reader-only: announce speaker/room/reactions.
- Present: tab (shares tab audio by default) / window / entire screen;
  stop via "You are presenting" button.
- Exact visual layout, tile behavior under many participants, reactions bar
  contents: `[unknown]` (auth wall).

AIOS: **MISSING** → §6.3 (control bar + single side panel with Chat /
Participants / Transcript / Agent tabs — Transcript+Agent are AIOS-only).

## 4. Captions, recording, AI notes (product claims)

Google `[REA-observed]` as published claims on product page (DE copy,
headings verbatim): "KI-gestützte Videoanrufe" (AI-powered video calls);
Gemini in Meet auto-creates notes, translates conversations, highlights key
insights ("Verwandeln Sie Gespräche sofort in konkrete nächste Schritte");
auto captions heading "Mit automatischen Untertiteln dem Gespräch folgen";
"Immer gut zu verstehen" (audio quality/noise); studio look/lighting +
1080p as Premium; collaborate in real time integrated into daily workflows;
presentations; "Live teilen" (watch together); security-first defaults;
partner room hardware; Premium: longer meetings, **recordings**, more
participants. FAQ headings `[REA-observed]`: external users joining, cost,
premium access, security, dial-in needs third-party services, hardware.
- Which claims are default vs Workspace-plan-gated per feature: `[unknown]`
  from REA alone (tooltips note some features need specific Google One /
  Workspace Business/Enterprise plans `[REA-observed]`).
- Caption language/accuracy, notes format/destination: `[unknown]`.

AIOS: **MISSING** → §6.4/§6.5. AIOS swaps Gemini notes for existing stack:
LiveKit audio → STT (`transcribe_audio`) → transcript panel → summary +
tasks/CRM/calendar actions via existing tools + HITL. No recording v1
(transcript-only; 19 GiB free disk on prod CX33).

## 5. Security / guest model

Google `[docs-observed]` + `[REA-observed]`: sign-in required to start
(`/new` wall); not-logged-in join via code or link still possible per help
landing variation (c) — exact guest-knock/host-admit flow `[unknown]`.
Product FAQ claims external users can join `[REA-observed]` (heading only).

AIOS: **MISSING** → §6.2 guest = signed link token (HMAC pattern from
`/book` manage tokens), name on preview page, role=guest in LiveKit token.
No Google account concept.

## 6. Build spec → AIOS Meet (LiveKit self-host, 1 meeting at a time)

Engine: LiveKit server + coturn in `docker-compose.coolify.yml`; tokens minted
in FastAPI (`aios/api/meet.py`); UI vanilla JS + pinned `livekit-client`
(repo has no JS build step). Media never transcoded locally; STT external
(OpenAI whisper fallback in existing `transcribe_audio`).

- **6.1 Home/entry**: dashboard card + `/meet` landing: "Nova reunião"
  (instant room), "Entrar com código/link" (room name or signed URL). Mirrors
  §1 variations minus accounts.
- **6.2 Preview**: cam/mic preview, mic/cam toggles, "Seu nome" (guests),
  agent-consent chip, "Entrar agora". Calendar guest links land here.
- **6.3 In-call**: tile grid (active-speaker ring), control bar (mic, cam,
  share screen, captions toggle placeholder, panel toggle, raise hand,
  leave-red), **one** side panel with tabs Chat | Participantes |
  Transcrição | Agente AIOS; shortcuts Ctrl+D/E (mic/cam) parity.
- **6.4 Agent listener**: bot participant (LiveKit Python SDK) subscribes
  per-participant audio → 5–10 s chunks → `transcribe_audio` → segments
  (speaker, ts, text) → panel poll endpoint; chat `@assistant` → existing
  `conversation_turn_job` path.
- **6.5 Post-meeting**: summary + per-person action items → owner Slack
  (`deliver_owner`), `PersonalTask`s, CRM note when attendee matches,
  follow-up event proposal via HITL PendingAction.
- **6.6 Calendar wiring**: `resolve_meeting_url()` provider `aios_meet`
  (room from event id, signed guest URL, never raises); settings select
  gains AIOS Meet; bot auto-join tick at event start (cron pattern).
- **6.7 Limits (truth rule)**: LiveKit webhook minutes → `UsageRecord`;
  PLANS keys + `check_org_limits` gate at token mint **before** any pricing
  copy. 1 active room/org enforced at mint.

Explicitly out of v1: PSTN dial-in, breakout rooms, virtual backgrounds,
webinar mode, agent voice replies/interruption handling, local recording.

## Appendix A — REA run log (reproducibility)

Environment: repo `/home/pixor/ai_projects/claude_projects/pixor_aios`;
REA bin `node rea/scripts/rea.mjs` (rea@7.0.0), Node v24.22.3, existing
Chrome `/home/pixor/.agent-browser/browsers/chrome-159.0.8154.59/chrome`
(nothing installed). Scratch (only artifacts written outside REA cache):
`/tmp/opencode/rea-meet/`. No `rea setup`, no global installs.

1. `validate-browser-scenario` on both scenarios → `{"valid":true,"actions":1,"secrets":0}`.
2. `REA_BROWSER_NO_SANDBOX=true timeout 120 node rea/scripts/rea.mjs
   capture-browser-scenario scenario-meet.json` (start
   `https://meet.google.com/`, wait 6 s, capture dom/accessibility/url/
   screenshot) → **exit 0**. Chromium 159.0.8154.59, cleanup
   `terminated-owned-process`, duration 16,735 ms, completeness `complete`.
   Step `goto_start` → after_url `https://workspace.google.com/products/meet/`
   (redirect, DE locale); accessibility 45,541 chars, sha256 `5167da8f…`
   (headings/buttons inventoried §1/§4). Evidence `ev_f556246f…` (bundle
   `~/.cache/rea/evidence/1f2291de….json`, 1,081,595 bytes).
3. Same capture with start `https://meet.google.com/new` → **exit 0**,
   duration 10,237 ms, completeness `complete`. after_url =
   `accounts.google.com/v3/signin/identifier?continue=https://meet.google.com/new?hs%3D195&ltmpl=meet…`;
   accessibility 3,789 chars sha256 `07b794b4…`: "Sign in", textbox "Email or
   phone", button "Next", "Create account" — **auth wall, no Meet UI**.
   Ev `ev_2878a334…` (bundle `78ec2e43….json`).
4. No CDP fallback run: capture completeness was `complete` (vs Calendar run
   where fallback added DOM depth); criteria not met, skipped deliberately.
5. Scratch kept: `/tmp/opencode/rea-meet/{scenario-meet,scenario-new,scenario-product}.json`,
   `capture-{meet,new}.json(.stderr)`, extracted accessibility `.txt`s.
   `scenario-product.json` (workspace URL) validated but not run — run 2
   already landed on that URL.

What REA did **not** report: any preview page, tile grid, control bar,
sidebar, captions UI, or notes UI — blocked solely by logged-out redirect
to sign-in. No credentials entered (textbox observed, never filled).

## Appendix B — Sources read

- REA runs above (local clone unmodified; `scripts/rea.mjs`, AGENTS.md read-only).
- Google Meet Help, fetched 2026-12-13: "Use Google Meet with a screen
  reader" `https://support.google.com/meet/answer/15738543?hl=en` (interface,
  sidebars, dialogs, shortcuts, join/leave/start/present flows — all
  `[docs-observed]` claims above).
- Product page claims come from run 2's REA accessibility capture, not a
  separate fetch.
