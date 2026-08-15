# Spec: ParentSquare honesty + screenshot habit

**Date:** 2026-08-15. Founder: "let's scope a real plan for #1."
**#1 is not conflict heads-up.** Conflicts already shipped (`6572f54`).
This is the $20 bet: *class texts, flyers, and ParentSquare posts are
not in Gmail — tell the truth, and make a screenshot the way in.*

**Status:** HELD 2026-08-15. Founder: "Let's hold on this one."
Do not implement. Do not flip a flag. Copy and customer-fit are
unresolved (we only see a Gmail notification, never the post; Alix
does not get ParentSquare mail). Spec stays as a parked plan.
**Scope when built:** founder account first, Digest 2.0 only.
**Roadmap:** [ParentSquare / class texts / flyers are not in Gmail](https://app.notion.com/p/3bd4f2f99ec581df8aa4e035c06f28d1)

---

## 1. For Alix (plain English)

DailyNest reads Gmail. That's the product.

A lot of kid life never hits Gmail:

- A teacher posts Picture Day in ParentSquare. You get "Ms. Rivera
  posted Picture Day — sign in to view." The date is behind a login.
- A class WhatsApp screenshot.
- A flyer on the school door.

We will **never log into ParentSquare for you.** Scraping a school
portal is a login wall, a terms-of-service mess, and a way to silently
get the date wrong.

The honest product is:

1. When Gmail only knows *that* something was posted, the briefing
   says so — and asks you to **text us a screenshot**.
2. You already can text a photo or forward to `save@dailynest.io`.
   That path works. We don't rebuild it.
3. Next morning, the dated thing from your screenshot is in the
   briefing like it came from email.

That's the habit. One thumb. Same briefing.

What you see on a ParentSquare morning (locked copy, edit if you hate
it):

> **Text us a screenshot of Picture Day**
> The date isn't in the email.

Not: "Open ParentSquare to see Picture Day." That sends you into the
login wall and leaves DailyNest empty.

---

## 2. What we are not doing

- Scraping ParentSquare / ClassDojo / Seesaw (or storing a school
  password).
- A new scanner tier, filter, or promoter (convergence moratorium).
- Unpausing CRM. Email 3 already teaches this habit; it stays off
  until you flip the lifecycle flag on purpose.
- Changing the SMS extraction prompt (re-run
  `/admin/sms/extraction-bench` before any prompt edit; all four
  founder cases were green at the last flip).
- Calendar-that-writes-itself, Saturday dad/nanny note, or form
  prefill (those stay on the Roadmap as separate rows).
- Flipping `PORTAL_POST_POINTER_ENABLED` fleet-wide. That 1.0 flag is
  still dark, and its copy is the old "Open ParentSquare" line.

---

## 3. What already exists (do not rebuild)

| Piece | Where | Live? |
|---|---|---|
| Portal-post pointer (1.0) | `claude_parser.synthesize_portal_pointer_items` | Dark. `PORTAL_POST_POINTER_ENABLED` default OFF. Copy: `Open {ParentSquare} to see: {title}`. Framed-title gate (no ClassDojo points). No date minted. |
| Portal sender list | `_PORTAL_PLATFORM_ROOTS` / `_PORTAL_PLATFORM_LABELS` | ParentSquare, ClassDojo, Seesaw, ClassTag, TalkingPoints, Konstella, Bloomz, Band, Remind, Brightwheel. |
| Link fetcher skip | `link_fetcher.py` `portal_unsupported` | On. We do not fetch login pages. Correct. |
| SMS inbound | `sms_inbound.py` + Twilio webhook | Dark in *code* (`SMS_INBOUND_ENABLED` default OFF). Confirm the Render flag before Ship A. Confirm-before-add if the date isn't in the photo. Dedicated extraction prompt is a separate flag, set ON 2026-07-30. |
| save@ | `forward_in.py` `ingest_synthetic_email` | Same persist path as SMS (`sms-` / `fwd-` source ids). |
| LUP exemption | `digest_sender._is_user_submitted` | User-submitted rows are not LUP-hidden. |
| Email 3 | `lifecycle.build_texting_email` | Copy exists ("The stuff that never makes it to Gmail"). `CRM_ONBOARDING_LIFECYCLE_ENABLED` default OFF. Do not unpause. |
| 2.0 Remember | `oneshot_digest.build_remember_block` | Open to-dos + future stored events. No labeled "you sent this" slice. |

September audit already named the hole: portal email is ingested, date
lives behind login, extraction emits nothing, parent sees silence.
The 1.0 pointer was the patch. It never became the habit, and **Digest
2.0 never runs it.**

---

## 4. The hole, named (why 2.0 is silent today)

Alix is on Digest 2.0 (`ONESHOT_DIGEST_ENABLED`). That path:

1. Gathers **Gmail only** (`_fetch_window_emails`).
2. Does **not** call `claude_parser`, so `synthesize_portal_pointer_items`
   never runs — even if `PORTAL_POST_POINTER_ENABLED` were on.
3. `DIGEST_THAT_WORKS_2026-08-14.md` says "SMS / save@ always in"
   Gather. The code does not put those synthetic messages in the
   gathered window. They land in `pending_events` / `action_items`
   via `ingest_synthetic_email`, then ride Remember only if they
   already persisted.

So today, a ParentSquare "posted Picture Day" email with no date in
the body is a coin flip for the oneshot model: skip it, or invent a
date. Inventing a date is the cardinal sin. Skipping it is silence.

A screenshot she texts at 9pm *does* persist through the SMS path
(if inbound is on and she is opted in). Tomorrow's Remember can see
it as an open to-do / future event — unless the undated-to-do cap
crowds it out, or confirm-before-add is still holding for a YES.

That is the whole job: **ask** when Gmail is hollow, **catch** when
she sends the photo, **don't lie** that we read ParentSquare.

---

## 5. The loop (three beats)

```
Gmail: "Ms. Rivera posted Picture Day — sign in to view"
        │  no date in the body
        ▼
Briefing to-do: "Text us a screenshot of Picture Day"
        │  she texts a photo of the post
        ▼
SMS / save@ dedicated parser → dated item in the store
        │  stub auto-completes
        ▼
Next briefing: Picture Day sits on the real date
```

Beat 1 is new copy + a 2.0 silence-fill (Ship A).
Beat 2 is already built (Ship A go-gate: prove inbound is actually on).
Beat 3 is Remember + stub cleanup (Ship B).

---

## 6. Ship A — the ask (the product)

Founder-only. Default OFF. OFF = byte-identical 2.0 prompt and HTML.

### What she sees

One **dateless** to-do per framed portal post that produced nothing:

- Task: `Text us a screenshot of {title}`
- Detail: `The date isn't in the email.`
- Keep See email / existing row buttons. Do not add a new button.
- If she is **not** SMS-opted-in (`users.phone` + `sms_opted_in_at`):
  same task becomes `Forward a screenshot of {title} to save@dailynest.io`.
  Never tell her to text a number she has not set up.
- Do not print the Twilio number in the to-do title (noisy, unique
  every row). The existing texting thread / Settings is the number.

`{title}` comes from `_portal_post_title` (already strips "Ms. Rivera
posted" / "New post:"). No framed title → no stub. That gate stays.
ClassDojo points and Seesaw blurbs stay out.

### How to code it (2.0-native)

Reuse the existing matcher. Do not copy the root list. Lift
`_portal_platform_for_sender`, `_portal_post_title`, and the copy
helper into a tiny module (`portal_screenshot.py`) that both
`claude_parser` (1.0, still dark) and `oneshot_digest` import. The
1.0 synthesizer can switch to the new copy later; **do not flip
`PORTAL_POST_POINTER_ENABLED` in this ship.**

Two writers, both flag-gated, both refuse to mint a date:

1. **Prompt rule** (same idiom as conflict / calendar extra rules in
   `_extra_prompt_rules`):
   > If an email is from ParentSquare / ClassDojo / Seesaw / other
   > school portal, names a post, and has no date in the body, do not
   > invent a date. Emit one dateless action: "Text us a screenshot
   > of {post title}". The date lives behind a login we cannot read.

2. **Deterministic silence-fill** after the brief, before persist.
   Walk gathered emails. If all of these hold, append one action
   (never overwrite a dated item from that `gmail_id`):
   - sender is a portal root
   - `_portal_post_title` returns a title
   - `date_reader.find_dates(subject+body)` is empty
   - the model produced **zero** events/actions/schedule_changes
     tied to that `gmail_id`

   This is Gather completeness, not a rewriter. Code does not edit
   content it disagrees with — it fills silence the model cannot
   fill because the date is not in the email. Same class as the 1.0
   synthesizer. **Not** a new scanner tier.

   Cap: at most **2 new** screenshot-asks per morning, on top of
   any conserved open stubs. Undated To do is already capped
   (`ONESHOT_ACTION_CAP`, the 7am "5 open" list). Portal asks must
   not eat homework. Prefer the most recent portal emails.

   Do not emit a second stub if an open to-do already asks for a
   screenshot of the same title.

Telemetry (log only, no inject beyond the silence-fill above):
`[portal-screenshot] email_id=… title=… source=model|backstop|skipped_cap`.

### Flag

`PORTAL_SCREENSHOT_ASK_ENABLED`, default OFF, read at call time,
founder-only frozenset (`alixgrosbard@gmail.com`), env
`PORTAL_SCREENSHOT_ASK_ACCOUNTS` may only **narrow**.

**Sunset:** once ON two clean weeks on Alix with (a) no chatty
ClassDojo stubs, (b) at least one real screenshot → dated briefing
row, fold the prompt rule into the unconditional 2.0 prompt, keep
the silence-fill, delete the flag.

### Tests (Ship A)

- Flag off: oneshot prompt extra_rules stay empty (byte-identical
  with both conflict and calendar flags also off; pin the extra
  rule string when this flag is the only one on).
- Framed ParentSquare + no date + zero model items → exactly one
  stub with the locked copy; `deadline` empty.
- Same email with a date in the body → no stub.
- "Sadie earned 5 points this week" → no stub.
- Model already emitted a dated Picture Day from that gmail_id →
  no stub (never overwrite).
- Third portal post in one window → skipped_cap, first two kept.
- SMS-opted-in vs not → text vs save@ copy.
- Existing `tests/test_portal_post_pointer.py` still passes (1.0
  flag still dark; if the helper moves, re-import).

### Go-gates before any Render flip

Confirm on `/admin/flags` (do not guess from code defaults):

1. `ONESHOT_DIGEST_ENABLED` on for Alix (already the live 2.0 path).
2. `SMS_INBOUND_ENABLED` on, **or** she will use save@ that morning.
3. Her user row has `phone` + `sms_opted_in_at` if we use the text CTA.
4. Do not deploy or save env vars inside the 7am ET send window.

Rollback = unset `PORTAL_SCREENSHOT_ASK_ENABLED`.

---

## 7. Ship B — the catch (close the loop)

Do this in the same PR if it's small; otherwise immediately after A
is green on one real ParentSquare morning.

1. **Remember slice.** In `build_remember_block`, when the flag is
   on, add:

   ```
   SHE SENT THESE (screenshots / save@ — treat as source, not noise):
   - {title} ({date} {kid})
   ```

   Source ids `sms-` / `fwd-`, last 14 days, not subject to the 40
   open-to-do cap crowding. This is how DIGEST_THAT_WORKS's "SMS /
   save@ always in" becomes true without dumping OCR into Gather.

2. **Stub completes when the photo lands.** After
   `ingest_synthetic_email` persists a user-submitted item, if an
   open action matches `Text us a screenshot of {title}` /
   save@ variant with token overlap on `{title}`, mark that action
   done (same complete path she would tap). Reason
   `screenshot_received`. Fail-open. No new scanner.

3. **Do not judge-hide what she sent.** Already true for LUP.
   Keep the existing `/admin/unhide` user-submitted repair. Do not
   add a judge pass on inbound SMS.

4. **Confirm-before-add stays.** A blurry photo with no date should
   still ask YES / "what date?" in the text thread. The briefing
   should not invent one. If she's waiting on YES, Remember will
   not have a dated row yet — that's correct.

### Tests (Ship B)

- Remember includes a `sms-` row when the flag is on; omitted when
  off (byte-identical Remember without the slice).
- Persisting "Picture Day, Sept 22" completes the matching stub and
  leaves unrelated to-dos.

---

## 8. Ship C — teach (later, not this build)

`lifecycle.build_texting_email` is already the nurture copy. When
you turn `CRM_ONBOARDING_LIFECYCLE_ENABLED` on, Email 3 teaches the
same habit. **Do not unpause CRM to ship #1.** The digest row is the
surface that works while CRM is paused.

Optional later: first successful inbound SMS reply names the habit
once ("This is how ParentSquare stuff gets in. Screenshot anytime.").
Not in Ship A.

---

## 9. Out of scope (already on the Roadmap)

These stay undone. Do not fold them into this PR.

| Roadmap row | Status | Why not now |
|---|---|---|
| [Calendar that writes itself](https://app.notion.com/p/3bd4f2f99ec58186bda9e22f6e732a3d) | Backlog P1 | Different job: write events to a real calendar, not read a portal. |
| [Saturday weekend note for dad / nanny](https://app.notion.com/p/3bd4f2f99ec58196bdbbc910bb9e295e) | Backlog P2 | Wait until conflict + school calendar have a clean week on Alix (shipped 2026-08-15). |
| [Prefill form fields from the kid card](https://app.notion.com/p/3bd4f2f99ec5817fbfcfe856d1ec0212) | Backlog P2 | Inventory which forms are links vs PDFs first. |

---

## 10. Build order when Alix says go

1. `portal_screenshot.py` (matcher + copy + flag + silence-fill).
2. Oneshot extra rule + post-pass + tests. Commit. PR.
3. Founder-only flag off in the deploy; flip after `/health` matches
   the SHA, outside the send window.
4. One shadow: `/admin/oneshot-shadows/run?user=alixgrosbard@gmail.com`
   on a morning that has a real portal post, or a fixture email
   injected into a shadow.
5. Ship B Remember + stub complete if not in the same PR.
6. Watch two weeks. Then sunset the flag.

Do not merge this spec as if the feature shipped. This file is the
plan. Production Log for the *feature* waits until Ship A lands.
