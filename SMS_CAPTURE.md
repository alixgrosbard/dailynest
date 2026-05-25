# SMS Capture — Project Summary

> **Status as of 2026-05-25:** Design locked. Awaiting Twilio account signup (Alix).
> No code written yet. Branch `feature/sms-capture` exists, empty.

This doc is the single source of truth for the SMS/voice/screenshot capture
product. Read this first before picking the work back up.

## What we're building

A dedicated DailyNest phone number that parents can text, send screenshots to,
or leave voice memos for. Anything they send becomes a digest item or action
item the next morning.

Three modalities on one number:
- **Text note** — "remind me, Friday is pajama day"
- **Screenshot** — a flyer, a teacher email, a class WhatsApp message
- **Voice memo** — talked into the phone on the carpool line

Plus an optional **group chat passive listening** path: parent adds the
DailyNest number to a class/team WhatsApp/SMS group, DailyNest silently
extracts the important bits (playdates, picture day, drinks) and folds them
into the digest. No auto-replies in groups.

## Product decisions locked

| Decision | Choice |
|---|---|
| **A — Where activation lives** | Onboarding step after Stripe Checkout, before dashboard. Default yes, skippable. Settings has a permanent "Your DailyNest number" section. |
| **B — Announcement** | Two emails, phased. #1 to the trio (Alix + Becky + JP) when Phase 1 ships. #2 to everyone when Phase 2 ramps. |
| **C — Digest footer** | "Want to text us? Activate your number" line on for unactivated users. Off once activated. |
| **D — Group chat behavior** | Silent extract only (option B). No auto-reply when added to a group. Detected via `From != verified phone`. |

## Two paths, one number

**Path 1 — 1:1 capture (primary product).** Parent texts the number directly.
DailyNest replies with a one-line confirmation. Item lands in tomorrow's digest.

**Path 2 — Group chat passive listening (gated test).** Parent adds the number
to a group chat. DailyNest extracts but never replies. Items appear in the
digest tagged with the group source ("from your class WhatsApp").

Path 2 starts gated to the trio (Alix's friend group test) behind a feature
flag. Ramp only if accuracy holds.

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
| Text | Twilio webhook → store → Claude classify → digest item |
| Screenshot | Twilio webhook with MMS → download from Twilio media URL → Claude Vision → text → same path as text |
| Voice memo | Twilio webhook with audio → download → OpenAI Whisper transcribe (with per-user vocab prompt of kids' names + school + activities) → same path as text |

Per-user Whisper vocab prompt: pull from `children.name`, `children.school`,
`children.activities` so "Lyla" doesn't become "Layla" and "Avenues" doesn't
become "avenues" (lowercase).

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

## Build plan — 8 commits on `feature/sms-capture`

| # | Commit | Twilio creds needed? |
|---|---|---|
| 1 | SQL migration: `sms_numbers`, `sms_messages`, `sms_extractions`, `sms_groups` tables + columns on `users` | No |
| 2 | Env vars (`TWILIO_*`, `OPENAI_API_KEY`) + Twilio client wrapper in `twilio_client.py` | Account SID + Auth Token |
| 3 | Inbound webhook `/webhooks/twilio/sms` — 1:1 mode first. Signature verification via `X-Twilio-Signature`. Persist message, kick async extraction. | Yes |
| 4 | Confirmation reply path — one-line "Got it, you'll see this in tomorrow's digest" | Yes |
| 5 | Settings page + activation flow (Twilio Verify for phone confirmation) | Yes |
| 6 | Outbound alert evaluator (shadow mode first — log what would have sent, don't send) | Yes (for ramp) |
| 7 | Marketing page + onboarding step (after Stripe Checkout) | No |
| 8 | Group chat extraction (gated to trio via feature flag) | Yes |

Commits 1, 6's structure, 7, and the admin extraction-review skeleton can
start without Twilio credentials. The rest wait on Sitting 1.

## Technical specs locked

- **Webhook signature verification:** `X-Twilio-Signature` header validated
  via Twilio's HMAC-SHA1 helper. Fail-closed if `TWILIO_AUTH_TOKEN` env var
  is unset.
- **Group detection:** if inbound `From` ≠ a verified user phone in
  `sms_numbers`, treat as group chat. If from a known user, treat as 1:1.
- **Idempotency:** Twilio message SID stored as unique key on `sms_messages`.
  Replays from Twilio's retry are no-ops.
- **Rate limit:** per-user inbound cap (e.g., 50/day) to catch runaway groups.
- **Whisper model:** `whisper-1` with `prompt` parameter set to the per-user
  vocab string.
- **Vision model:** Claude `claude-sonnet-4-6` (cheaper than Opus, accurate
  enough for flyer/screenshot text).
- **Extraction model:** Claude `claude-sonnet-4-6` reusing the
  `claude_parser.py` event/action prompt structure where possible.

## What's NOT decided (open questions)

- **Group chat ramp criteria** — how do we measure accuracy on the trio test
  before opening to others? Need a labeled gold set or manual review pass.
- **Outbound alert rules** — what counts as "urgent enough to text"? Locked
  in shadow mode for commit 6 so we can see what the system would have sent
  before any real outbound goes live.
- **Pricing impact** — does SMS capture stay free with the subscription, or
  become a tier? Default assumption is free for now; revisit at Phase 2.
- **MMS file retention** — Twilio holds media for ~7 days. Do we download +
  store our own copy on the Render disk, or re-fetch from Twilio on demand?
  Default to download + store in `/var/data/sms_media/` keyed by message SID.

## Where this picks back up

When Alix has Twilio Account SID:
1. Set Render env vars (web service): `TWILIO_ACCOUNT_SID`,
   `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `OPENAI_API_KEY`.
2. Start with commit 1 (SQL migration) on `feature/sms-capture`.
3. Walk commits 2 → 8 with per-commit approval (per the standing rule).
4. Phase 1 ramp: alixgrosbard, beckykatzdavis, jpkafenbaum only. Group chat
   path gated to alixgrosbard for the trio test.
5. Phase 2 ramp: everyone. Send announcement email #2.

## Related files in repo

- `CLAUDE.md` — project orientation (read first, always)
- `LUP.md` — Learned User Patterns; same pattern of gated rollout we'll mirror
- `CHIEF_OF_STAFF.md` — admin briefing system; SMS metrics will plug in here
- `claude_parser.py` — extraction prompt to reuse for SMS text/voice paths
- `smart_scanner.py` — per-user context loading pattern to reuse for Whisper
  vocab prompts
- `email_service.py` — Resend wrapper; the two announcement emails will use
  `_build_rescue_v2_html` shell
