# SMS Capture — Project Summary

> **Status as of 2026-05-25:** Design locked (v2, post-review). Awaiting Twilio
> account signup (Alix). No code written yet. Branch `feature/sms-capture` not
> yet created — `git checkout -b feature/sms-capture` happens at commit 1.

This doc is the single source of truth for the SMS/voice/screenshot capture
product. Read this first before picking the work back up.

## What we're building

A dedicated DailyNest phone number that parents can text, send screenshots to,
or leave voice memos for. Anything they send becomes a digest item or action
item, surfaced in the next brief that fits her schedule.

Three modalities on one number, ranked by the order moms actually use them:

1. **Screenshot** — a flyer, a teacher email, a class WhatsApp message.
   One-thumb capture from the dinner counter or the school pickup line.
   This is the wedge.
2. **Text note** — "remind me, Friday is pajama day"
3. **Voice memo** — talked into the phone on the carpool line

Plus an optional **group chat passive listening** path: parent adds the
DailyNest number to a class/team WhatsApp/SMS group, DailyNest silently
extracts the important bits (playdates, picture day, drinks) and folds them
into the digest. No auto-replies in groups, but one trust-establishing join
message — see Decision D.

## Product decisions locked (v2)

| Decision | Choice |
|---|---|
| **A — Where activation lives** | Dashboard pill + drawer + dismissable banner, same pattern as the household "Add another inbox" flow. NOT a blocking post-Stripe step. Settings has a permanent "Your DailyNest number" section. Default visible, skippable, never blocks the dashboard. Pre-fill from Stripe-collected phone where available. |
| **B — Announcement** | Two emails, phased. #1 to the trio (Alix + Becky + JP) when Phase 1 ships. #2 to everyone when Phase 2 ramps. Phase 2 subject uses the brand pattern: coral upright + blue italic. |
| **C — Digest footer** | "Text us anything — we'll add it to your brief" line on for unactivated users. Off once activated. |
| **D — Group chat behavior** | Silent extract for messages, plus ONE join-message and a recognizable Twilio display name. Detected via `From != verified phone`. The join message: *"Hi — I'm a calendar assistant for [first name]. I never reply. Reply STOP to remove me."* Display name: "[First name]'s DailyNest". |
| **E — Household scope** | Each household gets one shared number by default. Both members can text it. Each member's incoming messages tag the same shared household state. A future "two numbers per household" option is parked. |
| **F — Confirmation reply** | Time-aware, brand-voice: *"Saved. It'll be in your 7 AM brief (in 4 hrs)."* References HER actual next digest time, not "tomorrow." 60-second debounce so rapid-fire input batches into one reply. |

## Two paths, one number

**Path 1 — 1:1 capture (primary product).** Parent texts the number directly.
DailyNest replies once (60s debounced batch) with a time-aware confirmation.
Item lands in her next brief.

**Path 2 — Group chat passive listening (gated test).** Parent adds the number
to a group chat. DailyNest sends one join-message (Decision D), then never
replies again. Items appear in the digest tagged with the group source ("from
your class WhatsApp").

Path 2 starts gated to Alix only (not the full trio) behind a feature flag.
Ramp criteria below.

### Group chat noise reduction

- **Regex pre-filter** — drop pure chatter ("lol", "👍", "ok"), only forward
  signal-bearing messages to Claude
- **15-minute batching** — collect group messages in windows so a thread of 20
  replies becomes one extraction call, not 20
- **Source tag in digest** — every group-derived item shows where it came from
  so the parent can ignore false positives without losing context

## Three modalities

| Modality | Pipeline |
|---|---|
| Screenshot | Twilio webhook with MMS → download from Twilio media URL → Claude Vision (`claude-sonnet-4-6`) → text → same path as text |
| Text | Twilio webhook → store → Claude classify → digest item / action item |
| Voice memo | Twilio webhook with audio → download → OpenAI Whisper transcribe (with per-user vocab prompt of kids' names + nicknames + school + activities) → same path as text |

Per-user Whisper vocab prompt: pull from `children.name`, `children.nicknames`,
`children.school`, `children.activities` so "Lyla" doesn't become "Layla",
"Ly" doesn't become "Lee", and "Avenues" doesn't become "avenues" (lowercase).
The `nicknames` column was added in the migration at `database.py:570` — use
it.

## Twilio signup (Alix's homework)

### Sitting 1 — Account + test number (~15 min)

1. Go to `twilio.com/try-twilio`. Sign up with `alixgrosbard@gmail.com`.
2. Verify email + phone.
3. Grab **Account SID + Auth Token** from console home. Save both to your
   password manager. You can send the SID in chat. **Never paste the Auth
   Token in chat** — I'll have you put it in Render env vars directly.
4. Add payment method. Set auto-recharge to $20 (default).
5. Phone Numbers → Buy a Number → US, Local, SMS + MMS capability, NYC area
   code (212 or 718). ~$1.15/month.
6. After purchase: open the number's settings → set **Caller ID / Friendly
   Name** to "DailyNest" (the per-customer display name "[First]'s DailyNest"
   gets set programmatically when group-chat activates in commit 7).

### Sitting 2 — A2P 10DLC registration (~30 min)

Required to send/receive SMS at any volume in the US. Because you have an LLC
+ EIN, you go on the **Standard Brand** track (no throughput cap, 1–4 day
approval).

Console → Messaging → Regulatory Compliance → A2P 10DLC.

**Brand registration (one-time $4):**
- Legal business name (your LLC)
- EIN
- Business address
- Website: dailynest.io
- Entity type: LLC
- Industry: Software / SaaS
- Estimated monthly volume: 10,000

**Campaign registration (one-time $10 + $2/mo):**
- Use case: **Mixed** (covers confirmations, alerts, and capture)
- Campaign description (drafted, ready to paste — see below)
- Help message (drafted)
- 5 sample messages (drafted)
- Opt-in description
- Opt-out keywords: STOP, CANCEL, END, QUIT, UNSUBSCRIBE
- Help keywords: HELP, INFO

**Drafted copy is in the prior conversation transcript** at
`~/.claude/projects/-Users-alix-anfang-dailynest/42d95f01-b155-40a1-85fb-871a0ea27812.jsonl`
— grep for "campaign description" if you need to re-pull it.

## Build plan — 7 commits on `feature/sms-capture`

| # | Commit | Twilio creds needed? |
|---|---|---|
| 1 | `git checkout -b feature/sms-capture`. SQL migration: `sms_numbers`, `sms_messages`, `sms_extractions`, `sms_groups` tables — each scoped by `household_id` with an index, matching the multi-account household pattern at `database.py:1332-1349`. Three new columns on `households` (`sms_twilio_number`, `sms_display_name`, `sms_provisioned_at`) for the per-household Twilio number (Decision E). Per-user verification state lives in `sms_numbers` rows, not in new `users` columns. | No |
| 2 | Env vars (`TWILIO_*`, `OPENAI_API_KEY`) + Twilio client wrapper in `twilio_client.py`. Add `twilio` and `openai` to `requirements.txt`. | Account SID + Auth Token |
| 3 | Inbound webhook `/webhooks/twilio/sms` — 1:1 mode first. Signature verification via `X-Twilio-Signature`. Persist message, kick async extraction. Idempotent on Twilio message SID. | Yes |
| 4 | Confirmation reply path — time-aware copy ("Saved. It'll be in your 7 AM brief (in 4 hrs).") with 60-second debounce so rapid-fire input batches into one reply. Brand voice per CLAUDE.md. | Yes |
| 5 | Activation surface on dashboard: pill in the action row + drawer modal + dismissable banner, same pattern as templates/dashboard_v3.html household pairing UI. Settings page "Your DailyNest number" section. Twilio Verify for phone confirmation. Conditional on `sms_numbers.verified_at IS NULL`. **Phone pre-fill from Stripe deferred** — Stripe Checkout doesn't collect phone today, and lighting it up there is an unrelated change. | Yes |
| 6 | Outbound alert evaluator (shadow mode first — log what would have sent, don't send). SMS-derived item dismissals feed `log_engagement_event(... 'dismissed' ...)` so LUP learns from the same signal channel as email. | Yes (for ramp) |
| 7 | Group chat extraction (gated to alixgrosbard only via feature flag). Sends ONE join-message when the number is first added to a group. Sets the per-customer display name programmatically on the Twilio number. | Yes |

(Old commits 5 and 7 are merged into the new commit 5. Old marketing-page
work folds into a separate non-blocking landing-section update done outside
this branch sequence.)

Commits 1 and the structure of 6 can start without Twilio credentials.
Everything else waits on Sitting 1.

## Technical specs locked

- **Webhook signature verification:** `X-Twilio-Signature` header validated
  via Twilio's HMAC-SHA1 helper. Fail-closed if `TWILIO_AUTH_TOKEN` env var
  is unset.
- **Group detection:** if inbound `From` ≠ a verified user phone in
  `sms_numbers`, treat as group chat. If from a known user, treat as 1:1.
- **Idempotency:** Twilio message SID stored as unique key on `sms_messages`.
  Replays from Twilio's retry are no-ops.
- **Rate limits (split):** per-user 1:1 cap = 100/day. Per-group cap = 30/day
  per group. On cap-hit, send one informative reply ("We're paused for the
  day to avoid noise. Reply RESUME or email us anything else.") and stop —
  never silent-drop.
- **Whisper model:** `whisper-1` with `prompt` parameter set to the per-user
  vocab string (name + nicknames + school + activities).
- **Vision model:** Claude `claude-sonnet-4-6` (cheaper than Opus, accurate
  enough for flyer/screenshot text).
- **Extraction model:** Claude `claude-sonnet-4-6` reusing the
  `claude_parser.py` event/action prompt structure. The current
  `_parse_batch` (claude_parser.py:753+) is email-shaped — extract the
  classification core into a callable that accepts a generic
  `{source, text, known_children}` payload so SMS and email share one prompt
  path.
- **LUP integration:** an SMS-derived item that gets dismissed must call
  `log_engagement_event(... 'dismissed' ...)` so the dismiss-learning system
  trains on the same signal as email. Calendar-add positive signal already
  ships per commit `2bc0c8b`; SMS items inherit it automatically by going
  through the same `confirm_event` path.
- **Household scope:** every new SMS table carries `household_id` and an
  index. The webhook resolves inbound `From` → user → household, and all
  state writes use the household. Both paired members can text the same
  number; the digest they share absorbs both inputs.
- **Per-customer display name:** set on the Twilio number programmatically
  when the group-chat path activates in commit 7. Format: "[First]'s
  DailyNest" (e.g., "Sarah's DailyNest").

## What's NOT decided (open questions)

- **Group chat ramp criteria** — accuracy on Alix's trio test before opening
  to others. Need a labeled gold set or manual review pass. Plus a
  **TCPA / two-party consent legal review** before Phase 2 — California and
  ~10 other states are all-party-consent, and silently processing a group
  chat where other parents haven't opted in is the exposure. Trio test (all
  informed friends) is fine; Phase 2 needs counsel sign-off.
- **Outbound alert rules** — what counts as "urgent enough to text"? Locked
  in shadow mode for commit 6 so we can see what the system would have sent
  before any real outbound goes live.
- **Pricing at scale** — at ~10K active users, SMS + MMS + Whisper + Vision
  ≈ $9k/month. Default for Phase 1: included with the existing subscription.
  Phase 2 announcement should land as "included with your plan" — not "free"
  — and revisit at 5k MAU.
- **MMS file retention** — Twilio holds media for ~7 days. Download + store
  in `/var/data/sms_media/` keyed by message SID. Render disk mount confirmed
  at `render.yaml:28`.
- **Marketing page** — handled outside this 7-commit sequence as a
  non-blocking landing-section update.

## Where this picks back up

When Alix has Twilio Account SID:
1. Set Render env vars (web service): `TWILIO_ACCOUNT_SID`,
   `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`,
   `TWILIO_VERIFY_SERVICE_SID` (Verify service is created in Twilio
   Console → Verify → Services → "Create new" — its SID starts with
   `VA…`), `OPENAI_API_KEY`.
2. Run `git checkout -b feature/sms-capture`.
3. Start with commit 1 (SQL migration with `household_id` on every new
   table).
4. Walk commits 2 → 7 with per-commit approval (per the standing rule).
5. Phase 1 ramp: alixgrosbard, beckykatzdavis, jpkafenbaum only. Group-chat
   path (commit 7) gated to alixgrosbard alone for the trio test.
6. Phase 2 ramp: everyone, gated on TCPA legal sign-off. Send announcement
   email #2.

## Related files in repo

- `CLAUDE.md` — project orientation (read first, always). Brand voice rules
  for confirmation-reply copy live here.
- `LUP.md` — Learned User Patterns; same gated-rollout pattern we'll mirror.
  SMS dismissals feed the same engagement-event channel.
- `CHIEF_OF_STAFF.md` — admin briefing system; SMS metrics plug in here.
- `claude_parser.py` — `_parse_batch` at line 753+; needs a small refactor in
  commit 3 to accept a generic payload shape so SMS and email share the
  prompt path.
- `smart_scanner.py` — `_load_user_context` at line 664+; the canonical
  per-user vocab loader to reuse for Whisper prompts.
- `email_service.py` — `_build_rescue_v2_html` at line 285; the branded HTML
  shell the two announcement emails reuse.
- `database.py` — household-scoping pattern at line 1332-1349 (14 per-user
  tables already follow this). New SMS tables match this pattern.
- `templates/dashboard_v3.html` — household pairing pill + drawer + banner;
  the activation UX (commit 5) copies this structure.
- `render.yaml` — line 28, `/var/data` mount confirmed for MMS media storage.
