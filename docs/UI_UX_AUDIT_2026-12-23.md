# AIOS UI/UX audit — 2026-12-23

## Executive summary

AIOS has a coherent visual base: a dark, high-contrast brand palette, a shared dashboard shell, responsive desktop/mobile navigation, keyboard focus styling, reduced-motion support, and useful empty states. The central UX problem is product complexity. The dashboard combines conversation work, agent configuration, CRM, prospecting, automation, analytics, security, and platform setup. Two view modes, a long navigation tree, many settings, and dense home content make it hard to know what to do next.

The best next step is to make the primary jobs obvious: **handle conversations**, **keep agents healthy**, and **move revenue work forward**. Keep advanced configuration available, but make it contextual and progressive. Improve the common shell and task flows before adding more dashboard content.

## Scope and confidence

- Reviewed the shared dashboard shell and home screen, navigation variants, settings, agents, conversations, CRM/leads/approvals/analytics templates, the public website entry point, the native web shell, and the saved design system.
- The dashboard contains 93 HTML files recursively: 85 page/modal templates, seven underscore-prefixed partials, and the shared base layout. Every file was inventoried and scanned for page headings, forms/controls, native alerts, and inline event handlers. In-depth UX review covered shared shell, both home modes, inbox, agent setup/operations, CRM/leads, automation, settings, WhatsApp, billing/analytics, ARVO, and admin/operations examples. This was not a rendered review of every conditional state or a full WCAG conformance test.
- The `ui-ux-pro-max` reference search returned generic SaaS guidance, but its generated palette and component examples conflicted with the existing product tokens. I did not treat those generated colors/components as product decisions.
- Findings below describe code evidence and UX risk. Mobile layout, contrast, keyboard flows, and touch targets still need browser/device verification.

## What is already working

1. **A recognizable visual system.** The app uses shared semantic color variables, Plus Jakarta Sans, consistent rounded surfaces, and a clear green accent in [`base.html`](../aios/dashboard/templates/base.html:20). The website uses the same core identity in [`index.html`](../website/index.html:13).
2. **Useful responsive structure.** The desktop sidebar changes to a fixed mobile bottom bar, and the layout switches at 768px. Safe-area insets are included for the mobile navigation ([`base.html`](../aios/dashboard/templates/base.html:215), [`base.html`](../aios/dashboard/templates/base.html:392)).
3. **Good accessibility starts.** Shared focus-visible outlines, semantic `<main>`, `aria-current`, labeled controls, and a reduced-motion media query are present ([`base.html`](../aios/dashboard/templates/base.html:84), [`base.html`](../aios/dashboard/templates/base.html:439), [`base.html`](../aios/dashboard/templates/base.html:741)).
4. **Actionable operational information.** The home screen surfaces unverified active agents, pending approvals, handovers, unanswered questions, and overdue follow-ups ([`dashboard.html`](../aios/dashboard/templates/dashboard.html:40)). This is valuable product differentiation.
5. **Helpful empty states and safety context.** Agent and conversation pages explain what to do when empty; destructive conversation deletion asks for confirmation ([`agents.html`](../aios/dashboard/templates/agents.html:209), [`conversations.html`](../aios/dashboard/templates/conversations.html:44)).

## Highest-impact findings

### P0 — The home screen mixes urgent work with summary/reporting

The first screen can contain onboarding, an agent verification warning, approvals, handovers, unanswered messages, overdue follow-ups, in-progress missions, usage rings, four KPIs, a revenue goal, and financial health. Each element is individually relevant, but the aggregate can bury the next action and create a long scroll before users reach operational detail ([`dashboard.html`](../aios/dashboard/templates/dashboard.html:1), [`dashboard.html`](../aios/dashboard/templates/dashboard.html:40), [`dashboard.html`](../aios/dashboard/templates/dashboard.html:100)).

**Improve:** Make a compact “Needs attention” block the first meaningful section, ordered by urgency and impact. Show a short count and one clear next action per item, with “view all” links. Put performance KPIs and historical summaries below it or behind a summary tab. Preserve the current useful signals but avoid repeating them across separate cards.

**Measure:** Time to reach and complete the first urgent action; percentage of home visits that open one of the surfaced work items; scroll depth before first action.

### P0 — Navigation exposes too many product concepts at the same level

The advanced navigation has groups for principal, commercial, operations, intelligence, and more; the simple mode has a different information architecture ([`base.html`](../aios/dashboard/templates/base.html:715), [`base.html`](../aios/dashboard/templates/base.html:738)). The shell also renders dynamic agent and conversation lists above the main navigation, initially as “Carregando…” links ([`base.html`](../aios/dashboard/templates/base.html:693)). This means users must learn both a large feature map and two separate modes, while the top of the sidebar can change after asynchronous content loads.

**Improve:** Organize around a small number of user jobs: **Inbox**, **Revenue** (CRM/leads/funnels/contracts), **Agents** (agents/skills/knowledge), and **Automations & insights**. Keep account, integrations, and security in a clearly separated administration area. Move recent conversations/agents into optional, bounded shortcuts below core navigation, with a stable skeleton and an explicit empty state. Let the user’s default mode persist, and explain the practical difference between Simple and Advanced the first time they switch.

**Measure:** Navigation time to common tasks, use of search versus navigation, mode switching, and abandonment after entering configuration pages.

### P1 — Mobile navigation is compact but its discoverability and touch comfort are uncertain

The mobile bar scrolls horizontally, each item has a minimum basis of 3.4rem, labels use 10px text, and extra links are hidden until `.expanded` ([`base.html`](../aios/dashboard/templates/base.html:215)). On smaller devices this can make destinations hidden off-screen or visually hard to scan; the source does not prove that the expansion affordance is obvious or that all controls reach 44×44 CSS pixels.

**Improve:** Keep four or five primary destinations visible without horizontal scrolling and put the rest in an explicit “More” sheet/menu. Give every icon a visible label, keep active state semantic, and size the whole touch target to at least 44×44px. Ensure the current route remains discoverable when it lives under More. Check the home indicator/safe area and floating assistant overlap at 320–430px widths.

**Measure:** Task completion at 320, 375, and 430px; mis-taps; horizontal-scroll use; reachability with one hand.

### P1 — Settings is a large, mixed-purpose form

The settings screen combines language, service/API keys, storage, SMTP, meeting providers, Google connections, coach controls, and operational settings in one long form with three client-side tabs ([`settings.html`](../aios/dashboard/templates/settings.html:1), [`settings.html`](../aios/dashboard/templates/settings.html:23)). Credential fields do have visible labels, but masked existing values and example values are both rendered through placeholders, which can make it less clear whether a blank field means “unchanged,” “not configured,” or “enter a new value” ([`settings.html`](../aios/dashboard/templates/settings.html:34)). Tabs also need keyboard behavior and panel association verified.

**Improve:** Split settings into task-oriented pages or clearly separated sections: **Connections**, **AI providers**, **Workspace**, **Notifications**, **Meetings**, and **Team & security**. Each integration should show current connection state, account, required setup, last successful check, and a contextual connect/test/disconnect action. Use persistent labels and helper text; placeholders should only show examples. Keep save feedback adjacent to the section and identify which values were changed.

**Measure:** Successful connection rate, validation errors, time-to-connect, repeated visits, and support requests per integration.

### P1 — Long operations and failures often rely on native browser alerts or button text changes

The agents page uses `alert()` for test, verification, start, and error outcomes, and some buttons change their text and disable pointer events while work runs ([`agents.html`](../aios/dashboard/templates/agents.html:244)). The structural scan found native `alert()` calls in 17 of the 93 template files, including channel, calendar, billing, wizard, lead, WhatsApp, and admin backup flows. Native alerts interrupt the workflow and do not provide persistent context; changing text alone can leave keyboard/screen-reader state unclear.

**Improve:** Use inline status regions for operation progress, completion, and errors; add `role="status"`/`aria-live="polite"` where appropriate, preserve the original button label, and expose a real disabled/busy state (`aria-busy`, disabled). Keep errors near the affected agent and provide a next action such as retry or inspect logs.

**Measure:** Retry success, repeated clicks, time to recover, and keyboard/screen-reader completion.

### P1 — Conversation list metadata is technical and some actions are tiny

Conversation rows foreground a truncated internal ID, date, and message count, while channel, handover state, and assignment are badges. Delete is a small 0.65rem action in the row ([`conversations.html`](../aios/dashboard/templates/conversations.html:20)). Those details can be useful to operators, but they are weaker than a customer/contact identity and latest message preview for choosing what to open.

**Improve:** Lead with a recognizable contact/phone/lead name and latest message excerpt, then show channel, last activity, unread/needs-human state, and assigned agent. Move deletion to a secondary overflow menu and make the target comfortably touchable. Keep technical IDs in details/copy actions.

**Measure:** Time to identify the right conversation, mis-open rate, and accidental destructive actions.

This issue is stronger in Simple mode: the inbox labels conversations with a truncated internal ID, and the clickable row is a `<div>` with an `onclick` handler instead of a native link/button. The two-column layout is hard-coded to a 320px left column and at least 500px height, with no template-local narrow-screen breakpoint ([`simple_inbox.html`](../aios/dashboard/templates/simple_inbox.html:23), [`simple_inbox.html`](../aios/dashboard/templates/simple_inbox.html:36)). This creates a likely mobile overflow risk and means the row’s keyboard behavior depends on JavaScript elsewhere; both need rendered verification.

**Improve:** Use a semantic link for each conversation row; make the list single-column on narrow screens with a clear back-to-list action; use the available contact identity and latest message preview as the primary text. Do not rely on technical IDs as the user’s main recognition cue.

### P1 — The “simple” mode still exposes a separate and partially technical operating model

Simple home has its own KPI and attention block, while the advanced home has a different summary and navigation model ([`simple_home.html`](../aios/dashboard/templates/simple_home.html:1), [`dashboard.html`](../aios/dashboard/templates/dashboard.html:1)). The simple inbox says “WhatsApp” and “Cliente” but renders truncated conversation IDs as the available identity ([`simple_inbox.html`](../aios/dashboard/templates/simple_inbox.html:43), [`simple_inbox.html`](../aios/dashboard/templates/simple_inbox.html:73)). Its setup wizard, by contrast, has clear progressive steps, strong labels, and 44px+ controls ([`simple_assistant_wizard.html`](../aios/dashboard/templates/simple_assistant_wizard.html:1)). This suggests the product can keep simple-mode onboarding strong while aligning its daily operating screens with real customer context.

**Improve:** Use a single shared operational model across modes; make Simple mode reduce configuration detail, not change where core work is found or how a conversation is identified. Keep the wizard’s progressive disclosure and readable field treatment as a pattern for other setup tasks.

### P2 — The design-system artifact contradicts the actual interface

The master file correctly lists the dark green palette, but later component samples specify a blue primary button, dark text, white cards, and white modal surfaces ([`MASTER.md`](../design-system/pixor-platform/MASTER.md:20), [`MASTER.md`](../design-system/pixor-platform/MASTER.md:71)). These examples conflict with the production dashboard tokens and can cause future pages to drift.

**Improve:** Replace generated component examples with real tokens and real component contracts from the dashboard. Document semantic status colors, type scale, spacing, focus, button states, form field states, card variants, and responsive breakpoints. Record light/dark support only if it exists in the product.

**Measure:** New pages using tokens without one-off values; visual consistency across a template inventory.

### P2 — Visual polish and information density are uneven across the template surface

The shared shell is tokenized, but representative task templates contain many inline styles and very small secondary labels, including 0.6rem metadata in conversation rows. Settings embeds integration controls and explanatory copy in a dense single form. This makes consistency and responsive tuning harder over time.

**Improve:** Extract a small set of reusable primitives for page headers, filters, status banners, empty states, inline feedback, and list rows. Use a consistent type scale with readable secondary text; keep the high-density operator views compact only where scanning is the dominant task. Avoid broad visual rewrites before the information hierarchy is settled.

### P2 — Integration and operations screens leak implementation detail into routine actions

The WhatsApp instance screen places provider terms, webhook paths, gateway notes, and raw response JSON in the same area as connect/status actions; status currently opens a native alert with a JSON payload ([`whatsapp_instances.html`](../aios/dashboard/templates/whatsapp_instances.html:12), [`whatsapp_instances.html`](../aios/dashboard/templates/whatsapp_instances.html:64)). The voice setup screen includes provider/model identifiers, token-rate estimates, letter-grade quality labels, and deployment notes in its setup flow ([`voice.html`](../aios/dashboard/templates/voice.html:32), [`voice.html`](../aios/dashboard/templates/voice.html:69)). This may be appropriate for platform operators, but it increases cognitive load for users whose task is simply “connect WhatsApp” or “create a voice agent.”

**Improve:** Put the user task and connection health first. Show technical details in an expandable “Troubleshooting / advanced details” area, and summarize status in plain language with a next action. Present model selection as a short set of labeled outcomes (cost, latency, voice quality) with technical model IDs available on demand. Replace raw JSON alerts with a structured status panel and a copy-details action.

**Measure:** Setup completion by user type, time to successful connection, help/error expansion rate, and repeated status checks.

### P2 — The public home page makes the first product explanation work too hard

The hero paragraph combines product definition, AIOS/ARVO relationship, several use cases, intended audience, and governance promises in one block; the primary navigation also exposes six product-section links plus docs and an access CTA ([`index.html`](../website/index.html:398), [`index.html`](../website/index.html:425)). The copy is precise, but a first-time visitor must parse many concepts before choosing a next step.

**Improve:** Lead with one concrete outcome and one audience statement, then offer two distinct paths such as “Explore what AIOS automates” and “See revenue controls.” Explain the AIOS/ARVO relationship in a short visual or progressive section. Keep governance details available nearby without making the hero paragraph carry the entire product model.

**Measure:** First meaningful CTA click, scroll-to-first-proof, access CTA completion, and comprehension in a five-second first impression test.

## Full template inventory coverage

All 93 HTML files were included in the structural inventory. The detailed findings above focus on representative flows; sibling screens below inherit shared-shell issues unless they have local styles or interaction patterns. This inventory makes the boundary explicit and provides a route-family checklist for the rendered follow-up.

| Family | Templates inventoried |
|---|---|
| Shared shell and partials | `base.html`, `_auth_style.html`, `_meet_app.html`, `_model_picker.html`, `_teams_tabs.html`, `_usage_rings.html`, `_whatsapp_send_draft_dialog.html`, `_whatsapp_tabs.html`, `quick_agent_modal.html` |
| Home and simple mode | `dashboard.html`, `simple_home.html`, `simple_inbox.html`, `simple_assistant_wizard.html`, `simple_assistants.html`, `simple_knowledge.html` |
| Agents and teams | `agents.html`, `agent_form.html`, `agent_canvas.html`, `agent_skill.html`, `skills.html`, `versions.html`, `wizard.html`, `voice.html`, `teams.html`, `team_form.html`, `teams_map.html` |
| Conversations and channels | `conversations.html`, `conversation_detail.html`, `approvals.html`, `channels.html`, `channel_form.html`, `calendar.html`, `evolution.html`, `whatsapp_instances.html`, `whatsapp_risk.html`, `whatsapp_templates.html`, `whatsapp_template_connect.html`, `whatsapp_template_edit.html`, `meet_dash.html` |
| CRM, revenue, and ARVO | `crm.html`, `crm_custom_fields.html`, `crm_deal_detail.html`, `crm_import.html`, `crm_import_preview.html`, `leads.html`, `funnels.html`, `funnel_detail.html`, `funnel_advisor.html`, `contracts.html`, `control_center.html`, `proposal.html`, `weekly_sales_report.html`, `coach.html`, `lojista.html`, `arvo/control_center.html`, `arvo/evidence.html`, `arvo/financial_impact.html`, `arvo/findings.html` |
| Automation and work | `automations.html`, `automation_detail.html`, `automation_compare.html`, `automation_run.html`, `autoscale.html`, `routines.html`, `routine_detail.html`, `missions.html`, `mission_detail.html`, `dashboard/workflow_templates.html`, `one_person_os.html` |
| Account, insight, and platform tools | `login.html`, `register.html`, `settings.html`, `members.html`, `billing.html`, `analytics.html`, `security_preapprovals.html`, `files.html`, `file_view.html`, `knowledge.html`, `connectors.html`, `marketplace.html`, `lab.html`, `promptlab.html`, `sandbox.html`, `dev.html` |
| Administration | `admin/orgs.html`, `admin/org_detail.html`, `admin/client_view.html`, `admin/fleet.html`, `admin/runtime.html`, `admin/dlq.html`, `admin/backup.html`, `admin/cost_calculator.html` |

## Cross-product review

| Surface | Current strengths | Main opportunity |
|---|---|---|
| Dashboard home | Operational status and revenue context are present | Prioritize a small, clear next-action queue; demote duplicated/reporting content |
| Inbox/conversations | Multi-channel and human handover states are represented | Put identity, latest message, urgency, and assignment ahead of IDs and counts |
| Agent operations | Verification and deployment state are explicit | Replace blocking alerts with accessible, persistent operation feedback |
| Settings/integrations | Breadth and setup detail are present | Break into clear tasks and show connection health in-place |
| Navigation | Responsive shell and both simple/advanced modes exist | Reduce competing concepts and make mobile “More” explicit |
| Public website | Shares brand tokens and has an accessible chat dialog structure (`website/index.html`) | Shorten the hero explanation and make the main access path easier to distinguish from product exploration |
| Native shell | `native-app/www/index.html` is a minimal “Carregando…” bootstrap page | This is a wrapper entry, not a native product screen; verify loading, offline, auth handoff, and failure states in the installed app |

## Accessibility and responsive follow-up

The shared shell has good baseline affordances, but these are the highest-value checks before calling the interface accessible:

1. Measure contrast for muted text, badges, focused states, and green text on dark surfaces; check every status without relying on color alone.
2. Verify keyboard order and focus return for the quick-agent modal, settings tabs, search overlay, assistant bubble, and “More” mobile navigation.
3. Confirm each tabs control has an associated tabpanel, correct roving focus/arrow-key behavior, and hidden-panel semantics.
4. Check real touch target dimensions, especially compact sidebar controls, tab buttons, row actions, and mobile navigation.
5. Test 320px width, 200% zoom, text enlargement, long Portuguese/Spanish/English labels, safe-area devices, and landscape.
6. Confirm dynamic loading and operation results are announced without moving focus unexpectedly.

## Suggested delivery sequence

### First: reduce decision load

- Design the home page around the attention queue and define its ranking rules.
- Consolidate navigation into job-based destinations and make Simple/Advanced mode semantics clear.
- Prototype mobile navigation with visible labels and a real More menu.

### Second: improve the critical loops

- Redesign conversation rows and the inbox empty/filtered/no-result states.
- Replace agent-operation alerts with inline status and recovery actions.
- Reorganize integration settings around status, setup, test, and recovery.

### Third: enforce a reliable system

- Correct `design-system/pixor-platform/MASTER.md` to match shipped tokens.
- Extract reusable page-header, status, form, list-row, and empty-state components.
- Run a rendered accessibility/responsive review across key routes and at least one route from each template family.

## Verification still needed

This document is an evidence-based source audit. It does not claim measured runtime accessibility, usability, load performance, or device-specific visual correctness. Those require rendered walkthroughs on desktop and mobile, keyboard/screen-reader checks, and task-based evaluation with representative users.
