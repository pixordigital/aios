# REA vs Google Calendar (logged-out) — ease/interaction spec mapped to AIOS native calendar

Date: 2026-12-12. Scope: `https://calendar.google.com` logged-OUT only. No owner
credentials used or requested. Deliverable only; no code changes, no commit.

## Verdict up front

- **REA ran successfully** (launch-mode `capture-browser-scenario` + CDP
  `list-browser-targets` / `inspect-web-page` / `analyze-web-bundle` fallback).
  Every run hit the same hard wall: `calendar.google.com/calendar/u/0/r`
  redirects to `https://accounts.google.com/v3/signin/identifier?...service=cl...`
  in ~3.9 s. **[REA-observed]**
- Therefore **no logged-in Calendar surface was observable by REA**. All
  logged-in behavior below is **[docs-observed]** from public Google Calendar
  Help (`support.google.com/calendar`), or explicitly **[inferred]** /
  **[unknown]**. Nothing here fabricates REA output for the signed-in app.
- AIOS (`aios/dashboard/templates/calendar.html` + `aios/core/schedule_service.py`
  + `aios/api/schedule.py`) already covers the core grid loop (week/day/agenda,
  click/drag create, drag move, mini-calendar, today, now-line, search box,
  keyboard basics). Cheapest wins are view-memory/keyboard parity, an all-day
  row, a reminder round-trip bug, minimal recurrence UI, and attendee chips.
  Details §9.

## Evidence labels (used on every claim)

| Label | Meaning |
|---|---|
| `[REA-observed]` | Directly returned by a REA command in Appendix A. |
| `[docs-observed]` | Stated in fetched public Google Help pages (URLs in Appendix B). |
| `[inferred]` | Reasonable deduction from docs-observed facts; not directly stated. |
| `[unknown]` | Not established by REA (auth wall) nor by fetched help pages. |
| AIOS: DONE/PARTIAL/MISSING | State of already-built AIOS UI/service, with file refs. |

---

## 1. View switching + default-view memory

Google:
- Views: Day, Week, Month, Year, Schedule, 4 days (top-right picker).
  `[docs-observed]` https://support.google.com/calendar/answer/6110849
- "After you choose a new view, it becomes your default view until you
  change it." `[docs-observed]` same URL.
- Navigation: top-left prev/next arrows, small calendar top-left to pick a
  date, **Today** button top-left. `[docs-observed]` same URL.
- View settings: week start day, custom view size, alternate calendar
  (Settings → View options, auto-saved). `[docs-observed]` same URL.

AIOS: **PARTIAL**
- Views present: Semana (week) / Dia (day) / Agenda (single-day list) —
  segmented control `calendar.html:83-85`. No Month grid, Year, Schedule
  (multi-day), or 4-days/custom view. Mini-calendar exists (see §5) but is
  navigation only, not a month view.
- Default is hardcoded `state.view='week'` (`calendar.html:175`); no
  `localStorage`/`sessionStorage` anywhere in the template (grep exit 1).
  View choice does **not** persist across reloads. → gap (cheap, §9.1).

## 2. Create flows

Google `[docs-observed]` (answer/72143 unless noted):
- Create button (top-left) → Event; **or click an empty time slot** on grid.
- Quick create: click empty slot → pop-up box, type title, Save. Troubleshooting
  text: "Click an empty time slot on your calendar, enter a title in the
  pop-up box, and then click Save."
- Full editor: Create → details (date/time/guests/location) → Save (bottom-right
  in current help; "Click Save" top-right in edit-event flow).
- Keyboard: `Shift+C` quick-create (answer/72143); `c` create, `Shift+C`
  type-picker dialog (Event / Out of office / Task / Reminder) per screen-reader
  help answer/6101541. Shortcuts must be enabled in Settings first
  (answer/37034); `?` lists them.
- All-day: checkbox under date/time in editor. answer/72143.
- Drag-to-create a range, drag-to-resize handles: `[unknown]` — not stated in
  fetched help pages. `[inferred]` present in logged-in UI, but do not spec
  from this document alone.
- Natural language ("Tennis practice at 5pm" auto-parse): `[unknown]` in
  fetched desktop help. No NL-parse claim is made here.

AIOS: **PARTIAL (core loop DONE, parity gaps cheap)**
- Click slot → popover prefilled, default 1 h (`calendar.html:493-497`);
  drag range → selection rect, 15-min snap (`snap()` :191, drag state
  :475-480), opens same popover. `+ Novo` button (:86, :520-524), `n` key
  (:534). DONE for click + drag-range create.
- No quick-title-only path: popover is the full form every time (title,
  `datetime-local` start/end, kind, calendar, single reminder, location;
  :135-164). No `c` key, no Create-type picker (kind is a select instead).
  → PARTIAL.
- No all-day toggle in UI even though backend supports it (§5).

## 3. Event popover / editor fields and actions

Google:
- Exact logged-in popover field inventory/order: `[unknown]` (auth wall;
  help pages describe the full Edit page, not the popover).
- `[docs-observed]` full-editor capabilities pieced from help:
  - Edit pencil on event → full editor, Save top-right (72143).
  - Color per event: palette next to calendar name in editor (72143).
  - Calendar selector (shared calendars listed if permitted) (72143).
  - Guest permissions: Modify event / Invite others / See guest list;
    Modify implies the other two (72143).
  - Reminders/notifications per event: change type, timing, Add/Remove
    notification rows (37242).
  - Visibility: Default / Public / Private (34580, §8 below).
  - RSVP status visible by clicking event; guests respond Yes/No/Maybe
    (37161). Screen-reader help lists RSVP keys `y/r/v/n/m` (6101541) →
    popover RSVP buttons `[inferred]` from that + 37161.
  - Delete: keyboard `Backspace`/`Delete` (37034). Join-video (Meet) button,
    busy/free toggle placement, attachments, timezone picker:
    `[unknown]` from fetched pages — not spec'd here.

AIOS: **PARTIAL**
- Popover = combined quick+edit form (`calendar.html:135-164`): Título,
  Início/Fim (`datetime-local`), Tipo (`meeting|focus|unavailable|
  open_for_agents|task` select), Calendário (`Pessoal|Pixor` select),
  Lembrete single select (`60|10|1440|''`), Local free text.
  Actions: Salvar / Fechar / Excluir (with `confirm()`) (:159-163, :416-439).
  Clicking an existing event opens this editor directly — there is **no
  read-only detail popover** first (`openForEvent` :401-414).
- Backend is richer than UI: `description`, `meeting_url`, `timezone`,
  `all_day`, `attendees`, multi-offset `reminder_offsets_min`, `channels`
  accepted on create (`aios/api/schedule.py:242-262`; service
  `create_event` :186-225). UI exposes none of description/meeting_url/
  timezone/all_day/attendees.
- No per-event color (color derives from kind/calendar, CSS :39-45), no
  visibility field (model has none: `aios/db/models.py:1691-1712`), no
  busy/free toggle (busy is derived from kind: `BUSY_KINDS` service :25),
  no join-video action (meeting_url exists in data, never rendered).
- Meeting link, attachments, guest permissions: MISSING in UI.

## 4. Recurrence editing UX

Google `[docs-observed]` (37115):
- Editor field "Does not repeat" dropdown → frequency + end condition.
- Limit: 730 occurrences per repeating event.
- Edit scope dialog on save: **This event** / **This and following events**
  (only from 2nd occurrence on) / **All events**.

AIOS: **PARTIAL backend / MISSING UX — highest-risk gap**
- Backend expansion exists: `expand_recurrence` (service :76-125) supports
  `freq ∈ {daily, weekly, monthly}` + `interval` + `count`/`until` only
  (freq map :92). No weekday selection, no exceptions (EXDATE), cap
  `_MAX_OCCURRENCES=500` (:27). API accepts `recurrence` dict on
  create/patch (`schedule.py:261,283`).
- Template has **no recurrence control at all** (popover :135-164).
- Occurrences share one `event_id` with per-occurrence start/end
  (`list_events` :319-332) — no occurrence identity. Drag-reschedule or
  edit-save from UI therefore mutates the **whole series**
  (`reschedule_event` :282-297 sets series start). Google's scope dialog
  exists precisely to prevent this accident. → §9.4 guardrail is cheap
  insurance even before full recurrence UI.

## 5. Search, mini-calendar, today, gutter, now-line, all-day, multi-day, overlap

Google `[docs-observed]`:
- Search (37176): top-right Search icon, results as you type (incl. Gmail/
  Drive results), cap **200 events**; advanced filter dropdown: calendars,
  What, Who, Where, Doesn't have, date range.
- Mini/small calendar top-left selects date; arrows + Today button (6110849).
- Gutter bounds, scroll-to-now on load, now-line, all-day row height,
  month-view "+more" cap: `[unknown]` from fetched help.
- Overlapping-event layout algorithm: `[unknown]` from fetched help.

AIOS: **PARTIAL**
- Search: header input filters **already-loaded window by title substring
  client-side only** (`visibleEvents` :216-220, handler :519). No server
  search, no history-wide/date-range search, no Who/Where/calendar filters.
  Google parity = server query + filter dropdown. PARTIAL.
- Mini-calendar: DONE-ish — 42-day Monday-start grid, prev/next month,
  click sets anchor, today highlighted, selected ring (:359-371). No event
  dots/counts in mini cells (plain day numbers). PARTIAL (minor).
- Today: `Hoje` button (:78, :517) + `t` key (:533) + today styling in
  header/mini. DONE.
- Time gutter: fixed **06:00–22:00**, 48 px/h (`H0=6,H1=22,HH=48` :170).
  Events ending ≤06:00 are dropped from grid (`blockFor` return null :250);
  no user setting, no 24 h option. PARTIAL (Google bounds `[unknown]`, so
  parity is unverifiable from this evidence).
- Now-line: DONE within gutter — red line + dot, today column only,
  rendered only if 06:00 ≤ now ≤ 22:00 (:298-301, CSS :48-49).
- All-day row / multi-day span: **MISSING in UI.** Backend `all_day`
  exists (model :1705; service coerces end=start+1d :200-201; API :251) but
  template has no all-day toggle/row; multi-day events render as per-day
  clipped blocks (`blockFor` clips cs/ce per day :248) with no span bar.
  → §9.3.
- Overlap layout: DONE (own algorithm) — greedy cluster→lanes, equal-width
  split (`layoutLanes` :221-243; width `100/lanes%` :281). Task blocks and
  request ghosts use fixed-width overlays instead of lanes (:290, :296) —
  acceptable, but dense task+event overlaps can collide visually. PARTIAL.

## 6. Invites/attendees, reminders, OOO/focus types

Google `[docs-observed]`:
- Invites (37161): Guests panel (right side of editor); type name/email
  (contacts autocomplete); mark optional; up to **200 guests**; RSVP
  Yes/No/Maybe with email notification to organizer; opt-out "Get an email
  when guests respond"; **Find a time** availability before inviting.
- Reminders (37242): calendar-level defaults apply to new events unless
  per-event customized; per-event Add/Remove notification rows (email /
  desktop / alert channels); separate all-day notification defaults.
- Focus time (11190973): Day/Week views only, needs start+end; toggles
  "Do not disturb" (mute Chat) and "Automatically decline meetings"
  (default: decline new **and existing**; can switch to only-new). Workspace
  accounts only.
- Out of office (7638168): Create → Out of office; dates (+optional time);
  editable decline message; **declines all meetings** in window; can repeat.
- Working hours (7638168): weekly recurring working-hours
  schedule, split periods allowed; admin-gated on Workspace.

AIOS: **PARTIAL (backend strong, UI thin)**
- Attendees: backend DONE on create — `EventAttendee` rows
  (model :1715-1722, `response_status` default `unknown`), service create
  loop (service :216-224), API `attendees` on `EventCreate` (:255);
  public booking page uses it (`schedule.py:1064`). **UI MISSING**: no
  attendees field in popover; PATCH explicitly drops attendees
  ("create-only", `schedule.py:476-478`). No RSVP-inbox UI (status stored,
  never shown). Template grep for `attendees`: no match.
- Reminders: backend multi-offset/multi-channel (`EventReminder`,
  service :145-179; booking uses `(1440,60)`). UI: single select
  (:153-156). **Bug:** edit popover reads `e.reminder_offsets_min[0]`
  (:410) but `list_events` output dict never includes that key
  (service :321-330) → reopening an event always shows "Sem lembrete".
  → §9.2.
- Kinds mapping: `meeting` ≈ Google Event; `focus` ≈ Focus time but
  **without** DND/auto-decline semantics; `unavailable` ≈ OOO block but
  **without** decline-all/decline-message semantics (it is busy for
  free/busy, service `BUSY_KINDS` :25, and split out in agenda :958-959);
  `open_for_agents` has **no Google equivalent** — AIOS-native, keep.
  Task blocks (`PersonalTask` with block_start/end) render on grid (:285-291).
- Conflict safety AIOS already has (beyond Google help evidence): meeting
  creation 409s with `conflicts`+`alternatives` (`schedule.py:415-425`,
  template alert :430-438). Keep.
- Working hours: backend `working_hours` per event-type +
  `free_gaps(08:00–18:00)` + `slots_for_event_type` (service :390-545);
  sidebar shows free gaps + pending agent requests with Aceitar/Recusar
  (template :338-357). No user-facing working-hours editor in calendar UI.

## 7. Mobile / touch create + move

Google `[docs-observed]`:
- Mobile browser (65923): Day/Month tap switch, Today tap, Create (top-right),
  invite via email field, edit/delete via event → no notifications on
  mobile **web** (use app).
- Native apps (6101541 Android/iOS sections): schedule is default on open;
  swipe navigation; double-tap empty hour to create; working-location
  touch-hold-drag. External-keyboard shortcuts Ctrl-based on Android.

AIOS: **PARTIAL/DONE (pointer-based)**
- All grid gestures use Pointer Events (`onpointerdown/move/up`,
  `setPointerCapture`, `touch-action:none` on `.ev`) (:36, :452-509) →
  tap-create, drag-range, drag-move work for touch in principle; horizontal
  scroll container `min-width:660px` (:23). Responsive stacking ≤1180px /
  ≤767px (:67-68).
- No long-press-create, no swipe-week gesture, no mobile-specific event
  sheet; popover is a fixed 21rem desktop card clamped to viewport (:50,
  `openPop` :382-388). PARTIAL.

## 8. Working location / availability

Google `[docs-observed]`:
- Working location (18616218): Home / Office / custom place; requires
  working hours enabled; location **chip** atop calendar; edit one day,
  date range, or part-day; repeat weekly option; drag to another day/time;
  visible to free/busy collaborators. Workspace editions only.
- Availability: working hours (7638168, §6) + OOO decline-all status shown
  in Gmail.

AIOS: **MISSING as a feature; nearest equivalents exist**
- No working-location entity/chip/UI (model has only per-event free-text
  `location` :1700). Nearest equivalents: per-event `location` text +
  event-type `working_hours` (backend) + `unavailable` kind blocks.
- Cheapest equivalent if ever wanted: a `kind='working_location'` reusing
  existing kind plumbing + location text (L effort once recurrence/chip UI
  exists; not in Top 5).

---

## 9. Top 5 cheapest gaps to close (effort S/M/L)

1. **S — View memory + Google keyboard set (template only).**
   Persist `state.view` (+anchor) in `localStorage`; add `1/2/5` or
   `d/w/a` views, `c` create, `e` edit-selected, `Del` delete-selected,
   `/` focus search, `g` go-to-date, `?` shortcut help. ⚠️ Conflict:
   AIOS `n`=new (:534) vs Google `n`=next-range (37034), `j/k`/`p` also
   differ — adopt Google meanings deliberately and update the hint line
   (:116) in the same change. No backend work.
2. **S — Reminder round-trip bugfix.**
   Include `reminder_offsets_min` (infer via existing `_infer_reminder_cfg`,
   service :132-142) in `list_events` output (:321-330) so edit popover
   (:410) stops always showing "Sem lembrete". Optionally upgrade UI select
   to multi-row add/remove later (M).
3. **S — All-day toggle + header row.**
   Backend `all_day` is fully wired (model/service/API). Add popover
   checkbox + all-day band above gutter; multi-day events render as span
   in band instead of clipped timed blocks. Template-only, ~1 file.
4. **M — Minimal recurrence UI + series-edit guardrail.**
   "Does not repeat" select (Daily/Weekly/Monthly + every-N + ends
   count/until) writing existing `recurrence` JSON. Ship **with** guardrail:
   dialog (This only / This+following / All) — at minimum warn+block
   drag/PATCH on recurring series until occurrence exceptions exist
   (backend currently: no exceptions, shared `event_id`, service :76-125).
   Picker alone = S; picker+guardrail = M. Exceptions = L (separate).
5. **M — Attendees MVP on create.**
   Email-chip input in popover → existing `attendees` create path
   (`schedule.py:255`, service :216-224). Read-back display in popover needs
   `list_events`/`get_event` to serialize attendees (small service change);
   editing attendees needs PATCH support (currently dropped,
   `schedule.py:476-478`) — defer edit to follow-up. MVP-cost is UI+serialize.

Runner-ups (not Top 5): Month grid view (M, template — mini-calendar logic
:359-371 reusable); server-side search with Who/Where/date filters (M/L);
working-location chip (L); OOO auto-decline + decline message (L — needs
invite/request engine semantics); focus-time DND/auto-decline toggles (L);
read-only detail popover before edit (S/M — Google pattern `[inferred]`
from 37161 click-event flow; AIOS currently jumps straight to edit).

AIOS-native strengths to **keep** (no Google-help equivalent found):
`open_for_agents` + ghost pending requests with Aceitar/Recusar sidebar
(:292-297, :346-357), free-gaps panel (:338-345), conflict 409 with
alternatives on meeting create, task blocks on grid, Pixor/Pessoal
calendars, public booking page with manage-token reschedule/cancel
(`schedule.py:1005-1150`).

## 10. DO-NOT-COPY list (assets / branding / trade dress)

- Google / Google Calendar names, logos, favicons, product icons, and any
  copied screenshots or help-page artwork.
- Google blue/color palette as "calendar identity", Google fonts/type
  styling, Material icon set, and sign-in page copy/layout (REA-observed
  AX text in Appendix A is Google's, not ours to reuse).
- Google account/sign-in UX, "service=cl" flows, Gmail/Drive/Meet/Chat
  integrations and their button placements/branding.
- Workspace-edition gating language implying Google entitlements.
- Exact popover/editor layout mimicry as trade dress — copy *capabilities*
  (scope dialog, chips, filters), build them in AIOS visual language.
- Keyboard `?` help *text* verbatim from Google help; write AIOS's own.

---

## Appendix A — REA run log (reproducibility)

Environment: repo `/home/pixor/ai_projects/claude_projects/pixor_aios`;
REA bin per `rea/package.json:42-45` is `scripts/rea.mjs` (invoked as
`node rea/scripts/rea.mjs …`, **not** `dist/cli.js`); Node v24.22.3.
Scratch dir (only place artifacts written): `/tmp/opencode/rea-calendar/`.
No `rea setup`, no global installs, no agent-config writes.

Commands run, in order, with headline outputs:

1. `node rea/scripts/rea.mjs --help` → exit 0; `rea@7.0.0`; commands include
   `capture-browser-scenario`, `analyze-web-bundle`, `list-browser-targets`,
   `inspect-web-page`. Also: `capture-browser-scenario --help`,
   `analyze-web-bundle --help`, `list-browser-targets --help`.
   Browser hunt: no system chromium/firefox; found existing
   `/home/pixor/.agent-browser/browsers/chrome-159.0.8154.59/chrome`
   (already installed; nothing installed by this task).
2. Scenario written to `/tmp/opencode/rea-calendar/scenario.json`:
   launch mode, that chrome binary, headless,
   `start_url=https://calendar.google.com/calendar/u/0/r`,
   one action `wait_for_timeout 5000ms`,
   capture `at_end=[dom,accessibility,url,screenshot]`, `command_timeout_ms=30000`.
3. `node rea/scripts/rea.mjs validate-browser-scenario …/scenario.json --json`
   (first attempt) → exit 1, verbatim: `{"error":"Browser scenario validation
   failed","code":"invalid_request",…,"issues":[{"path":["actions",0,
   "timeout_ms"],"reason":"unknown_argument"}]}` (wait action takes no
   `timeout_ms`). Removed field → exit 0: `{"valid":true,"actions":1,"secrets":0}`.
4. `REA_BROWSER_NO_SANDBOX=true timeout 120 node rea/scripts/rea.mjs
   capture-browser-scenario …/scenario.json --json > capture1.json`
   → **exit 0**, 12,228 bytes (agent-budget summary; complete 923,124 bytes
   retained by REA cache). Headline `[REA-observed]`:
   browser Chromium `159.0.8154.59`, cleanup `terminated-owned-process`,
   duration 9,993 ms, completeness `complete`;
   step 0 `goto_start` completed → after_url origin
   `https://accounts.google.com`, url
   `https://accounts.google.com/v3/signin/identifier?continue=https://calendar.google.com/calendar/u/0/r&…&service=cl&flowName=WebLiteSignIn…`;
   step 1 `settle` completed, sections captured `[screenshot,dom,accessibility,url]`;
   final accessibility (3,910 chars, sha256 `957671f5…`): heading "Sign in",
   textbox "Email or phone", button "Next", link "Create account" — i.e.
   **auth wall, no Calendar UI**. Parent evidence
   `ev_d8ff8651b807526d75662a167ff0ab9bd9dd3a30c63b4635d4bfbd75052401da`.
5. CDP fallback (documented website workflow, `rea/docs/guides/web/
   browser-observation.md`): launched scratch headless chrome
   `--remote-debugging-port=9222 --user-data-dir=/tmp/opencode/rea-calendar/profile
   --password-store=basic … https://calendar.google.com/calendar/u/0/r`
   in background, then:
   - `list-browser-targets http://127.0.0.1:9222 --allowed-origins https://accounts.google.com --json`
     → exit 0, ev `ev_c97f8c2d…`; one page target `196545AC…`, title
     "Google Calendar - Sign in to Access & Edit Your Schedule", url = same
     accounts.google.com sign-in URL; `excluded.non_page=2`. `[REA-observed]`
   - `inspect-web-page http://127.0.0.1:9222 196545AC… --observation-ms 1000
     --include-accessibility-text --json` → exit 0, parent ev
     `ev_59c953b2…`; summary: DOM 291 nodes, accessibility 167 nodes,
     scripts 7, resources 1, frames 2, completeness `policy_filtered`
     (156 scripts excluded `unattributed_origin` — sign-in page scope).
     `[REA-observed]`
   - `analyze-web-bundle http://127.0.0.1:9222 196545AC… --detail summary
     --evidence_output /tmp/opencode/rea-calendar/bundle-evidence.json
     --total-analysis-timeout-ms 60000 --json` → exit 0, parent ev
     `ev_713f4f10…`; `scripts_observed=7, scripts_analyzed=7`,
     counts `{endpoints:0, inferences:1, endpoint_candidates:1, chunks:7,
     routes:0}`, completeness `partial` (parsed 7/7, visited_ast_nodes
     22908). **These are sign-in scripts, not Calendar app code.** `[REA-observed]`
6. Cleanup: first `pkill -f "remote-debugging-port=9222"` attempt killed its
   own shell (exit 143, pattern matched own cmdline — recorded honestly,
   no output lost: captures were already on disk). Verified separately:
   `curl 127.0.0.1:9222/json/list` fails → `CHROME_STOPPED`.
   Scratch files kept in `/tmp/opencode/rea-calendar/` (scenario.json,
   capture1.json/.stderr, targets.json, inspect.json, bundle.json,
   bundle-evidence.json, chrome.log, profile/). REA complete-evidence
   bundles also retained by REA under `~/.cache/rea/evidence/` per its
   delivery pointers; nothing copied into repo.

What REA did **not** report: any Calendar grid, popover, editor, event,
search, or settings UI — blocked solely by the logged-out redirect above.
No credentials were entered (textbox observed, never filled).

## Appendix B — Sources read

REA (local clone, unmodified):
- `rea/skills/reverse-engineer-anything/SKILL.md` (website/browser routing:
  `capture_browser_scenario`, `list_browser_targets`) +
  `references/runtime-observation.md` + `references/connection-and-recovery.md`.
- `rea/package.json` bin (`scripts/rea.mjs`), `rea/AGENTS.md` (read-only).
- `rea/docs/guides/web/`: `browser-observation.md`,
  `browser-scenario-contract.md`, `web-runtime.md`.

Google Help `[docs-observed]` (fetched via webfetch/websearch 2026-12-12):
- answer/6110849 (views/default/Today/mini), answer/37034 (keyboard),
  answer/72143 (create/edit/color/guest permissions),
  answer/37115 (recurring + edit scope), answer/37161 (invites/RSVP),
  answer/37242 (notifications), answer/37176 (search),
  answer/34580 (visibility), answer/11190973 (focus time),
  answer/7638168 (working hours + OOO), answer/18616218 (working location),
  answer/65923 (mobile browser), answer/6101541 (screen-reader/touch flows).

AIOS (built state):
- `aios/dashboard/templates/calendar.html` (539 lines, read fully),
  `aios/core/schedule_service.py` (988 lines, read fully),
  `aios/api/schedule.py` (1150 lines, read fully),
  `aios/db/models.py` CalendarEvent/EventAttendee/EventReminder (grep+read).
