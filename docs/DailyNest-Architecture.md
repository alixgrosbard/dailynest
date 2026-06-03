# DailyNest — Architecture Overview

*A pre-call brief on how DailyNest is built. Early-stage, low-volume, one-person team — the stack is deliberately simple.*

## What it is

DailyNest turns a parent's Gmail into a clean **daily "school inbox" digest**: it connects to the parent's Gmail, scans for school/activity emails, uses Claude to extract events and action items, and emails a tidy daily summary. Subscription product (~$240/year). Audience: busy parents of school-age kids.

## High-level architecture

The entire web app is a **single Flask service** (`web_server.py`) that serves the customer dashboard, Google-OAuth onboarding, Stripe billing, the blog, and an admin surface. It runs on **Render** as one **gunicorn web service** (single worker, 240-second request timeout), backed by **SQLite on a Render persistent disk** — there is no separate database server. Schema and migrations live inline in a single data-access module (`database.py`). Per-user Google OAuth tokens are encrypted at rest.

Scheduled work is driven by **APScheduler running in-process inside the web service**, on each customer's own timezone. Slow jobs are dispatched to background daemon threads so a long-running digest never blocks the live site. A handful of **Render cron jobs** handle other scheduled background work by calling admin HTTP endpoints on the web service (rather than touching the SQLite file directly, since a Render disk is 1:1 with a service).

## The digest pipeline (per customer, per run)

1. **Pull** recent mail via the **Gmail API** (per-user OAuth tokens).
2. **Classify** which emails are kid/school-related — first-pass filter (`smart_scanner.py`).
3. **Extract** structured events + action items from the relevant emails using **Claude** (`claude_parser.py`).
4. **Persist** the extracted items to SQLite (`pending_events`, `action_items`, …).
5. **Assemble + render** an HTML digest (`digest_sender.py`) through a stack of deterministic filters: deduplication, grade/division matching, noise filtering, duplicate-collapse, a "completeness floor" (so nothing near-term is ever silently dropped), and a byte cap for Gmail's clipping limit.
6. **Send** via **Resend**.

Entry point: `main.py:run_digest_for_user`.

## AI usage

Anthropic API. **Claude Sonnet** does the high-volume per-email classification and extraction. **Claude Opus** handles the higher-judgment passes — a daily "Chief of Staff" briefing and a new **holistic quality-review step** that re-reads the assembled digest against the family's context (kids, grades, schools) to catch duplicates, vague items, and mis-attribution before send. The quality-review pass is reversible (it demotes/flags rather than deleting) and gated behind a feature flag for staged rollout.

## Stack at a glance

| Layer | Choice |
|---|---|
| Backend | Python · Flask (single-file) · gunicorn on Render |
| Database | SQLite on a Render persistent disk |
| Email in | Gmail API + Google OAuth |
| Email out | Resend |
| AI | Anthropic API — Sonnet (parse/classify), Opus (briefing + quality review) |
| Scheduling | APScheduler in-process + Render cron jobs |
| Payments | Stripe (subscriptions + customer portal) |
| DNS / hosting | Namecheap (DNS) · Render (web + cron) |

## Data model (SQLite, simplified)

Users belong to **households** (paired parents share kid-state). Core tables: `users`, `user_tokens` (encrypted OAuth), `children`, `pending_events`, `action_items`, `digest_history`, `digest_recipients`, plus per-feature tables. Migrations are additive (`CREATE TABLE IF NOT EXISTS` + guarded `ALTER`), run inline at boot.

## Known tradeoffs / good things to discuss on the call

- **SQLite-on-a-disk + a single gunicorn worker.** Fine at current volume; when does it become the bottleneck, and what's the cleanest next step (Postgres? more workers? a real job queue) without over-building too early?
- **In-process scheduler vs. a dedicated worker/queue** for the digest jobs (currently daemon threads inside the web process).
- **~15 chained deterministic filters + one AI pass** to shape the digest — is that the right balance, or should more of the judgment move into a single grounded model call?
- **Reliability & observability for a one-person team:** error tracking, automated backups of the SQLite disk, and alerting on failed digest runs.
- **Cost/latency of per-digest AI calls** as the customer base grows.
