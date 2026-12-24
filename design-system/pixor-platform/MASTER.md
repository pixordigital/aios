# Design System Master File

> **LOGIC:** When building a specific page, first check `design-system/pages/[page-name].md`.
> If that file exists, its rules **override** this Master file.
> If not, strictly follow the rules below.

---

**Project:** Pixor Platform
**Generated:** 2026-12-19 23:11:14
**Category:** B2B Service

---

## Global Rules

### Color Palette (actual product tokens)

| Role | Hex / Value | CSS Variable |
|------|--------------|--------------|
| Background | `#06080d` | `--bg` |
| Surface (cards) | `#0c0f16` | `--bg-raised` (dashboard), `--surface` (website) |
| Surface elevated | `#11151f` | `--bg-elevated` (dashboard), `--surface-2` (website) |
| Border | `#1b2130` | `--border` |
| Border hover | `#2a3346` | `--border-hover` |
| Accent / CTA (brand) | `#00e5a0` | `--accent`, `--cyan` |
| Accent hover | `#3df0b6` | `--accent-hover` |
| Text | `#e9edf4` | `--text` |
| Text secondary | `#a6b0bf` | `--text-secondary` (dashboard), `--text-dim` (website) |
| Text muted | `#6d7686` | `--text-tertiary` (dashboard), `--text-muted` (website) |
| Amber (warning) | `#fbbf24` | `--amber` |
| Red (danger) | `#f05252` | `--red` |

**Color Notes:** Dark premium theme, neon-green brand accent, mono details (JetBrains Mono). Avoid purple/pink gradients.

### Typography

- **Heading Font:** Plus Jakarta Sans
- **Body Font:** Plus Jakarta Sans
- **Mood:** enterprise, B2B, professional, dark premium, modern, approachable, legible
- **Google Fonts:** [Plus Jakarta Sans + Plus Jakarta Sans](https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:ital,wght@0,400;0,600;0,700;0,800;1,400)

Dashboard and public-site default. Login and registration currently use Inter in their standalone auth shell.
The dashboard body defaults to 14px; `.text-sm` is 13px and `.text-xs` is 11px. Reserve the smallest style for secondary metadata and check contrast/readability before using it for task instructions.

**CSS Import:**
```css
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:ital,wght@0,400;0,600;0,700;0,800;1,400&display=swap');
```

### Spacing scale

| Suggested scale | Value | Usage |
|-------|-------|-------|
| `xs` | `4px` / `0.25rem` | Tight gaps |
| `sm` | `8px` / `0.5rem` | Icon gaps, inline spacing |
| `md` | `16px` / `1rem` | Standard padding |
| `lg` | `24px` / `1.5rem` | Section padding |
| `xl` | `32px` / `2rem` | Large gaps |
| `2xl` | `48px` / `3rem` | Section margins |
| `3xl` | `64px` / `4rem` | Hero padding |

These are a recommended scale, not CSS variables currently defined in the dashboard.

### Shadow Depths

| Level | Value | Usage |
|-------|-------|-------|
| `--shadow-sm` | `0 1px 2px rgba(0,0,0,0.45)` | Cards and subtle lift |
| `--shadow-md` | `0 12px 32px rgba(0,0,0,0.5)` | Menus and elevated panels |
| `--shadow-lg` | `0 28px 80px rgba(0,0,0,0.6)` | Dialogs and overlays |

---

## Shipped component patterns

These values reflect `aios/dashboard/templates/base.html`. Prefer its shared classes and semantic variables over copying raw styles. Some individual templates still diverge; treat those as legacy exceptions to review, not new guidance.

### Buttons

```css
/* Primary action uses the green brand; secondary action is a neutral surface. */
.btn { min-height: 2.125rem; padding: 0.5rem 0.9rem; border-radius: var(--radius-sm); }
.btn-primary { background: linear-gradient(180deg, #2af0b5, #00d492); color: #04130e; }
.btn-ghost { background: var(--bg-elevated); color: var(--text-secondary); border: 1px solid var(--border); }
.btn-danger { color: var(--red); border: 1px solid rgba(240,82,82,0.45); background: transparent; }
/* .btn-sm is compact at 1.75rem; use a larger tap target on touch-first screens. */
```

### Cards

```css
.card {
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.25rem;
  box-shadow: var(--shadow-sm);
}

.card-hover:hover {
  border-color: var(--border-hover);
  box-shadow: var(--shadow-md);
  transform: translateY(-1px);
}
/* Hover treatment is opt-in via .card-hover; ordinary cards stay stationary. */
```

### Inputs

```css
.input {
  min-height: 2.25rem;
  padding: 0.55rem 0.7rem;
  color: var(--text);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font: inherit;
  font-size: 0.8125rem;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}

.input:focus {
  border-color: var(--accent);
  box-shadow: var(--ring);
}
```

### Modals

```css
dialog { color: var(--text); background: var(--bg-elevated); border: 1px solid var(--border-hover); border-radius: 16px; box-shadow: var(--shadow-lg); }
dialog::backdrop { background: rgba(4,6,8,0.72); backdrop-filter: blur(6px); }
```

---

## Style Guidelines

**Style:** Dark premium operations dashboard

**Keywords:** Dark surfaces, green accent, clear operational status, dense but scannable, practical B2B, grounded data visualization

**Best For:** AI agent operations, conversations, CRM, revenue workflows, and platform administration

**Key Effects:** Subtle surface gradients, visible focus rings, clear state borders, restrained shadows, reduced motion

### Page Pattern

**Pattern Name:** Operator home + task-focused workspaces

- **Dashboard home:** Needs-attention queue first; revenue and usage summaries after operational work.
- **Workspaces:** Page title and short purpose > primary action > filters/controls > task list or detail > contextual help/empty state.
- **Setup:** Explain the outcome, show a small number of choices, then reveal advanced configuration when needed.
- **Public site:** State one customer outcome in the hero, show proof and product examples, then give a clear access/contact path.

---

## Anti-Patterns (Do NOT Use)

- ❌ Randomly switching between light and dark surfaces
- ❌ Neon colors as the only way to distinguish status
- ❌ AI purple/pink gradients that replace the established green brand
- ❌ Exposing raw provider IDs, webhook payloads, or implementation notes in routine setup steps

### Additional Forbidden Patterns

- ❌ **Emojis as icons** — Use SVG icons (Heroicons, Lucide, Simple Icons)
- ❌ **Missing cursor:pointer** — All clickable elements must have cursor:pointer
- ❌ **Layout-shifting hovers** — Avoid scale transforms that shift layout
- ❌ **Low contrast text** — Maintain 4.5:1 minimum contrast ratio
- ❌ **Instant state changes** — Always use transitions (150-300ms)
- ❌ **Invisible focus states** — Focus states must be visible for a11y

---

## Pre-Delivery Checklist

Before delivering any UI code, verify:

- [ ] No emojis used as icons (use SVG instead)
- [ ] All icons from consistent icon set (Heroicons/Lucide)
- [ ] Every interactive target is semantic and keyboard-operable; pointer cursor alone is not sufficient
- [ ] Focus states remain visible against dark surfaces
- [ ] Check text and status contrast to at least WCAG AA; do not rely on color alone
- [ ] `prefers-reduced-motion` is respected
- [ ] Verify layouts at 320px, 375px, 768px, 1024px, and 1440px
- [ ] Touch targets are at least 44×44px where practical, especially for primary actions
- [ ] No content is hidden behind fixed navigation or floating assistant controls
- [ ] Tables and two-pane views have a usable narrow-screen mode
- [ ] Forms have visible labels, inline errors, and persistent success/failure feedback
