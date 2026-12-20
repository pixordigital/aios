# REA vs Google Meet (logged-in) — landing + New meeting menu + preview

Date: 2026-12-20. Scope: `https://meet.google.com/home`, New meeting menu,
instant-meeting preview. Owner's own Google account, signed in by the owner
in a headed Chrome (Xvfb :98) viewed via noVNC; studied with Craft Anything
0.7.0 (`--deep`, CDP endpoint of that Chrome). **No call was joined** —
study stopped on the preview page. One instant meeting was created by the
"Start an instant meeting" click (adhoc link in the owner's account;
never joined, can be ignored/deleted by the owner).

Evidence: home `ev_fda54373…`, menu `ev_afce1675…`, preview `ev_3279d441…`.

## 1. Logged-in landing (`meet.google.com/home`) [REA-observed]

- Header: Meet logo, code-entry row, **Join** button, **New meeting**
  button, Settings, Upgrade link, Google apps, account button.
- Left nav: Meetings / Calls. Center: date heading ("Sun, Dec 20"),
  week strip (Previous/Next week, Open calendar, day buttons),
  "No meetings scheduled for today / Schedule a meeting or enjoy the
  free time".
- Premium upsell card: plan upsell (longer calls, noise cancellation).
- First-visit dialog: "Receive desktop notifications from Meet"
  (Not now / Allow notifications).

## 2. New meeting menu [REA-observed]

Three menu items, exactly the docs inventory from 2026-12-13:
**Create a meeting for later**, **Start an instant meeting**,
**Schedule in Google Calendar**.

## 3. Preview page [REA-observed]

After "Start an instant meeting" → `meet.google.com/<code>?adhoc=1`.

- Early state (screenshot): black self-view tile left,
  "Getting ready… You'll be able to join in just a moment" right,
  account chip top-right.
- Ready state (accessibility): heading **"Ready to join?"**,
  **Join now**, **Other ways to join**, **More options**;
  mic/cam toggle buttons ("Turn off microphone/camera");
  device selectors (Microphone / Speaker / Camera — in this box all
  "not found": no devices under Xvfb);
  **"Join now without microphone & camera"** fallback button;
  "No one else is here"; device-missing dialogs
  ("Microphone not found", "Camera not found") with abuse-report note.
- Google One upsell in the corner.

In-call UI was **not** entered (device-less env + no-join decision):
control bar/sidebars remain [docs-observed] from the 2026-12-13 REA doc.

## 4. vs AIOS Meet (already implemented, from repo history)

Present in AIOS Meet: landing with Nova reunião / entrar por código,
preview with cam/mic toggles + name + agent chip, in-call controls +
single side panel (Chat|Participantes|Transcrição|Agente), share menu
(A aba/A janela/Sua tela inteira, tab-audio default), backgrounds/
filters, PiP, bot transcript+coach, booking/calendar integration.

Gaps vs this REA (parity items, status after the 2026-12-20 AIOS-side
implementation in `aios/dashboard/templates/_meet_app.html`):
- Landing week-strip mini-calendar + "no meetings today" state
  (AIOS calendar lives in /dashboard/calendar, not on the Meet landing).
  IMPLEMENTADO: week strip on the landing card (week nav, day buttons,
  per-day info "Nenhuma reunião agendada para esta data" when the day has
  no active meeting).
- Preview device selectors (mic/speaker/camera pickers) and the
  "Join now without microphone & camera" explicit fallback.
  IMPLEMENTADO: Microphone/Câmera selects (enumerateDevices, re-acquire
  local media on change via `acquireLocalMedia`); "Entrar agora sem
  microfone e câmera" joins without local tracks.
- "Other ways to join" (present-on-join, companion mode, phone audio).
  PARCIAL: "Entrar com Google" (when Google login available),
  "Copiar link da reunião" e "Agendar pelo calendário" (present-on-join/
  companion/phone-audio não existem na web AIOS).
- Notifications-permission dialog (AIOS relies on browser-native prompts).
  IMPLEMENTADO: dialog "Receive desktop notifications from Meet" com
  "Not now" / "Allow notifications"; "Not now" marca ack em
  localStorage (`aios-meet-notif-acked`); Allow usa `Notification.requestPermission()`.

## 5. Access path used (for reproducibility)

Owner signed in via noVNC: Xvfb :98 + headed Chrome (CDP 9223) +
x11vnc/websockify behind Traefik `dash.178-105-181-38.sslip.io`
(route + socat + ufw bridge rule all created then **removed** after
study; profile deleted). Dashboard-canvas typing does not raise the
Android soft keyboard — noVNC does. See `pendingwork.md` 2026-12-20.
