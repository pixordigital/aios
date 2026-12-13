# REA vs Google Meet interoperability — what "join via Google Meet" can/can't mean

Date: 2026-12-13. Scope: Google Meet join methods (public help), Meet API
surface, skills ecosystem search. Input for AIOS provider-choice build.

## Verdict up front

- **No media bridge exists**: Google Meet cannot join external WebRTC rooms,
  and external bots cannot join Meet media (no public media API; Meet REST
  API `spaces.create` is Workspace-only and manages spaces/metadata, not
  media injection). Anyone claiming a skill/library bridges Meet media is
  selling link-generation, not interop. **[docs-observed]** (below)
- **Supported paths that DO work** (all built in AIOS):
  1. Host on Google Meet (provider=google_meet): guests join in Meet
     app/web; dial-in number+PIN appear in the calendar invite when the
     account has dial-in enabled. **[docs-observed]**
  2. Host on Zoom (provider=zoom): guests join in Zoom app/web or by
     phone (dial-in list + meeting ID).
  3. Host on AIOS Meet: anyone joins in-browser, no account/install
     (signed guest link) — the only path where bot/coach/transcript work.
- **find-skills results** (2026-12-13): `googleworkspace/cli@gws-meet`
  (45.8K installs, official) = Meet API via `gws` CLI (conferenceRecords
  incl. transcripts/recordings/smartNotes + spaces CRUD; requires Workspace
  auth). Useful future path: coach analysis over Google-hosted calls via
  conferenceRecords transcripts. Not a media bridge; not installed (AIOS
  runtime doesn't execute agent-skill CLIs; our native temp-event minting
  already covers link creation without Workspace service accounts).
  Zoom skills found are SDK-app builders (irrelevant). No skill offers
  Meet↔WebRTC media interop — consistent with Google offering none.

## Evidence

### REA-observed (support.google.com/meet/answer/9303069 capture)

Join methods listed on the help page **[REA-observed]** (accessibility
capture, completeness complete, ev_1f397d33…): "Use meeting links",
"Dial-in with a phone", "Use Google meeting rooms or third-party devices",
"Join without a Google Account", "Use On-the-Go mode". Dial-in body text
was below the captured region; details from websearch **[docs-observed]**:

- "A dial-in number is only added when admins turn on the dial-in feature."
- "All Google Workspace editions include a US phone number"; international
  numbers on Business/Enterprise editions.
- Join: dial the number in the Calendar invite, enter PIN + "#"; `*6`
  mute toggle. Calling before start → PIN not recognized error.

### Meet API surface **[docs-observed]**

- `spaces.create` requires Workspace (verified in earlier meet_link work;
  AIOS uses Calendar temp-event pattern instead, which also returns
  `conferenceData.entryPoints` incl. PHONE uri+accessCode when dial-in on).
- conferenceRecords/transcripts API exists behind Workspace auth
  (gws-meet skill summary) — post-call records, not live media.

## Build mapping (shipped)

| Path | AIOS state |
|---|---|
| Host on AIOS Meet, browser guests | DONE (signed links, no install) |
| Host on Google Meet + phone PIN in invite description | DONE (entryPoints → description via create_link_for_event) |
| Host on Zoom + dial-in instructions (zoom.us/dial-in + ID) | DONE |
| Per-event provider picker (calendar popover + agent tool) | DONE |
| Guest → client conversion (preview CTA → register) | DONE |
| SIP/PSTN dial-in INTO AIOS rooms (LiveKit SIP + Twilio) | NOT built — needs owner Twilio account/number; code-ready path documented in pendingwork |
| Coach over Google-hosted calls (conferenceRecords transcripts) | NOT built — needs Workspace OAuth scopes beyond calendar (owner reconnect) |

## Unified facade (provider abstraction, not bridging)

`create_meeting_unified` (`aios/core/meet.py`, built on
`create_link_for_event`/`resolve_meeting_url`) is the single
meeting-creation entry point for calendar, agent tools and API. It returns
a normalized dict regardless of provider:
`{url, provider, room, dial_in_text, native_only, can_join_in_aios,
expires_at}`. Existing URL wins; explicit provider override wins; empty
provider keeps the legacy `aios_meet` default. Provider failures fail
clean (`provider="<p>_failed"`, empty url) and never raise.
`create_link_for_event` keeps its legacy `(url, room, provider)` 3-tuple
for existing callers.

Capability flags are honest about media: only `aios_meet` sets
`can_join_in_aios=True` (`native_only=False`); `google_meet` / `zoom` /
`jitsi` set `native_only=True` — there is no public media API to bridge
into Google Meet/Zoom, so guests join the native app (or an AIOS room
separately, in-browser). `dial_in_text` carries the Google Meet PSTN
number+PIN (from `conferenceData.entryPoints`) or the Zoom dial-in
instructions when available. `room`/`expires_at` are set for AIOS rooms
(signed guest-link expiry).

## Appendix — REA run

`capture-browser-scenario` launch-mode Chromium 159, start
`support.google.com/meet/answer/9303069?hl=en`, wait 6s, capture
dom/accessibility/url/screenshot → exit 0, 11,914 ms, completeness
complete; accessibility 8,970 chars sha256 `7f61409e…`; evidence
`ev_1f397d33…` (bundle 264a9e89…). Scratch `/tmp/opencode/rea-viver/`.
Dial-in body section was outside captured accessibility region — labeled
[docs-observed] from search snippets of the same URL, never fabricated.
