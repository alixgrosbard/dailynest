# DailyNest SMS PRD - "The Right-Moment Text"

Status: approved by Alix 2026-07-09 (phased pilot). This doc is the build spec
for the coding session. Read CLAUDE.md and docs/handoffs/SMS_SESSION_BRIEF.md
first for infrastructure state. House rules apply: default-OFF flags read at
call time, fail-open sends, tests for everything, dry-run before real, no
em-dashes in customer copy, founder-only during pilot, Notion Production Log
after every main push.

Design inputs: a three-agent product team review (veteran PM, design
specialist, red-team) ran 2026-07-09. Their conclusions are folded in here;
where they disagreed, the resolution is recorded inline.

---

## 1. What this is

SMS is the "do it tonight" nudge, and the "hold this thought" capture.

Two halves of one loop, writing to the same surface (the digest):

- OUTBOUND: when tomorrow has something that only works if the parent acts
  tonight (theme-day gear, permission slip due at drop-off, early pickup),
  DailyNest sends ONE text around 20:00 local. On nights with nothing to
  prep, it sends nothing. Silence is the feature.
- INBOUND: the parent texts a thought ("tomorrow remind me to bring Jack's
  library books") and it appears in the next digest as a normal reminder.

What it must never become: a daily heartbeat, a second digest, a marketing
surface, a chat bot, or a re-engagement channel. If a message does not map to
"act now or it's too late" (outbound) or "she asked us to hold it" (inbound),
it does not get sent.

## 2. Rollout phases (founder decision, 2026-07-09)

- PHASE 1 (1 week, founder only): outbound right-moment text. Runs against
  Alix's real inbox. Exit gate: one week with ZERO wrong-kid / wrong-day /
  wrong-time texts, verified daily against the digest.
- PHASE 2 (founder only): inbound capture. Ships only after Phase 1 exit
  gate passes. Same founder-only allowlist.
- PHASE 3 (opt-in rollout): existing users via the settings card, new users
  via onboarding. Requires: Phase 2 clean for at least a week, settings card
  copy updated to promise both directions, and Alix's explicit go.

Pilot gating for BOTH phases (all four required):
`sms_service.sms_enabled()` (env `SMS_ENABLED`, default OFF) AND
membership in `SMS_PILOT_ALLOWLIST` (frozenset, `alixgrosbard@gmail.com`
only) AND `users.phone` set AND `users.sms_opted_in_at` set. The allowlist
constant follows the documented dead-but-parked pattern when it eventually
ramps: gate function keeps its signature, constant kept for one-flip rollback.

## 3. Phase 1 spec - outbound right-moment text

### 3.1 Trigger rule

Send at most ONE text per user per local calendar day, in the 20:00-20:29
user-local window (texts land 8:00-8:15 in practice; moved from 19:30
per the 2026-07-14 persona panel + founder call), if and only if
tomorrow (user-local) has at least one qualifying prep-style item.

A qualifying item must pass ALL of:

1. Dated tomorrow in the user's timezone (pending_events.start_time date, or
   action_items.deadline date).
2. Prep-style: matches one of three shapes:
   a. GEAR/THEME event: title matches conservative patterns (spirit/theme/
      dress/wear/bring/pack/jersey/costume/pajama/crazy hair/water day/
      swimsuit). High precision beats recall; when unsure, do not text.
   b. FORM DUE: action item with deadline tomorrow (any item_type in
      action/permission_slip/rsvp/payment).
   c. SCHEDULE SHIFT: early pickup / early dismissal / half day / late start
      patterns in an event title.
3. Already surfaced: the item was included in a digest that has already been
   sent (red-team requirement: the text may only echo something the parent
   has already seen; never a fresh extraction claim). Implementation: item
   created_at earlier than the most recent digest_history.sent_at for that
   user. If the user has no sent digest containing it yet, skip.
4. Not dismissed, not hidden (hidden_at IS NULL), not done.

If multiple items qualify: ONE text, two lines maximum, most urgent first
(form due > gear > schedule shift). Never two texts in one day. If more than
two qualify, name two and point at the digest for the rest ("plus one more
in tonight's DailyNest").

### 3.2 Message copy (locked by design review)

Anatomy: `DailyNest: <imperative action + kid's name> tonight. <why /
tomorrow's event>.` Under 140 chars target (one segment). No links, ever.
No emoji. Periods, not dashes. Kid's name in the first clause so it survives
lock-screen truncation. No STOP footer on routine sends (consent was
collected on the web form; STOP is handled inbound; the first-ever text to a
user includes it once).

REWORDED 2026-07-28 (founder): brand moves from PREFIX to SIGNATURE and
the news leads. A lock screen truncates around 100 chars, so "DailyNest:"
was spending the preview on our own name; the signature still identifies
the sender for the majority who never save the contact (and keeps
toll-free traffic identifiable). Current shapes:

- Theme day: `Water Day tomorrow! Pack swimsuits and towels for Jack and
  Lucie tonight. - DailyNest`
- Form due: `Due tomorrow: Sign Jack's aquarium permission slip. Worth
  doing tonight. - DailyNest`
- Early pickup: `Early pickup at noon tomorrow for Mia. - DailyNest`
- Multi-item: the tail already names DailyNest, so the signature is
  dropped to avoid saying it twice.

Superseded examples (kept for provenance):

- Theme day: `DailyNest: Lay out Lucie's team jersey tonight. Favorite Team
  Day at camp tomorrow.`
- Form due: `DailyNest: Sign Jack's aquarium permission slip tonight. It's
  due at drop-off tomorrow.`
- Early pickup: `DailyNest: Heads up, camp lets Mia out at noon tomorrow.
  Plan for early pickup.`
- Two kids, one night: `DailyNest: Two for tomorrow. Lucie's team jersey for
  Team Day, and Jack's aquarium slip is due at drop-off.`
- Long event name (drop the name, keep the prep): `DailyNest: Pack Sam's
  swimsuit and towel tonight. It's water day at camp tomorrow.`

First-ever text to a user appends: ` Reply STOP to opt out.`

If no kid resolves for an item, name the task without a kid, never guess a
kid (matches the digest's blank-not-Family rule).

### 3.3 Engineering requirements (red-team, all blocking)

- TIMEZONE: the send decision runs in `users.timezone`, threaded explicitly
  into every `send_sms` call (`user_tz=` param). Never rely on the
  America/New_York default arg. Assert timezone is non-null for pilot users;
  skip with a logged reason if missing. Note `_in_quiet_hours` fails open
  toward "awake" on a bad tz string; the 20:00-20:29 window check must
  therefore ALSO be computed from a validated tz, not fall through.
- IDEMPOTENCY: new table `sms_moments` (id, user_id, local_date TEXT
  YYYY-MM-DD in user tz, purpose TEXT e.g. 'right_moment', item_keys TEXT,
  sent_at TIMESTAMP, UNIQUE(user_id, local_date, purpose)). INSERT before
  send (claim), send, then stamp status. A second tick the same evening
  finds the row and no-ops. sms_log stays privacy-scoped (last-4 + preview)
  and is NOT the idempotency mechanism.
- SCHEDULING: a 15-minute APScheduler interval job in web_server
  `_start_scheduler`, wrapped in `_threaded` like every other interval job.
  Each tick: for each pilot-gated user, compute user-local time; if in
  20:00-20:29 window and no sms_moments claim for today, evaluate + send.
  The digest catch-up path and rescue paths MUST NOT touch SMS. No SMS from
  any code path other than this tick and the admin test/dry-run endpoints.
- CAPS: hard cap one outbound moment text per user per local day (the
  idempotency row IS the cap). Global safety: if a single tick would send to
  more than 5 users, abort the tick and log loudly (pilot is 1 user; 5+
  means a gate broke).
- QUIET HOURS: unchanged, 21:00-07:59 user-local, force=True remains
  admin-test-only. The 20:00-20:29 window sits safely inside allowed hours.
- ADMIN DRY-RUN (build first, before the scheduler job): GET
  `/admin/sms/moment-preview?key=...&user=<email>` returns: tomorrow's
  qualifying items with the qualification reason for each, the exact text
  that would send, the window/idempotency/gate states, and why it would or
  would not send right now. This endpoint is how Phase 1 is verified daily
  during the pilot week without waiting for 20:00.
- OBSERVABILITY: every send also writes sms_log (existing). Add a
  Recurrence-check-able failure signal: a `sms_moments` row claimed but not
  stamped sent within 10 minutes indicates a crashed send.

### 3.4 Phase 1 verification protocol (the pilot week)

Daily during the week: Alix (or the session) hits moment-preview in the
morning, compares against her real digest, and confirms the evening text (or
correct silence). Log every day's result in the session notes. Any wrong
text = stop, diagnose, restart the week. The exit gate is seven consecutive
correct days (texts and silences both count as days).

## 4. Phase 2 spec - inbound capture (build only after Phase 1 exits)

### 4.1 Behavior

Parent texts a freeform reminder to the toll-free number. Pipeline:

1. Twilio webhook (existing, signature-validated) receives it. STOP/START/
   HELP handling stays exactly as built and takes precedence.
2. Sender phone must match a pilot-gated user's `users.phone` (E.164
   normalize both sides). Unknown numbers: log, no reply, no storage of
   body beyond the existing 40-char preview. (Fleet-phase: co-parent
   numbers resolve via household membership; NOT in pilot.)
3. Parse with Claude (claude_parser-style single call, strict JSON):
   extract task text, target date (default TOMORROW in user tz when
   absent; accept "today", "tomorrow", weekday names within 6 days,
   explicit dates), kid name matched ONLY against the user's registered
   kids (fuzzy first-name match; no match = no kid, never guess).
4. Store as an action_item (item_type 'sms_reminder', source_subject
   'Text from you', deadline = target date, child_name = matched kid or
   NULL). Normal dedup rules apply.
5. Digest render: normal action-item row in its date's digest, kid pill if
   resolved, PLUS a muted 13px caption `You added this by text`. No new
   category pill, no source-email affordance (there is no email). Dismiss
   works like any row.
6. Always confirm by SMS, echoing the parse so a misread is visible
   (design decision; resolves the PM-vs-design conflict: we echo, and we
   ask NOTHING blocking; the one exception below).

### 4.2 Confirmation copy (locked)

- Clean parse: `Got it. I'll add "bring Jack's library books" to tomorrow's
  digest.`
- No date given: `Added to your next digest: "bring library books." Want it
  on a certain day? Reply with a date.` (Saved immediately; the question is
  optional, not blocking.)
- No kid matched: save without a kid pill, confirm the task text, do not
  ask which kid. `Got it. I'll add "bring library books" to tomorrow's
  digest.`
- Unparseable / not a reminder: `Sorry, I didn't catch that. Try: tomorrow
  remind me to send in Jack's library books.`

Replies are one segment, no links, no emoji.

Ship WITH Phase 2 (same deploy): swap the opt-in confirmation text from
the outbound-only Phase 1 copy to the two-way version, so the welcome
message teaches both directions the day inbound exists (Alix, 2026-07-13;
never invite texting-in before the parser is live). Copy revised
2026-07-14 (Alix: "text us a reminder anytime" doesn't explain the use
case) — teach BOTH halves by concrete example. Two segments is fine for
a one-time welcome; the one-segment discipline is for nightly texts:

SHIPPED 2026-07-28: the live welcome text had drifted from both staged
variants — it still promised "Most nights, nothing" (killed 2026-07-14)
and taught only the outbound half although texting reminders in had been
live for weeks. Now aligned with the onboarding copy, splitting the two
inbound behaviors by confidence (typed reminders live, photos named as
beta so a miss reads as expected):

`DailyNest: You're in. We'll text you the night before your kid needs
something. You can text us back too: try "return library books Friday"
and it lands in your digest. Photos of flyers are in beta. Msg & data
rates may apply. Reply STOP to opt out.`
(249 chars = 2 segments; acceptable for a one-time welcome.)

Matching onboarding block copy (docs, section 6.3):
`We'll text you the night before your kid needs something, like a jersey
for theme day or a form due at drop-off. You can text us back too: type
"return library books Friday" and it lands in your digest. Sending
photos of flyers is in beta, so it's still learning.`

Locked 2026-07-14 (Alix). "Most nights, nothing" is OUT permanently —
her call: once school starts there will be more nights with texts, so
don't promise scarcity. Two staged variants; each ships with its phase
(never invite an inbound behavior before its parser is live):

Phase 2 welcome (reminders live, questions not yet):
`DailyNest: You're in. We'll text you the night before your kid needs
something. You can also text us reminders: try "return library books
Friday" and it'll be in Friday's digest. Msg & data rates may apply.
Reply STOP to opt out.`
(229 chars = 2 segments.)

Phase 2b welcome (questions live too — swap in the same deploy as 2b):
`DailyNest: You're in. We'll text you the night before your kid needs
something. You can also text us reminders ("return library books
Friday") or questions ("what time is soccer practice?"). Msg & data
rates may apply. Reply STOP to opt out.`
(241 chars = 2 segments.)

Also in that deploy: flip the settings-card visibility gate
(web_server.settings, user_in_pilot check) per its inline comment, and
update the card copy per section 6.2.

### 4.3 The midnight/timing rules

- "Tomorrow" is computed in the user's timezone at receipt time. A text at
  11:58pm means the calendar day after that moment; document this and do
  not out-think it.
- Timing race: if the target date's digest was already sent when the text
  arrives (e.g. reminder for today, digest went out at 7am), the item still
  saves; the confirmation says `Added for today. Your digest already went
  out this morning, so this one's just saved here.` It then appears in the
  next digest if still undone (existing carry-forward semantics).

### 4.4 Guards

- Rate cap: max 20 inbound captures per user per day; beyond that, store
  nothing and reply once: `That's a lot for one day. I saved the first 20;
  the rest didn't stick.`
- Loop safety: never reply to a reply-to-our-confirmation that parses as
  thanks/ok/emoji-only; log and stay silent. Never reply twice in a row to
  unparseable input from the same number within 10 minutes.
- Twilio Advanced Opt-Out owns literal STOP words; our handler must not
  treat "stop reminding me about soccer" as a capture (Twilio will have
  already eaten exact-match STOP; anything containing "stop" that reaches
  us gets the unparseable reply, not a capture).
- MMS/images: politely decline in the pilot: `I can only read plain texts
  for now.` But NOTE: photo capture is a flagged FUTURE capability, not a
  never (Alix, 2026-07-12, citing an Ollie screenshot: parent texts a
  photo of the camp Spirit Week flyer -> each theme day lands on the
  calendar + a night-before text for each). It composes naturally with
  this product: the flyer photo becomes pending_events via the existing
  parser, and the right-moment text (Phase 1) already handles the
  night-before nudges. Spec it as its own phase after inbound text
  capture is stable.

### 4.5 Phase 2b — questions by text (Alix, 2026-07-14)

"Where is Jack's soccer practice this weekend?" The inbound parser's
first job becomes intent: REMINDER (save it) vs QUESTION (answer it) vs
noise. Q&A pipeline, reusing Phase 2 plumbing end to end:

1. Match the question to the user's stored items (kid name + activity
   words + date window over pending_events/action_items).
2. If the item's stored fields answer it (date/time questions), answer
   directly.
3. Otherwise fetch the SOURCE EMAIL (source_email_id via the user's
   Gmail token — the data is already ours to read) and let Claude answer
   the question FROM THAT EMAIL ONLY.
4. One-segment reply citing the source: `Field 4 at Riverside Park, per
   Saturday's coach email.`
5. NEVER GUESS (the wrong-field-with-a-7-year-old rule): no matching
   item or no answer in the email -> honest miss: `I don't see that in
   your school email. It may be in today's DailyNest, or worth asking
   the coach.` An honest miss costs nothing; a confident wrong answer
   costs the channel.

Guards: questions about the user's own household data only; one Claude
call per question (fine at pilot scale, revisit before fleet); same
rate cap pool as captures; unanswerable-twice-in-a-row gets the HELP
hint, not a third attempt.

### 4.6 Compliance note (red-team flag, founder-accepted for pilot)

The toll-free verification is for transactional account notifications
(ACCOUNT_NOTIFICATIONS, MessageVolume 10). Two-way capture at founder-only
scale is within reasonable use of a verified transactional number (customer-
initiated messages to the business are not subject to the same category
constraints; our replies are direct responses). Before PHASE 3 (fleet),
re-review: likely update the verification's use-case summary and volume,
and consider whether conversational volume needs its own verification. Do
not silently scale past the pilot.

## 4.9 Phase 3 timing model for evening-digest users (debate ruling, 2026-07-14)

Two-advocate debate (same-8pm vs 7am-morning-of) resolved on the shared
crux: whether the user opens her evening digest before 20:00. Ruling:

- Evening-digest users get the SAME 20:00-20:29 text as everyone else
  (asymmetry: a redundant ping is a mild tax; a 7am-only text on a
  wash-it/buy-it/sign-it night can only announce the failure).
- Refinement at fleet rollout: SUPPRESS the night's text when that
  user's digest was already opened before the send window
  (digest_history.opened_at) — no double-ping for readers, backstop
  preserved for unread nights.
- PRECONDITION: validate open-signal fidelity first (Apple MPP prefetch
  inflates opens). If opens are unreliable, ship same-8pm-for-all and
  accept the double-touch.
- Separately recorded future candidate (not a loser of the debate): a
  7am "is it by the door?" VERIFICATION text — different job (catches
  overnight forgetting), possibly for all users, out of scope until
  after Phase 3.

## 5. Save-the-contact requirement (Alix, 2026-07-09)

Goal: when someone opts in, it must be trivially easy to store the number
in their phone as "DailyNest" so texts arrive named, not as a bare
toll-free number.

Mechanism: a vCard.

- New route `GET /dailynest.vcf` serving a static vCard, Content-Type
  `text/vcard`, Content-Disposition attachment. Fields: FN `DailyNest`,
  ORG `DailyNest`, TEL;TYPE=CELL the toll-free number, URL
  `https://dailynest.io`, PHOTO embedded base64 of the coral nest mark
  (small PNG; keep the .vcf under ~50KB). iOS and Android both open .vcf
  links straight into add-contact.
- Surface 1 (settings card, immediately after successful opt-in save): a
  confirmation state on the card with a blue pill button `Save DailyNest to
  your contacts` linking to /dailynest.vcf, plus microcopy: `So our texts
  show up as DailyNest, not a mystery number.`
- Surface 2 (onboarding, Phase 3): same button in the post-opt-in state of
  the onboarding SMS block (section 6.3).
- Surface 3 (first-ever outbound text): the no-links rule stands; do NOT
  put the vcf link in the SMS. The contact save happens on the web
  surfaces only.
- Do not attempt MMS contact-card push or RCS branding in any phase.

## 6. Surfaces and copy

All customer copy: calm capable friend, contractions, no exclamation
stacks, no emoji in body copy, no em-dashes. Headlines follow the brand
pattern: Fraunces, coral upright + blue italic em.

### 6.1 Landing page section (dailynest.io, ships with Phase 3, draft now)

Placement: after the "how it works" block, before pricing, standard 720px
column. Eyebrow + headline + two short paragraphs + the digest-example
visual pattern already used on the page.

- Eyebrow: `TEXT REMINDERS`
- Headline: `The night-before text. <em>Only when it matters.</em>`
  (coral upright, "Only when it matters." in blue italic)
- Body paragraph 1: `Some things can't wait for the morning email. A jersey
  for theme day. A permission slip due at drop-off. DailyNest texts you the
  night before, around 7:30, so it's handled before bedtime. Most nights we
  send nothing. That's the point. When DailyNest texts, it matters.`
- Body paragraph 2 (Phase 3 includes inbound): `It works the other way,
  too. Text us "tomorrow remind me to bring Jack's library books" and it's
  in tomorrow's digest. No app to open, no list to find. Just text it and
  let it go.`
- Small print under the block: `Included with every plan. US numbers only.
  Msg & data rates may apply.`

### 6.2 Settings card (exists at templates/settings.html ~line 200)

Current copy promises outbound only, which is correct for Phases 1-2. When
Phase 3 ships WITH inbound, replace the body with:

`Add your mobile number and we'll text you the things that can't wait until
morning, like tomorrow's theme day or a permission slip due at drop-off.
You can text us back a reminder anytime and we'll slot it into your next
digest. Your daily email doesn't change.`

(If Phase 3 somehow ships outbound-only, keep today's copy but fix "the
ones that can't wait" to "the things that can't wait until morning".)

Consent checkbox copy is carrier-locked, do not change: `Text me
time-sensitive reminders (like tomorrow's theme day). Msg & data rates may
apply. Msg frequency varies. Reply STOP to unsubscribe, HELP for help.`

Post-save state adds the vCard button (section 5).

### 6.3 Onboarding (Phase 3)

Add an optional block to `templates/onboard/schedule.html` (the step that
already collects timezone, so phone lands next to it naturally), after the
digest-time picker:

- Block label: `Text reminders (optional)`
- Body: `We'll only text when there's something to do the night before.
  Most nights, nothing.`
- Phone field (same tel input pattern as settings) + the exact consent
  checkbox from 6.2.
- Skippable with zero friction; no nagging later beyond the existing
  settings card and one drip mention (below).
- On the post-onboarding confirmation/dashboard first-run: if they opted
  in, show the `Save DailyNest to your contacts` button once.

### 6.4 Drip mention (Phase 3, one only)

One bullet added to an EXISTING drip (drip 8's state-aware bullets), only
for users without sms_opted_in_at: `Want the night-before stuff by text?
Add your number in Settings and we'll only text when tomorrow needs
something.` No new drip email. Mirror to the Email drips Notion DB per the
sync protocol.

### 6.5 First outbound text (once per user, ever)

Prepend nothing, append ` Reply STOP to opt out.` to whatever the first
right-moment text is. If a user's very first eligible night is a two-item
night, still one text.

## 7. Data model changes

- `sms_moments` table (section 3.3). Migration inline in `_init_db()` per
  house convention.
- `action_items.item_type` gains value 'sms_reminder' (no schema change,
  it's TEXT).
- No changes to sms_log, sms_optouts, users.

## 8. Env and config

- `SMS_ENABLED` (exists): master send flag, stays the single kill switch
  for ALL outbound including confirmations.
- `SMS_MOMENTS_ENABLED` (new, default OFF): Phase 1 feature flag, read at
  call time, so the moment tick can be dark while SMS_ENABLED is on for
  test sends. Both must be on for the tick to send.
- `SMS_INBOUND_CAPTURE_ENABLED` (new, default OFF): Phase 2 flag, same
  idiom. STOP/START/HELP work regardless of this flag.
- `SMS_PILOT_ALLOWLIST` frozenset in code (not env): founder only.

Rollback story: any single flag flip fully disables its phase with no
redeploy. Flag values are read at call time (house idiom).

## 9. Metrics and success

Measure (queryable, no new infra beyond sms_moments + sms_log):

- Moment texts sent vs. silent nights (expect mostly silent).
- Wrong texts observed in pilot (target: zero; any occurrence resets the
  week).
- Phase 2: captures attempted / parsed clean / surfaced in a digest /
  dismissed later (a high dismiss rate on sms_reminders means we're
  mis-parsing).
- Phase 3 later: opt-in rate at onboarding vs settings; retention of
  opted-in vs not (directional only at this scale).

Explicit non-metrics: open rate, volume, engagement. More texts is not
better; this channel's health metric is trust, proxied by zero wrong texts
and zero STOPs from pilot/fleet users.

## 10. What we are explicitly NOT building (any phase)

Multi-turn conversation. Editing or cancelling reminders by text. Snooze.
Natural-language recurring reminders ("every Friday"). Date ranges. MMS/
image parsing (in pilot phases only — flyer-photo capture is a flagged
future phase, see 4.4). Replying to an outbound text to modify the
underlying item.
A second daily text of any kind. Links in texts. Emoji. Marketing or
re-engagement texts. RCS. Short codes. International numbers.

## 11. Build order for the coding session

1. `sms_moments` table + migration + CRUD (claim/stamp/check) + tests.
2. Prep-style qualifier module (pure functions over items; heavy tests,
   including the negative cases: birthday party invites, generic "camp
   tomorrow" without prep, items not yet in a sent digest).
3. Copy builder (items -> message text; tests lock the 5 shapes + first-
   text STOP suffix + two-item composition + 140-char handling).
4. `/admin/sms/moment-preview` endpoint (dry-run first, per house rules).
5. Scheduler tick (threaded interval job, window check in user tz,
   idempotency claim, caps, catch-up exclusion) + tests.
6. Verify end-to-end with SMS_MOMENTS_ENABLED off (preview only), then
   Alix flips flags when Twilio verification approves.
7. Phase 2 pieces only after the pilot week exits: parser prompt + inbound
   branch in /sms/inbound + confirmation copy + digest caption + rate/loop
   guards + tests.
8. vCard route + settings-card post-save state (can ship any time; it's
   dark until people opt in).

## 12. Open questions for Alix (none block Phase 1)

1. vCard photo: coral nest mark on cream, or the full two-tone wordmark?
   (Contact photos crop to a circle; the mark survives better.)
2. Phase 3 pricing framing: "included with every plan" (recommended, it's
   a retention feature, not an upsell) or household-tier-only?
3. When inbound ships to the fleet, do co-parents (household partners with
   their own accounts) text the same number and get resolved by their own
   users.phone? (Recommended yes; unregistered numbers still get nothing.)
4. Digest subject line: should a night with a moment text change the next
   morning's subject ("You're already set for Team Day")? Deferred, not
   spec'd.
