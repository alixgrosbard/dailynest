# Onboarding and homepage review implementation plan

**Draft created:** September 6, 2026 (ET). Filename uses the corresponding UTC date.

**Single source of truth:** [DailyNest signup project](https://www.notion.so/3d34f2f99ec5813f9c27e5268fcc5682). Cursor Tasks and Roadmap both link there. Append future decisions, changes and test results with their Eastern date; preserve earlier dated entries. This file is the implementation snapshot, not a separate project tracker.

**Goal:** Let Alix inspect an end-to-end redesigned signup and matching homepage before production changes.

**Architecture:** A local-only, static interactive design under `design/onboarding-boost/`. Use existing brand assets. No imports of DailyNest's server, no Gmail/model/email/payment calls, no production routes changed. The user approved the preview-before-card direction in this conversation and explicitly requires confirmation before deployment.

**Scope:** Family details (name, school, grade), Gmail explanation, simulated connection, resumable building/ready/quiet/error states, full sample briefing before trial, clear monthly/annual choice and Stripe handoff, confirmed trial and optional settings. Matching homepage with a visual inbox-to-briefing story. Sample data must remain explicitly labeled as demonstration content. No live claims, fake Google consent form, fake card collection or fabricated testimonials.

## Work items

- [x] Inspect latest main and live SHA separately; create isolated worktree.
- [x] Read current Notion project; claim existing Cursor card.
- [x] Trace normal and Instagram signup, reconnects, finalization, billing, and preview seams.
- [x] Build first responsive clickable draft with validation, saved draft between screens, edit/remove/same-school sibling handling, monthly/annual continuity, back navigation, and slow/error/quiet states. Full interaction QA remains pending.
- [x] Build a local-only server that serves only prototype assets and required brand files, never the repository root or secrets.
- [ ] Verify all interactions in a browser at desktop and mobile widths; inspect screenshots and fix issues.
- [ ] Record exact audit findings and backend acceptance criteria on existing project, link source artifacts and branch.
- [ ] Deliver clickable review, concise findings, production boundaries. Do not merge or deploy.

## Critical technical findings

At main `434055eac040296af358df6c1d1d55db766c1d77`, onboarding plan submission marks onboarding complete and starts background work before checkout. `_fire_first_digest_async` is not a no-send preview API. `first_letter_freeze` saves auto-released email snapshots and must not hold unpaid signup previews. The old scan-preview flow is a separate scanner, not the final letter.

Production integration needs a durable authenticated preview job and separate private artifact store. Account ownership, fingerprinted inputs, atomic deduplication, retries, expiry, zero sends, and unchanged trial/scheduler behavior require tests. `run_oneshot_digest(persist=False, strict_shadow=True)` and `render_oneshot_html(strict_shadow=True)` are candidate primitives; current active-pipeline parity and latency are unverified. Never promise seconds or declare an incomplete scan quiet. First paid delivery should reflect current source changes; do not blindly send an old preview.

## Product decisions for this prototype

- Keep school and grade; do not infer a child's identity from Gmail.
- Show outcome before setup on homepage, and explain why family fields matter.
- Keep Gmail consent genuine and distinct from the prototype's simulated boundary.
- Do not force a parent to wait for a slow preview; show progress without fabricated counts or timers and allow continuation to trial.
- Show complete sample briefing and plain trial terms, with no blurred personal-result paywall.
- The email-return link restores the preview then proceeds to real Stripe in production; the prototype demonstrates navigation only.
- Optional partner, texting and delivery-time choices come after trial confirmation; do not invent or implement messaging behavior.
- Public pricing is a time-limited offer and must be bound to server-side offer data before integration. The design uses the observed monthly/annual offer with its end date displayed and labels all payment actions as demonstrations.

## Dated activity log

### September 6, 2026 (ET)

- Inspected current code and the existing project, then drafted the isolated homepage and signup prototype. All provider handoffs use explicit simulations.
- Principal review verified desktop homepage appearance, empty-form validation, saved sample family after reload, Gmail simulation, building-to-preview, preview-to-plan, monthly selection carried to checkout, and optional-settings skip. Inspected mobile homepage and family layout at 390px. These are prototype checks, not authenticated production tests.
- JavaScript syntax passed. Builder verified Python syntax and restricted serving including traversal denial. No production source files changed.
- Remaining: Alix's design decisions, broader state and accessibility QA, real private preview orchestration, and authenticated/provider verification. Deployment and any live changes require Alix's explicit confirmation.
