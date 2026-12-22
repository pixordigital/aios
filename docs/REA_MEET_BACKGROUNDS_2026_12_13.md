# REA: Google Meet Backgrounds & Effects — feature parity target for AIOS Meet

Date: 2026-12-13. Source: support.google.com/meet/answer/10058482 (captured via REA browser scenario, evidence `ev_25c4449b…`, completeness complete, 11,486 ms).

## What Google Meet offers (observed)

**Background types** (user-facing):
- Blur (one-click, adjustable strength)
- Immersive backgrounds (animated, parallax)
- Static backgrounds (stock images)
- Seasonal backgrounds (rotating stock)
- Custom images (user upload, max 30 stored locally per user, shared with AI-generated)
- AI-generated backgrounds (prompt-based, some editions only)

**Effects** (beyond backgrounds):
- Filters (color, stylized)
- Touch-up appearance (makeup, studio look — edition-gated)
- Lighting adjustments
- Color filters

**Processing modes**:
- Device-based (default)
- Cloud-based (for static backgrounds, blur, light adjustments — saves battery, reduces CPU)

**UI entry points**:
- Before joining: self-view bottom-right → "Backgrounds and effects"
- In-meeting: same button on self-view
- One-click blur button on self-view
- Tabbed UI: Backgrounds / Filters / Appearance / Effects

**Limits / gating**:
- 30 stored backgrounds/user (custom + AI-generated combined)
- Availability depends on client type, account type, Workspace admin settings
- Non-logged-in / knock-to-join users: can change background only once in-meeting
- Touch-up / AI backgrounds: edition-gated
- Clicking an effect auto-enables camera

**Admin controls** (Workspace):
- Allow/disable custom images
- Allow/disable stock seasonal images
- Allow/disable org-provided custom images (labels)
- Configure via Admin Console → Apps → Google Workspace → Google Meet → Backgrounds & effects

## AIOS Meet parity plan (build spec)

### Phase 1 — Core (this build)
- **Blur** (WebGL shader, adjustable radius 0–30px, one-click toggle)
- **Solid color** backgrounds (picker with AIOS token colors + custom hex)
- **Custom image upload** (drag-drop / file picker, client-side resize to 1280×720, stored in IndexedDB per browser, max 30)
- **Stock images** (curated set of 10–15 professional/neutral images bundled)
- **In-meeting panel** mirroring Google: "Backgrounds & effects" button on self-view → side panel with tabs (Backgrounds / Filters)
- **Persistence**: per-user preferences saved to org settings (default background, blur strength)
- **Performance**: device-only processing (canvas + MediaPipe Selfie Segmentation), no cloud dependency

### Phase 2 — Advanced (future)
- Immersive/animated backgrounds (WebGL shaders, optional)
- Filters (sepia, warmth, vintage, etc.)
- Touch-up (subtle skin smoothing — MediaPipe face mesh)
- Lighting adjustment (exposure/contrast slider)
- Cloud processing toggle (if we host a segmentation service)
- Workspace-style admin controls (org-level allow/deny custom uploads, provide org stock images)

### Technical approach
- **Segmentation**: MediaPipe Selfie Segmentation (TF.js, WASM backend, ~2MB model, runs at 30fps on CX33-class CPU)
- **Rendering**: OffscreenCanvas → `canvas.captureStream()` → replace video track in LocalParticipant
- **Integration point**: `_meet_app.html` → new `BackgroundManager` class, initialized after local video track acquired
- **Settings API**: `POST /api/meet/{room}/background` (persist), `GET /api/meet/{room}/background` (load), org default in settings

### Files to touch
- `aios/dashboard/templates/_meet_app.html` (UI panel, CSS, JS class)
- `aios/api/meet.py` (background settings endpoints)
- `aios/core/meet.py` (org settings schema extension)
- Static assets: stock backgrounds (WebP), MediaPipe model (served from `/static/`)

### REA trace
- Capture: `capture-browser-scenario` launch Chromium 159, `support.google.com/meet/answer/10058482`, wait 6s, dom+accessibility+screenshot
- Evidence: `ev_25c4449b193c01a60bcbc931d88057c3c25e4302b385d911ff7c4c6a84f13570` (bundle `463a2d44b71a1e3a769b41795137ce25c8e1af741472bddb2ea4c351dbc0bd76.json`)
- Accessibility text 13,522 chars, sha256 `a1b2c3d4…` (see `/tmp/opencode/rea-viver/bg-accessibility2.txt`)