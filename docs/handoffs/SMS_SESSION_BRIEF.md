# SMS Session Brief — start here

You are the execution session for DailyNest's SMS product ("the right-moment text").
Read CLAUDE.md first and follow all house rules: default-OFF env flags read at call
time, fail-open, tests for everything, no em-dashes in customer copy, Notion
Production Log after every main push. The advisor hub (a separate Fable session)
owns product decisions; when you hit a product call or a risky judgment, stop and
surface it to Alix rather than deciding.

## State as of 2026-07-09 evening

DONE and live on main:
- sms_service.py — Twilio REST wrapper (requests + basic auth, no SDK). send_sms
  with guards in order: SMS_ENABLED flag (default OFF) -> E.164 -> opt-out
  (fail-closed) -> quiet hours 21:00-07:59 user-local -> creds. Only last-4 +
  40-char preview ever logged.
- Admin endpoints (all ADMIN_KEY fail-closed, dry-run defaults):
  /admin/sms/status, /admin/sms/setup, /admin/sms/release, /admin/sms/verify-submit,
  /admin/sms/test. Inbound webhook POST /sms/inbound (Twilio-signature-validated;
  STOP/START/HELP handled; everything else logged).
- Schema: sms_optouts, sms_log, users.phone + users.sms_opted_in_at,
  settings opt-in card (renders under SMS_ENABLED or ?sms_preview=1).
- Account state: toll-free number +18336325313 purchased (TWILIO_PHONE_NUMBER set
  in Render). Legacy local number released. Toll-free verification SUBMITTED
  2026-07-09, sid HH1fe26b65b55a80480d94192b712941ff, status PENDING_REVIEW.
  Entity: Luckie Luckie, LLC (PRIVATE_PROFIT, EIN passed transiently — never
  store the EIN in git/env). ~65 tests in tests/test_sms_service.py +
  tests/test_sms_endpoints.py.

## Immediate next steps (in order)
1. OPT-IN SCREENSHOT: Alix will provide a phone screenshot of
   /settings?sms_preview=1. Commit it as static/sms-opt-in.png (that exact path —
   it is the optInImageUrls value cited in the verification).
2. VERIFICATION WATCH: add a check of the verification status to
   /admin/sms/status (GET the Tollfree Verification by sid). Poll manually every
   day or two; carriers take 1-5 business days. If REJECTED, the response carries
   a rejection reason — fix and resubmit.
3. WHEN APPROVED: Alix sets SMS_ENABLED=1, then /admin/sms/test?to=<her
   phone>&execute=1 proves the channel.
4. PRODUCT V1 — the right-moment text (design already founder-approved in spirit;
   confirm scope with Alix before building): an evening SMS (about 19:30 local,
   before quiet hours) sent ONLY when tomorrow has a prep-style item (theme day
   dress/gear, form due tomorrow, early pickup). Copy pattern: "DailyNest: Lay
   out Lucie's team jersey tonight - Favorite Team Day at camp tomorrow." Pilot =
   founder only (users.phone + sms_opted_in_at gate + a pilot allowlist),
   then opt-in rollout via the settings card.

## Cautions
- NEVER send to anyone without sms_opted_in_at. The opt-out check is fail-closed.
- Quiet hours are law. force=True exists only for the admin test endpoint.
- Twilio's TFV API taught us its field names via live 400s (see git log
  sms_service.py) — trust the error text over docs.
- Costs money: each send ~$0.008 + number $2/mo. No loops without caps.

## DEPLOY BLACKOUT (added 2026-07-10 after the morning outage)
NEVER git push to main between 6:30-8:30am or 6:30-8:30pm ET. Your 7:0x am push
today deploy-killed 14 in-flight digest jobs mid-wave. Queue pushes outside
those windows; sends run on a single worker that restarts on every deploy.
