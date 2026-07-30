# The Aug 14 incident: a hidden row is a permanent tombstone

**Date:** 2026-07-30
**Severity:** highest class — a date the parent personally supplied never reached her digest
**Commits:** `ae66afe` + `9c87e41`
**Why this is for the main-engine session:** the SMS surface is only how we
*found* it. Two of the three defects live in the shared engine and affect
every user on every email.

---

## What the founder saw

She photographed a camp newsletter and texted it in. The reply confirmed:

> Got it. Added: Return completed medication form Mon Aug 3, Last Day of Camp Fri Aug 14.

**Last Day of Camp never appeared in her digest.** Re-sending the same flyer
on three separate occasions never fixed it.

## What actually happened

Extraction was fine. Storage was fine. Then:

```
pending_events
  title           Last Day of Camp - Riverside Day Camp
  start_time      2026-08-14
  source_email_id sms-MM5a8956598c940b5b15569503     <- her own text
  hidden_reason   judge_relevance                     <- the AI judge hid it
  dismissed_at    NULL                                <- she never dismissed it
```

The relevance judge decided a camp date the parent had personally
photographed and sent us was not relevant enough to show her.

## Three distinct defects, ranked by blast radius

### 1. A hidden row acts as a permanent tombstone (MAIN ENGINE — all users)

This is the one worth the advisory session's attention.

Dedup matches against rows **regardless of `hidden_at` / `dismissed_at`**.
So once any row is hidden — correctly or not — every future arrival of that
same item is swallowed as a duplicate and inherits the hidden state. The
item can never come back.

Confirmed against the founder's real data: the 08:18 re-send extracted all
four camp items. Visiting Day and Color War were new, so they stored. Last
Day of Camp deduped against the hidden Jul 28 row and vanished. The
medication form deduped against a row she'd dismissed on Jul 28.

**This is not SMS-specific.** For ordinary scanned email, the same shape
applies: judge (or any born-hide) wrongly hides an item → the school sends a
reminder about the same thing next week → dedup swallows the reminder →
the item is invisible forever, and no amount of re-notification recovers it.
One wrong hide is permanent, silently, per item.

Worth deciding for the main engine:
- Should dedup ignore hidden/dismissed rows, so a fresh arrival can
  resurrect a wrongly-hidden item?
- Or should a dedup *hit against a hidden row* clear the hide (treating
  re-arrival as evidence the hide was wrong)?
- Dismissed is different from hidden: a dismissal is the parent's own
  decision and probably SHOULD suppress re-adds. A hide is *our* guess and
  probably should not.

That distinction — parent-decided suppression vs machine-guessed
suppression — is the crux, and it isn't currently drawn anywhere in dedup.

### 2. The relevance judge had no user-submitted exemption (fixed)

We already had an established principle: **content the parent deliberately
sends us must never be relevance-filtered, because the act of sending IS the
relevance signal.** Correctness filters (never invent a date, past-date,
dedup) still apply; relevance filters must not.

That exemption was implemented at the parser layer (camp narrowing rule 2l,
grade-mismatch guards 6b/6d, `apply_camp_staff_content_guard`) and at the
render layer (LUP silent-hide). **The judge never received it.** It was the
last relevance filter in the pipeline still able to veto her own submissions.

Fixed in both judge paths:
- `judge_consumer.py` — the in-digest judge
- `judge_sweep.py` — runs the *same* judge over already-stored rows hours
  later, so exempting only the consumer would have left submissions
  hideable after the fact

Both now skip rows whose `source_email_id` starts with `sms-` or `fwd-`,
via a local `_is_user_submitted()` mirroring `digest_sender`'s helper.

Recurrence check now in the Production Log, so the daily regression job
catches any reappearance:

```sql
SELECT count(*) FROM pending_events
WHERE hidden_reason = 'judge_relevance'
  AND (source_email_id LIKE 'sms-%' OR source_email_id LIKE 'fwd-%')
```

### 3. The confirmation lied about what persisted (fixed, but a general lesson)

The 3:57 AM reply said "Added: ... Last Day of Camp Fri Aug 14" while
storing **zero rows**. The ingest returns the *existing* row on a dedup hit,
so a truthy return never meant anything was written. Any layer that reports
success by "did the call return objects" rather than "did state change" can
over-claim the same way.

Now ground-truthed by counting rows carrying that message's own
`source_email_id`. Zero means it says "already in your Digest" instead.

## Method note (the reason this got found at all)

Prior rounds guessed at the layer and shipped three prompt edits that
changed nothing, because the diagnosis was never isolated. What worked:

1. **Raw pre-guard capture.** The extraction bench now records what the
   model returned *before* the guard stack runs, so "model under-extracted"
   and "a guard ate it" stop being indistinguishable.
2. **Testing the deterministic half locally.** Feeding a canned ideal
   payload through the full post-extraction guard stack proved the guards
   were innocent for the dry-cleaning case, with no API key needed. That
   single test redirected the fix from guards to prompt in one step.
3. **Reading actual production rows.** `/admin/inspect-emails` with a
   4-day window showed `hidden_reason=judge_relevance` directly. No
   theory survived contact with that row.

The generalizable rule: when an item goes missing, capture state at **every
transition** (model → guards → store → judge → render). Any stage without
observability becomes the place bugs hide, and three sessions of prompt
edits were spent on a stage that was never the problem.
