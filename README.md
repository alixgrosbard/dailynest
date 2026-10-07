# DailyNest

DailyNest is a Gmail-powered "school inbox digest" for working parents of kids aged 5 to 12. A parent connects their Gmail, DailyNest scans for school and activity email, uses Claude to pull out events, action items, and schedule changes, flags what actually needs a parent's attention, and sends one clean summary email on the parent's own schedule. It is a hosted subscription product ($119/year, or $12.99/month; 14-day free trial) live at dailynest.io, not a script you run on your laptop.

The product is built around a household rather than a single account. Every customer belongs to a household, and two parents can pair their inboxes so events, action items, kids, and dismissals are shared across both. Beyond the daily digest, DailyNest learns which kinds of items a user dismisses and quietly stops surfacing them (always visible and reversible), runs a founder-facing Chief of Staff briefing and content pipeline, and accepts email and photos from parents through two additional inbound doors described below.

## Architecture

The core pipeline is one direction: mail comes in, gets classified and parsed, and goes out as a digest.

```
                  ┌─ Gmail scan (per-user OAuth, scheduled)
  inbound doors ──┼─ Forward-in (parent forwards a school email to their address)
                  └─ SMS / MMS (parent texts a flyer photo; OCR'd)
                             │
                             ▼
        smart_scanner.py  ── is this kid-related? (tiered rules + Claude)
                             │
                             ▼
        claude_parser.py  ── extract events / action items / schedule changes,
                             attribute to the right child
                             │
                             ▼
        database.py       ── pending_events, action_items, dismissals (SQLite)
                             │
                             ▼
        digest_sender.py  ── build HTML digest, apply LUP filtering + hide-with-reason
                             │
                             ▼
        email_service.py  ── send via Resend, to the parent + any co-parent/nanny recipients
```

Two extra inbound doors feed the same scanner/parser path as a scanned Gmail message:

- **Forward-in**: a parent forwards a school email to their own account; a Resend inbound webhook (`POST /webhooks/forward-in`, signature-verified) runs it through `forward_in.py` into the shared synthetic-email ingest.
- **SMS/MMS**: a parent texts a photo of a paper flyer to the DailyNest number; a Twilio webhook (`POST /webhooks/twilio/sms`) OCRs the image via `sms_media.py` and hands it to `sms_inbound.py`, which reuses the same ingest.

Alongside the pipeline: APScheduler runs per-user digest jobs inside the web process, and a set of Render cron jobs drive the Chief of Staff briefing, blog drafter, LUP aggregator, regression checks, sender bindings, and watchdogs by calling admin HTTP endpoints on the web service.

## File map

The essentials. See `CLAUDE.md` for the full table and every database table.

| File | What it does |
|---|---|
| `web_server.py` | All Flask routes: dashboard, onboarding, admin, billing, blog, webhooks. Very long (~22k lines) but flat and grep-able. |
| `main.py` | Per-user digest pipeline entry point (`run_digest_for_user`). |
| `database.py` | All SQLite schema and access methods. Migrations live inline in `_init_db()`. |
| `scheduler.py` | APScheduler setup and per-user digest jobs. |
| `smart_scanner.py` | First-pass classifier: is this email kid-related? |
| `claude_parser.py` | Email to structured events / action items / schedule changes. |
| `digest_sender.py` | Builds digest HTML, applies LUP filtering, calls send. |
| `email_service.py` | Resend API wrapper (`sendgrid_send` is a misleading alias, it is Resend). |
| `forward_in.py` | Forward-in inbound webhook ingest. |
| `sms_inbound.py` / `sms_media.py` | SMS/MMS inbound orchestration and image OCR. |
| `billing.py` | Stripe checkout, subscription status, webhook handler. |
| `auth.py` / `token_manager.py` | Google OAuth flow and encrypted per-user token storage. |
| `learned_patterns.py` / `lup_aggregator.py` | Learned User Patterns (the dismiss-learning system). See `LUP.md`. |
| `briefing_generator.py` | Chief of Staff briefing engine. See `CHIEF_OF_STAFF.md`. |
| `render.yaml` | Documents every Render service (web + crons). |

## Running the tests

The suite is fully mocked (no secrets, no network). `tests/conftest.py` stubs the Google, Anthropic, and cryptography SDKs.

```bash
pip install -r requirements.txt
python3 -m pytest tests/ -q --tb=short
```

The GitHub Actions workflow (`.github/workflows/tests.yml`) runs the same command on every push and pull request. The standing rule is zero new failing test names: about 65 known-red tests are quarantined as `@pytest.mark.xfail(strict=False)` (listed in `docs/qa/QUARANTINED_TESTS.md`), and any push that turns a currently-passing test red fails the job. It runs on Python 3.11.6 to match `render.yaml`.

## Deploy model

DailyNest runs on Render: one web service (`gunicorn web_server:app`, single worker, persistent disk at `/var/data` holding the SQLite DB) plus several cron services. There is no staging environment.

`git push` to `main` auto-deploys the web service. Because that restart kills every in-flight scan, parse, and digest build on the single worker, pushes follow `docs/DEPLOY_PROTOCOL.md`:

- **Blackout windows**: never push 6:30 to 8:30 AM or 6:30 to 8:30 PM Eastern. Check the clock as its own step before every push.
- **Batch to the top of the hour** and check `/admin/health` for in-flight scan/digest jobs before pushing.
- **CI is a gate, not a suggestion.** Confirm the run's conclusion after every push; a push that turns `main` red is the next thing to fix.

Long admin endpoints that iterate all users must paginate or accept a per-user scope so they don't monopolize the single worker.

## Where to go for depth

- `CLAUDE.md` — the orientation map: full file table, every DB table, the household model, env vars, Render services, conventions.
- `LUP.md` — Learned User Patterns (the dismiss-learning system), end to end.
- `CHIEF_OF_STAFF.md` — the founder-facing hourly briefing and content pipeline.
- `docs/DEPLOY_PROTOCOL.md` — the push rules above, in full, with the incidents that produced them.
- `docs/SEPTEMBER_READINESS_PLAN.md` — the plan for the September back-to-school volume spike, the highest-stakes window of the year.
