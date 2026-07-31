# "Due tomorrow" for something that isn't due: availability dates stored as deadlines

**Date:** 2026-07-30
**Reported by:** founder, from a REAL CUSTOMER's text (Lauren Freeman)
**Severity:** high — we asserted a deadline that does not exist, to a paying user
**Owner:** main-engine session (the defect is in extraction, not SMS)

---

## What the customer got

> Due tomorrow: Complete the PUSD Annual Update in the Infinite Campus
> Parent Portal. - DailyNest

## What the source email actually said

From `no-replies@piedmont.k12.ca.us`, subject *"Let's Get Ready for a Great
School Year! Complete Your Annual Update Starting July 31st"*:

> ...is **available** in your Infinite Campus Parent Portal **starting
> July 31st at 9:00 AM**.

July 31 is when the portal **opens**. It is not a due date. The email
states no deadline at all.

## The defect

The parser wrote July 31 into `action_items.deadline`. That field means
"this is due on". An availability/opening date was recorded as a deadline,
so every downstream surface faithfully renders a deadline that does not
exist.

**This is not an SMS bug.** The wrong value is in the stored row, so the
digest renders it the same way. SMS is just where it was noticed, because
the night-before text says the word "Due" out loud.

### Why the render layer cannot fix it

The stored task text is:

> Complete the PUSD Annual Update in the Infinite Campus Parent Portal

The word "starting" appears **only in the source email**, never in the
extracted item. By the time any renderer sees this row, the distinction
between "opens July 31" and "due July 31" is already gone. A defensive
render-side guard would be guessing.

## Suggested direction (main-engine call, not mine)

The prompt needs an explicit distinction between three date semantics that
currently all collapse into `deadline`:

| Source language | Meaning | Correct field |
|---|---|---|
| "due by", "must be submitted by", "deadline", "return by" | a deadline | `deadline` |
| "opens", "available starting", "begins", "registration opens" | an availability window START | NOT a deadline |
| "happening on", "join us" | an event | `events` |

The safest framing, consistent with the never-invent-a-date rule already in
the prompt: **only populate `deadline` when the source states an obligation
by that date.** An opening date with no stated deadline should either become
an event, or an action with no deadline, but never a deadline.

Worth checking whether this generalizes: any "starting/opens/available"
school email (registration windows, portal openings, sign-up periods,
store openings) is likely mis-stamped as due, fleet-wide. If so this is a
class, not an anecdote, and probably shows up as a cluster of items whose
`deadline` equals a window-open date.

### Adjacent render-side observation (lower priority, my surface)

`sms_moments._FORM_ITEM_TYPES` = `{'action', 'permission_slip', 'rsvp',
'payment', 'form'}`, and **everything in that set renders as "Due
tomorrow:"** — including the generic `action` bucket, which carries no
deadline semantics of its own. Even after the parser is fixed, "Due" is a
stronger claim than a generic dated action supports.

I have deliberately NOT changed this yet: if the parser stops putting
availability dates in `deadline`, "Due tomorrow" becomes correct again, and
patching the wording now would mask the real defect. Flagging it so the
decision is made once, at the right layer. If the main-engine session
concludes `deadline` will remain best-effort, tell me and I will soften the
SMS wording to a neutral "Tomorrow:" which is true in both cases.

## Verification note

There is now a live extraction bench for user-submitted content
(`/admin/sms/extraction-bench`) that runs the REAL model over frozen
fixtures and reports missing/incorrect dates per case, including raw
pre-guard output so model-vs-guard is unambiguous. The same pattern would
work for this class: freeze this Piedmont email as a fixture, assert that
July 31 does NOT land in `deadline`, and make it a red test before changing
the prompt. Happy to add that case if useful.
