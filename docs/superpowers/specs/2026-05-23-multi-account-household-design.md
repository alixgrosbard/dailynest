# Multi-Account Household Design

**Date:** 2026-05-23
**Status:** Spec — awaiting Alix's review
**Author:** Claude (with Alix as PM)
**Estimated effort:** ~2 weeks of focused engineering

## The problem

DailyNest today scans one Gmail per customer. Many households have two parents where kid-related email (school, activities, appointments) is split unevenly across both inboxes — one parent gets the PTA list, the other gets the soccer coach, neither has the full picture. The existing `digest_recipients` feature lets a customer share their digest with a partner, but the partner can't *contribute* their inbox back. So today, the cleanest two-parent setup requires both to sign up separately and forward to each other, which nobody does.

This spec describes a "household" model where one DailyNest subscription can pair two real user accounts. Each parent contributes their Gmail. Events, action items, dismissals, kids, calendar adds — all of it — are shared at the household level.

## Plain-English summary

- Existing customer (Alix) clicks **"Add another inbox"** on her dashboard.
- She enters her partner's name + email. DailyNest sends them an invite email.
- Partner clicks → trust page → Google OAuth → they're in. They now have their own DailyNest dashboard, but it shows the *same* events and action items as Alix's because they share a household.
- Both inboxes get scanned every day. Both parents (and any existing co-parent recipients) get the same digest at the same household time.
- Pricing: paired non-grandfathered households are $25/month (billed annually) or $28/month. Existing grandfathered customers pair at no upcharge.
- Existing single users are unaffected. On the migration that ships this, everyone becomes a "1-person household" silently; the dashboard and digest look identical until/unless they pair.

## What we explicitly do NOT build in v1

The following are real product needs but are deferred. v1 ships the foundation; these become Phase 2.

- **Per-item attribution pills** ("from Mom's inbox" / "from Dad's inbox") on digest items. The source data will be in the database but not shown in the UI.
- **Self-serve unpair.** If a household wants to break up, they email support@dailynest.io and an admin endpoint handles it.
- **Graceful partner OAuth-revoke handling.** If the partner's token fails, the digest sends from only the working inbox + an admin alert fires. No user-facing banner in v1.
- **Per-parent digest delivery time.** Households share one delivery time.
- **Same-email-as-existing-customer pairing.** If Alix tries to invite an email that already has its own DailyNest account, the invite is blocked with a "email support@" message; admin handles the merge.
- **LUP cross-pairing.** Learned User Patterns stays per-user in v1. Both users contribute their own dismiss patterns. Revisit after paired households exist in production.

## Architecture overview

A new entity called a **Household** sits between users and their data. A household has 1 or 2 paired users; each user contributes one Gmail inbox via their own OAuth tokens. All "what's happening with the kids" state — events, action items, kids, categories, watched senders — is owned by the household, not by individual users.

```
Household {Alix, Jeff}
   ├─ Alix's Gmail → smart_scanner → claude_parser ──┐
   │                                                  ├─→ shared events + actions
   └─ Jeff's Gmail → smart_scanner → claude_parser ──┘    (deduped, household-scoped)
                                                                │
                                                                ▼
                                              digest_sender (one digest)
                                                                │
                            ┌───────────────────┬───────────────┼────────────────────┐
                            ▼                   ▼               ▼                    ▼
                          Alix                Jeff      caretaker@... (existing   grandma@... (existing
                                                       digest_recipients)         digest_recipients)
```

Key properties:

- **One scheduled APScheduler job per household**, not per user. The job loops over both users' tokens, scans both inboxes, then runs the rest of the pipeline on the merged corpus.
- **Both users have a real dashboard** but they're looking at the same underlying state.
- **`user_tokens` stays per-user** (each user owns their own Gmail OAuth). No change to that table.
- **`digest_recipients` keeps its current semantic** — it's for anyone you want to receive the digest by email (partner, caretaker, grandparent). The paired partner does NOT need a `digest_recipients` row; they receive the digest because they're a household member. Existing recipients keep flowing.
- **Existing single users get auto-migrated** to a 1-person household on the deploy that ships this. No user-facing impact for unpaired users.

## Data model

### New table: `households`

```sql
CREATE TABLE IF NOT EXISTS households (
    id TEXT PRIMARY KEY,                       -- UUID hex
    created_at TIMESTAMP NOT NULL,
    primary_user_id TEXT NOT NULL,             -- the user who owns billing (the inviter)
    billing_tier TEXT NOT NULL DEFAULT 'individual',  -- 'individual' | 'household' | 'grandfathered'
    stripe_subscription_id TEXT,               -- moves here from users on pairing
    timezone TEXT NOT NULL DEFAULT 'America/New_York',
    digest_time TEXT NOT NULL DEFAULT '07:00',
    digest_frequency TEXT NOT NULL DEFAULT 'daily',
    digest_days TEXT NOT NULL DEFAULT 'everyday',
    is_active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (primary_user_id) REFERENCES users(id)
);
```

Note: `digest_time`, `timezone`, `digest_frequency`, `digest_days` move from a per-user concept to a per-household concept. The first deploy backfills these from each user's current settings. The corresponding columns on `users` stay in place (we don't drop columns — that's the codebase pattern) but become unused going forward. Future code reads these settings from `households`.

### New table: `household_invites`

```sql
CREATE TABLE IF NOT EXISTS household_invites (
    id TEXT PRIMARY KEY,                       -- UUID hex
    household_id TEXT NOT NULL,
    inviter_user_id TEXT NOT NULL,
    partner_email TEXT NOT NULL,
    partner_first_name TEXT,
    token TEXT NOT NULL UNIQUE,                -- random URL-safe token, 32 chars
    created_at TIMESTAMP NOT NULL,
    expires_at TIMESTAMP NOT NULL,             -- created_at + 7 days
    accepted_at TIMESTAMP,
    accepted_user_id TEXT,                     -- which user row got created on accept
    cancelled_at TIMESTAMP,                    -- set if a newer invite replaces this one
    FOREIGN KEY (household_id) REFERENCES households(id),
    FOREIGN KEY (inviter_user_id) REFERENCES users(id)
);
```

### Changes to `users`

```sql
ALTER TABLE users ADD COLUMN household_id TEXT;       -- FK to households.id
ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'primary';  -- 'primary' | 'partner'
ALTER TABLE users ADD COLUMN invited_by_user_id TEXT;
ALTER TABLE users ADD COLUMN invite_accepted_at TIMESTAMP;
```

### State tables: add `household_id` column

These tables today key state by `user_id`. The migration adds a `household_id` column and backfills it from each user's household. The `user_id` column **stays** (you still want to know "which human added this kid" or "who dismissed this") but read queries shift to `WHERE household_id = ?`.

Tables that get the new column:

- `children`
- `pending_events`
- `action_items`
- `digest_history`
- `digest_jobs`
- `content_categories`
- `watched_senders`
- `child_history`
- `digest_recipients`
- `digest_parents`
- `item_assignments`
- `kid_profiles`
- `extracted_entities`
- `learned_senders` (LUP — stays per-user functionally in v1 but household_id is set so a future Phase 2 can adopt it)

### Stays user-keyed (unchanged)

- `user_tokens` — each user owns their own Gmail OAuth.
- `processed_emails` — Gmail message IDs are inbox-scoped; deduping the *same* message is per-user. The dedup at the *event* level (collapsing "Mom's copy" and "Dad's copy" of the same kid-related email) happens later in the pipeline.
- `user_drips` — drip nurture is per-user.
- `referrals` — per-user.
- `discovered_kids`, `discovery_telemetry` — onboarding-time artifacts, per-user.
- `dismiss_signals` — per-user (LUP).
- `claude_calls`, `email_events`, `affordance_clicks` — telemetry; can stay user-keyed.
- `briefing_snapshots`, `draft_events`, `social_posts` — admin tables, not customer state.
- `waitlist`, `demo_funnel_leads` — pre-account.

## Pairing flow

### UX

1. On the dashboard (v3, the only one rendered now), in the action pills row, add a pill: **"Add another inbox"**, placed AFTER "Send a test digest" — deliberately separated from "Add a recipient" by at least one pill, so the two don't visually blur together. The pill is only rendered when `household.member_count == 1`. Once paired (count == 2), it's hidden and replaced with a small inline status block on the Settings page.

   **Disambiguation from "Add a recipient" (critical):** The two features are conceptually different and the dashboard must make that obvious so users don't pick the wrong one.

   | | Add a recipient (existing) | Add another inbox (new) |
   |---|---|---|
   | **What they do** | Receive your digest by email | Contribute their inbox AND receive the digest |
   | **Who it's usually for** | Caretaker, grandparent, partner (if they just want to receive the digest) | Your partner (when you want to share an account and merge inboxes) |
   | **Do they have an account?** | No | Yes — they get their own dashboard |
   | **Does it change your bill?** | No | Yes (unless grandfathered) — see Existing customer upgrade flow below |

   To reinforce this on the dashboard: add a small "?" tooltip next to "Add a recipient" with copy: "Want your partner's inbox to feed the digest too, and share an account? Use Add another inbox instead." Add the mirror tooltip on "Add another inbox": "Just want someone to receive your daily digest by email? Use Add a recipient instead — works for a partner, caretaker, or grandparent."

2. Clicking "Add another inbox" opens a modal:
   - Heading: "Add another inbox."
   - Body, line 1: "They'll connect their Gmail so DailyNest sees both inboxes. You'll share one daily digest with everything from both."
   - Body, line 2 (lighter weight, smaller): "This is different from adding a recipient. Partners share their inbox AND get their own DailyNest account. Recipients just receive your daily digest by email."
   - Inputs: Partner first name, Partner email.
   - Pricing line (see Existing customer upgrade flow below — varies by user type).
   - CTA: "Send invitation" (blue pill).

3. On submit:
   - `POST /household/invite` validates the email isn't already a DailyNest customer.
   - Cancels any prior pending invite for this household (`cancelled_at = now`).
   - Inserts a new `household_invites` row, generates a 32-char URL-safe token.
   - Sends a branded email via Resend using the existing v2 shell.

4. Partner gets the email:
   - Subject: "Alix added you to her DailyNest household."
   - Body (calm, short): "Alix uses DailyNest to keep on top of kid emails — school, activities, appointments. Pickup changes, picture days, permission slips, soccer schedules. She added you so DailyNest can include your inbox too. You'll both get one daily summary."
   - One blue pill CTA: "Connect my Gmail." → links to `https://dailynest.io/pair/<token>`.

5. Partner lands on `/pair/<token>`:
   - Server validates token: exists, not expired, not accepted, not cancelled. If invalid, show a friendly "this invite is no longer active" page.
   - Render trust page with this copy:
     - Heading: "Alix invited you to her DailyNest household."
     - Body: "DailyNest will scan your inbox for kid-related email — school, activities, appointments, picture days, permission slips. It only reads, never sends. You can revoke access anytime. You'll see the same daily digest Alix does."
     - One CTA: "Continue with Google." Token is stored in session.
   - Expired invite page: "This invite expired. Ask Alix to send you a new one."
   - Invalid or cancelled invite page: "This invite is no longer active."

6. Google OAuth runs the existing flow (`auth.py`). In `handle_oauth_callback`, we detect the pair token in session and route into a new branch:
   - Look up the invite row, verify still valid.
   - Check the OAuthed email is **not** already a DailyNest user (race condition guard).
   - Create a `users` row: `household_id = invite.household_id`, `role = 'partner'`, `invited_by_user_id = invite.inviter_user_id`, `invite_accepted_at = now`.
   - Store their Gmail credentials via `token_manager.store_tokens`.
   - Mark the invite `accepted_at`, `accepted_user_id`. (No `digest_recipients` row needed — they receive the digest because they're a household member.)
   - Trigger billing transition (see Billing section).
   - Redirect to a "You're in" landing → then to the partner's own `/dashboard`.

### Backend additions

**New routes** in `web_server.py`:

- `POST /household/invite` (auth required, current user must be `role='primary'` and household must have only 1 member). Sends the invite email.
- `GET /pair/<token>` (no auth). Renders the trust page or the "invite expired/invalid" page.
- `POST /pair/<token>/accept` (no auth). Stores token in session, redirects to `/auth/login` to start Google OAuth.
- `POST /admin/household/unpair?key=...&household_id=...` — admin-only. Removes the partner user, reverts billing to individual tier.

**New email template** in `email_service.py`:

- `send_household_invite(inviter_name, partner_first_name, partner_email, token)` — Resend send using the existing branded v2 HTML shell.

**`auth.py` changes:**

- `handle_oauth_callback` checks for `session.get('pair_token')`. If present, route to the partner-creation branch (see step 6 above). Otherwise, existing flow.

### Edge cases handled in v1

- Invite token expires after 7 days.
- Inviter sends a second invite while one is pending: the old one is cancelled (set `cancelled_at`), new one is sent.
- Partner email is already a DailyNest customer: block with friendly message ("This email already has a DailyNest account — email support@dailynest.io to merge"). v1 does the merge manually.
- Partner's Google OAuth fails or they decline: invite stays valid, they can retry.
- Both household members navigate to the same edit screen and save: last-write-wins (current behavior, no new locking).

## Digest pipeline changes

### Entry point

Rename `main.py:run_digest_for_user(user_id)` → `main.py:run_digest_for_household(household_id)`.

```python
def run_digest_for_household(household_id):
    users = db.fetch_active_users_for_household(household_id)
    raw_emails = []
    for user in users:
        creds = token_manager.get_credentials(user.id)
        if creds is None or not creds.valid_after_refresh():
            log_inbox_degraded(household_id, user.id, reason='token_invalid')
            continue
        raw_emails.extend(smart_scanner.scan_inbox(user, creds))

    # Raw-level dedup: collapse duplicates of the same kid-related email across inboxes
    raw_emails = dedup_raw_emails(raw_emails)  # by (normalized_subject, sender, sent_date)

    parsed = claude_parser.extract_events_actions(raw_emails, household_id)
    db.upsert_pending_events(household_id, parsed.events)
    db.upsert_action_items(household_id, parsed.actions)
    digest_sender.send_household_digest(household_id)
```

### Dedup

Two parents often receive the same kid-related email — cc'd, school-list, soccer-team-list, forwarded by a teacher. Two layers of dedup:

1. **Raw-email level (new):** Before sending to Claude, collapse duplicates by `(normalized_subject, sender, sent_date)`. This saves AI cost and prevents two action items from one underlying event. Each `processed_emails` row still tracks "did *this* user's inbox already see *this* message ID" — that doesn't change.
2. **Event level (existing):** `claude_parser.py` already dedupes events by title+date inside a single run. Continues to work.

### Scheduler

`scheduler.py` switches from per-user jobs to per-household jobs.

- Job ID format: `digest_household_<household_id>`.
- `_load_user_jobs()` → `_load_household_jobs()`. Reads from `households.digest_time` + `households.timezone`.
- On the deploy that ships this, all existing per-user jobs are cleared and recreated as per-household.
- `update_user_schedule(user_id)` becomes `update_household_schedule(household_id)`.

The threaded job-dispatch wrapper from launch night (`_threaded` in `web_server.py:_start_scheduler`) stays — same resilience pattern.

### Digest send

`digest_sender.py:send_household_digest(household_id)`:

1. Fetches household members (each user's account email is automatically a delivery target) + `digest_recipients` for the household (partner, caretaker, grandparent — whoever was added).
2. Builds the digest HTML once (state is shared so content is identical for everyone in the household).
3. Sends one Resend email per recipient (existing pattern).
4. Subject line logic continues to use the household's `digest_time` to compute morning/midday/evening framing.

## Existing customer upgrade flow

This is what happens for the ~30 existing customers (and any new customers between launch and pair-accept) when they want to add a partner. The migration itself is silent — no one sees anything change. Discovery, the upgrade prompt, and the billing transition all happen through the surfaces below.

### Discovery — three paths, all shipping together

1. **Dashboard pill (passive).** The "Add another inbox" pill appears on every 1-person household dashboard after the migration. No interruption — it sits in the action row for users who care to click.
2. **Announcement email (active).** One-time Resend send to all current `is_active = 1` customers using the branded v2 shell. Subject: "Now you can add another inbox." Body explains the feature, makes the distinction from "adding a recipient" clear, includes the relevant pricing for that user's tier. CTA: "Open my dashboard." Sent in a single batch after the deploy is verified.
3. **Dismissable in-dashboard banner (active).** One-time banner on the dashboard for users whose household has 1 member AND has never seen the announcement. Dismissable via `users.partner_announcement_dismissed_at` column. Same disambiguation copy as the modal.

The pill alone is too quiet for an existing customer base; the email alone gets buried; the banner alone is dismissable. Three channels = real reach without being pushy.

### The "Add another inbox" modal — pricing transparency upfront

The modal shows partner inputs PLUS a pricing line that explains what their bill will do, BEFORE they hit send. The pricing line varies by user state:

| User type | Pricing line shown in modal |
|---|---|
| **Grandfathered** (pre-2026-04-28) | "Included at no extra cost as a founding member." |
| **Trial user** | "No charge during your trial. After your trial ends, your plan will be $25/month (billed annually) instead of $20/month (billed annually)." |
| **Active annual** | "Your plan will move from $20/month (billed annually) to $25/month (billed annually). We'll charge the prorated difference (about $X — calculated from months remaining in your year) when your partner accepts the invite." |
| **Active monthly** | "Your plan will move from $24/month to $28/month starting your next billing cycle." |

The prorated amount for annual customers is computed server-side: `round($60 × months_remaining_in_cycle / 12, 2)` — the $60 figure is the annual delta between individual ($240) and household ($300). So a customer 9 months into their year would see ~$15. The actual Stripe charge uses `proration_behavior='create_prorations'` which produces an invoice item at modify-time. For monthly customers, no proration is applied — the new rate kicks in at the next billing cycle (Stripe `proration_behavior='none'` for that branch).

If a customer wants to switch cadences (annual ↔ monthly) at upgrade time, they do that via the Stripe customer portal after the upgrade lands. v1 doesn't offer a cadence switch inside the modal — that's deferred.

### When the actual charge happens

Pricing changes at **the moment of pair-accept**, not at invite send. If the partner ghosts the email, the inviter's plan stays at $20/month (billed annually). No surprise charges for an invite that didn't go anywhere. This is enforced by: invite-send writes a `household_invites` row but doesn't touch Stripe; the OAuth callback for the pair token is the trigger that calls `billing.upgrade_to_household`.

### Two existing single customers who want to merge into one household

This is the case where two parents both already pay for individual tier separately ($20/month annual or $24/month monthly each) and now want to consolidate into one household subscription. In v1, this is **admin-handled** — they email support@dailynest.io and an admin endpoint:

1. Picks the "winner" account (usually the one with the longer-running subscription or more data).
2. Reassigns the other user's `household_id` to point to the winner's household.
3. Cancels the loser's Stripe subscription with a prorated refund of the unused portion.
4. Sets the winner's `billing_tier` to `household` and modifies their Stripe sub to the household price.
5. Merges any conflicting state (kids with the same name across the two accounts, etc.) — by hand if needed in v1.

Phase 2 makes this self-serve with mutual confirmation. The admin endpoint is `POST /admin/household/merge?key=...&winner_user_id=...&loser_user_id=...`.

### Downgrading back to individual (unpairing)

Out of scope for self-serve in v1 — admin-handled. If a household wants to unpair (divorce, partner left, partner just doesn't want to keep contributing), they email support@dailynest.io and the admin endpoint reverts billing to individual tier at the next renewal cycle, removes the partner user, and leaves the primary user with the full state intact. Phase 2 makes this self-serve.

### Announcement email — disambiguation language

The announcement email must lead with the distinction from the recipient feature, since existing customers already know about recipients. Draft copy (subject to BRAND.md voice):

> Subject: Now you can add another inbox
>
> If you and your partner both get kid emails — school, activities, appointments, pickup changes, soccer schedules, picture day reminders — DailyNest can now see both of your inboxes and roll everything into one daily digest.
>
> This is different from adding a recipient. A recipient gets a copy of your digest by email (good for a caretaker, grandparent, or partner who just wants the daily summary). A partner shares their inbox AND gets their own DailyNest account. You'll both see the same events, action items, and dismissals.
>
> [If grandfathered: As a founding customer, this is included at no extra cost.]
> [If not grandfathered: The household tier is $25/month (billed annually) or $28/month. Since you're on the annual plan, we'll charge the prorated difference (a few dollars depending on how much of your year is left) when your partner accepts.]
>
> [Open my dashboard] [Learn more]

Final copy refined during implementation; this draft locks the message structure.

## Homepage pricing card

The existing pricing card on `templates/landing.html` (the "One plan. Nothing missed." section, around lines 695-728) shows a single individual tier with an Annual/Monthly cadence toggle. To launch the household tier publicly, the card adds a NEW tier toggle ("Scan one inbox" / "Scan both parents' inboxes") above the existing cadence toggle, but otherwise keeps the same compact one-card layout from the existing design.

The toggle copy is deliberately capability-focused (not relationship-focused like the dashboard's "Add another inbox" pill). On the homepage, a first-time visitor is comparing what the product does; the explicit "scan" verb makes the multi-inbox value unambiguous and avoids any read-as-recipient confusion.

### Card layout (preserving the existing format)

```
┌── Pricing card ──────────────────────────────┐
│  [ Scan one inbox ]  [ Scan both parents' inboxes ] │  ← NEW tier toggle (pill)
│  [  Annual  ]   [  Monthly  ]               │  ← existing cadence toggle
│                                              │
│  $20 /month                                  │  ← updates by tier × cadence
│  $240/year, billed annually.                 │  ← cadence line
│  Save 17% vs. monthly.                       │
│  ────────────────────                        │
│  • Daily briefing, sorted by kid             │
│  • Week Ahead preview                        │
│  • Per-kid timeline                          │
│  • Assign events and tasks to share the load │
│  • One-tap calendar sync                     │
│  • Unlimited recipients                      │
│  • Read-only Gmail access                    │
│  • [Household-only items appear here when    │
│     "Scan both parents' inboxes" is selected]│
│                                              │
│  [Start your 14-day free trial]              │
│  Credit card required. Cancel anytime.       │
└──────────────────────────────────────────────┘
```

The section heading stays singular ("One plan. *Nothing missed.*") — the household tier reads as an expanded version of the same product, not a different product.

### Price matrix (tier × cadence)

| Tier | Annual | Monthly |
|---|---|---|
| Scan one inbox (default) | $20/month | $24/month |
| Scan both parents' inboxes | $25/month | $28/month |

### Cadence-line text (displayed below the big price)

| Tier × cadence | Cadence line |
|---|---|
| Scan one inbox + Annual | "$240/year, billed annually. Save 17% vs. monthly." |
| Scan one inbox + Monthly | "Billed monthly. Cancel anytime." |
| Scan both parents' inboxes + Annual | "$300/year, billed annually. Save 11% vs. monthly." |
| Scan both parents' inboxes + Monthly | "Billed monthly. Cancel anytime." |

The $/year prefix on the annual lines is the existing landing-page convention and stays — that's the only place on the site where customers comparison-shop total cost, so the year figure earns its place.

### Features list — what changes for "Scan both parents' inboxes"

The base 7 features stay. When the household tier is selected, the JS appends these to the bottom of the list (the toggle itself already communicates "two inboxes" so the bullets focus on what shared-state means in practice):

- "Both parents get their own DailyNest account"
- "Shared events, action items, and calendar adds"
- "One household digest, no extra cost when your partner joins later"

### Default state

"Scan one inbox" is selected by default. Lower friction, broader audience. "Scan both parents' inboxes" is a deliberate opt-in for households who already know they want to share.

### CTA URL handling

The existing CTA hits `auth_login` with optional `?cohort=...` or `?plan=monthly` params. New URL pattern appends a tier param:

| Tier × cadence | CTA href |
|---|---|
| Scan one inbox + Annual | `/auth/login` (current behavior) |
| Scan one inbox + Monthly | `/auth/login?plan=monthly` (current behavior) |
| Scan both parents' inboxes + Annual | `/auth/login?plan=household` |
| Scan both parents' inboxes + Monthly | `/auth/login?plan=household&cadence=monthly` |

The signup/checkout flow in `billing.py` reads these params and picks the corresponding Stripe price ID.

### JavaScript update

Refactor the existing `setAnnual()` / `setMonthly()` handlers in `landing.html` (around lines 782-803) so that the displayed price + cadence text are produced by a small lookup function `priceFor(tier, cadence)`. Add `setIndividual()` / `setHousehold()` handlers that store the tier and re-call the lookup. The pattern stays vanilla JS — no framework change.

### Closer block — no change

The "Try it free for 14 days" closer block at `landing.html:738-743` is tier-agnostic and stays unchanged. The trial length is the same regardless of tier.

### Mother's Day variant

The `hero_variant == 'mothers-day'` branch at `landing.html:697-699` (and the related CTA copy) is currently tier-agnostic. For v1, the Mother's Day variant continues to show only the Individual tier in the card — adding the household tier toggle on the seasonal variant adds complexity without obvious benefit during a finite-time campaign. The tier toggle ships on the standard `hero_variant` branch only.

## Billing

### Three Stripe price configurations

All customer-facing pricing is described per-month, even when the underlying billing is annual.

| Tier | Annual billing | Monthly billing | Used by |
|---|---|---|---|
| `individual` (existing) | $20/month (billed annually) | $24/month | Unpaired customers |
| `household` (NEW) | $25/month (billed annually) | $28/month | Paired non-grandfathered households |
| `grandfathered` (existing) | preserved at original rate | preserved at original rate | Pre-2026-04-28 users, even when paired |

The household tier needs two new Stripe price IDs (annual + monthly) created in the Stripe dashboard. Stored as `STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID` and `STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID` env vars on the web service.

### On pair acceptance — non-grandfathered

`billing.py:upgrade_to_household(household_id)`:

1. Look up the household's current `stripe_subscription_id`.
2. Determine whether the current subscription is annual or monthly. Map to the corresponding household price.
3. Call `stripe.Subscription.modify(sub_id, items=[{...new household price...}], proration_behavior='create_prorations')`. Stripe handles the math.
4. Update `households.billing_tier = 'household'`.

If pairing happens mid-trial: skip the modify call entirely. The new household tier kicks in at trial-end.

### On pair acceptance — grandfathered

If `households.billing_tier == 'grandfathered'`, skip the Stripe call entirely. Preserve the existing subscription. The household pairs at no upcharge. (This matches the existing grandfathered-flag pattern.)

### Stripe customer portal

The "Manage billing" link on the dashboard renders only for users whose `id == household.primary_user_id`. Partners don't see it.

### Subscription cancellation

If the primary user cancels via the Stripe portal, the existing webhook handler in `billing.py` sets the customer's `is_active = 0`. We extend it to also set `households.is_active = 0` for that user's household, blocking both members from the app. Both users see a "Your DailyNest subscription ended" interstitial. The partner sees: "Alix's subscription ended. To reactivate, ask Alix or email support@dailynest.io."

If the partner wants to keep DailyNest after a household ends, that's a manual support request in v1.

### Billing boundary

Pricing change happens at **moment of pair-accept**, not invite send. If the partner never accepts, the household stays at individual tier. The `household_invites.accepted_at` row is the source of truth for the boundary.

## Migration

A single backfill that runs once on deploy, following the existing inline-migration pattern in `database.py:_init_db()`. The skeleton:

```python
# Migration: add households table + repoint state tables
try:
    cursor.execute("SELECT household_id FROM users LIMIT 1")
except sqlite3.OperationalError:
    # 1. New tables
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS households (...)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS household_invites (...)
    """)

    # 2. New user columns
    cursor.execute("ALTER TABLE users ADD COLUMN household_id TEXT")
    cursor.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'primary'")
    cursor.execute("ALTER TABLE users ADD COLUMN invited_by_user_id TEXT")
    cursor.execute("ALTER TABLE users ADD COLUMN invite_accepted_at TIMESTAMP")

    # 3. One-shot backfill: every existing user becomes a 1-person household
    cursor.execute("SELECT id, stripe_subscription_id, timezone, digest_time, digest_frequency, digest_days, grandfathered, is_active FROM users")
    for row in cursor.fetchall():
        hh_id = uuid.uuid4().hex
        tier = 'grandfathered' if row['grandfathered'] else 'individual'
        cursor.execute("""
            INSERT INTO households (id, created_at, primary_user_id, billing_tier,
                                    stripe_subscription_id, timezone, digest_time,
                                    digest_frequency, digest_days, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (hh_id, now(), row['id'], tier, row['stripe_subscription_id'],
              row['timezone'] or 'America/New_York',
              row['digest_time'] or '07:00',
              row['digest_frequency'] or 'daily',
              row['digest_days'] or 'everyday',
              row['is_active']))
        cursor.execute("UPDATE users SET household_id = ?, role = 'primary' WHERE id = ?", (hh_id, row['id']))

    # 4. Add household_id to state tables and backfill from users
    state_tables = [
        'children', 'pending_events', 'action_items', 'digest_history',
        'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
        'digest_recipients', 'digest_parents', 'item_assignments',
        'kid_profiles', 'extracted_entities', 'learned_senders'
    ]
    for table in state_tables:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN household_id TEXT")
        cursor.execute(f"""
            UPDATE {table}
               SET household_id = (SELECT household_id FROM users WHERE users.id = {table}.user_id)
        """)
```

After this runs, every user has exactly one household with exactly one member. Subsequent code reads from `household_id` for all state queries. Existing dashboards and digests are byte-identical to before.

### Rollback story

If anything breaks, the new columns and tables can stay in place; code is reverted to read by `user_id` again (the old column is intact on every state table). The deploy is safe to revert without a database rollback.

## Testing

1. **Local migration dry-run.** Snapshot prod SQLite, run migration on a copy, verify every user has `household_id`, every state-table row has `household_id`, counts match. Run a digest for one user before vs after migration — output should be byte-identical (1-person household ≡ pre-migration user).

2. **End-to-end pairing test.** Use a test Gmail. Alix sends invite → check email arrived → click pair link → OAuth → verify partner row created in users with the correct `household_id` and `role='partner'`, invite marked accepted. Next scheduled digest is received by both users and pulls from both inboxes.

3. **Dedup test.** Send the same kid-related email (e.g., a fake PTA permission slip) to both test inboxes — one cc'd to the other. Run the digest. Verify only one event extracted and one Claude parse call billed.

4. **Billing test on Stripe test mode.** Stripe test customer on individual annual ($240/yr in Stripe = $20/month customer-facing) → trigger pair-accept → verify subscription items modify to household annual ($300/yr in Stripe = $25/month customer-facing) with correct proration. Then run the grandfathered branch: set `billing_tier='grandfathered'` before accept → confirm Stripe is NOT touched.

5. **Scheduler test.** Boot the app after migration with one paired household. Verify exactly one APScheduler job exists for the household (job ID `digest_household_<id>`). No leftover per-user jobs.

6. **Cancellation test.** Cancel primary user's Stripe sub via portal → webhook fires → confirm both users in the household go inactive together.

7. **Token-revoke test.** Manually invalidate the partner's stored Gmail token. Run digest. Verify it sends with only the primary's inbox data and an admin alert fires (log line is fine for v1 since user-facing banner is out of scope).

8. **Phase 0 safety run.** Before pointing all traffic at the new code path, deploy with the migration but keep the existing per-user digest entry point. Run for 24 hours, confirm no regression. Then flip the scheduler to per-household jobs.

## Open questions to answer during implementation planning

- Exact Stripe price IDs and the spelling of the new env vars.
- Whether the "Add another inbox" pill copy is "Add another inbox" or "Connect another inbox" (UX wording call — defer to a Figma round if needed).
- Whether `learned_senders` (LUP) gets its `household_id` populated immediately or stays NULL until Phase 2 promotes LUP to household-scoped.
- Whether the partner's role can be self-promoted to primary (e.g., "transfer billing to me"). Likely deferred to Phase 2.

## File-level change summary (rough)

| File | Change |
|---|---|
| `database.py` | New `households` + `household_invites` tables. Migration block. New CRUD: `insert_household`, `fetch_household`, `fetch_active_users_for_household`, `fetch_household_recipients`, `update_household_schedule`, invite CRUD. |
| `auth.py` | Branch in `handle_oauth_callback` for pair-token path. |
| `web_server.py` | New routes: `POST /household/invite`, `GET /pair/<token>`, `POST /pair/<token>/accept`, `POST /admin/household/unpair`. Dashboard pill condition. |
| `email_service.py` | `send_household_invite` Resend template. |
| `main.py` | Rename `run_digest_for_user` → `run_digest_for_household`. Loop over household members. |
| `smart_scanner.py` | Accepts `(user, creds)` — already does, but the call site changes. |
| `claude_parser.py` | Raw-email dedup pass before extraction. State writes shift to `household_id`. |
| `digest_sender.py` | `send_household_digest(household_id)`. Recipient list builder accepts household. |
| `scheduler.py` | Per-household jobs; rename helpers. |
| `billing.py` | `upgrade_to_household`, Stripe modify call, grandfathered short-circuit, household-aware webhook. |
| `templates/dashboard_v3.html` | "Add another inbox" pill (conditional on household.member_count == 1). Disambiguation tooltips on both "Add a recipient" and "Add another inbox." One-time dismissable post-deploy banner. |
| `templates/landing.html` | New "Scan one inbox / Scan both parents' inboxes" tier toggle on the pricing card. JS refactor for tier×cadence price lookup. Updated CTA href params. (Mother's Day variant unchanged for v1.) |
| `templates/pair.html` (NEW) | Trust page partner sees at `/pair/<token>`. |
| `templates/pair_youre_in.html` (NEW) | Post-OAuth landing for partner. |
| `templates/pair_invalid.html` (NEW) | Expired/invalid invite page. |
| `templates/household_invite_modal.html` (NEW) | The "Add another inbox" modal markup (could also live inline in `dashboard_v3.html` if simpler). |

## Success criteria

- An existing customer can invite a partner and the partner can complete pairing in under 5 minutes from email to first digest.
- A paired household receives one daily digest containing events extracted from both inboxes, with no duplication of the same underlying email.
- The Stripe charge for a paired non-grandfathered household is the household tier ($25/month billed annually OR $28/month — whichever cadence the customer is on). Grandfathered households pair without any charge change.
- Migration runs on prod without user-facing impact — unpaired users see identical dashboards and digests before and after.
- Admin can unpair a household by hitting one endpoint, and the partner user is removed cleanly with billing reverted.
