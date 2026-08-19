# Betty size-hold — the hours-long park (2026-08-18)

**For the digest-architecture session.** This is the case, not a proposal.
Read this before you change 2.0 conserve, the size gate, or "Left out."

---

## Two letters. Two sizes. One parent.

Betty Jones (`bettyojones@gmail.com`). Kids Mary / John / Anne.
Timezone `America/New_York`. Digest 2.0 live path.

There were **two different letters** that day. Comparing them to each
other is how the 59.5 KB story went wrong.

| Letter | When (UTC) | Raw HTML | Would Gmail clip it? | What happened |
|---|---|---|---|---|
| Morning hold **249** | ~11:09 | **80,090** | **Yes** | Parked. Founder alert had RELEASE + RE-RUN only. Auto-rerun ~14:04 still held. |
| Afternoon send | 14:35 | **60,959 (59.5 KiB)** | No | Sent after we hid 81 leftover catalog to-dos by hand. Resend `d4a6fc03-a133-45e4-9f87-c8c91d584813`. Delivered 10:35 AM ET. |

PR 61's spec note said: Betty held for `gmail_clip`, but the delivered
letter is 59.5 KB vs Gmail ~102 KB, so "the guard fired on a digest that
wouldn't have clipped."

That compared the **afternoon** letter to Gmail's **on-the-wire** clip
point. Wrong letter. Wrong stick.

- Gmail clips at **102,400 encoded bytes** on the wire.
- Raw HTML clips around **74,200** (`GMAIL_CLIP_HTML_BYTES`).
- The gate's `HARD_FIT_CEILING` is **71,608** (`102400 / 1.43`).
- Check id `gmail_clip` in the safety gate means "never-clip ladder
  missed HARD_FIT." It compares **raw** HTML, not encoded bytes.

Morning: 80,090 > 74,200. 80,090 × 1.38 ≈ 110k > 102.4k. **The hold was
right.** Do not RELEASE that snapshot — it sends the fat 80k letter.

Afternoon: 59.5 KiB is the letter **after** leftover cleanup. Of course
it fits. That is not evidence the morning hold was a false alarm.

## Why she waited hours

2.0 **skips the 1.0 never-clip ladder** so shadows can be scored:

```
if self._is_oneshot_render():
    # whale-30 / adaptive only
    # no tiers 1–5
```

`_is_oneshot_render` is live **or** shadow. Live inherited the skip.

What 2.0 would try instead:

- **whale-30** — if the letter is over the ceiling, re-render Coming Up
  at 30 days (Disney-in-October). Betty's fat was **undated leftover
  to-dos**, not October events. Whale-30 would not have saved her.
- **conserve_open_items** — re-adds open to-dos with no deadline, or a
  deadline in the next 14 days. `_conserve_is_catalog_noise` only drops
  photos / donations / optional. `_cap_action_items` (`ONESHOT_ACTION_CAP=5`)
  is **undated only**. Dated leftovers are unlimited.

So the morning letter was: a handful of real Today/Tomorrow rows + a
catalog of leftover homework the model did not name. 80k. Hold.
Nothing in 2.0 dropped the leftovers and sent the rest. A human had
to hide 81 rows, then admin-send.

**The product failure is the hours, not the hold.** A leftover-fat
letter should shrink and leave the same morning. A true
Today/Tomorrow whale may still park.

## What "Left out: 91" was

Mostly **our** cleanup, not "2.0 declined 91 real things."

The Hidden footer is `get_hidden_items_for_user_since` (25 hours) via
`digest_sender._v2_render_hidden_items_block`. That window included:

- 81 leftover catalog to-dos we hid (`admin_manual`)
- Amazon (already hidden at 14:03)
- Saint David's
- a few others

Do not use Betty's 91 as a 2.0-missed-items score. PR 61's `/admin/left-out`
by `hidden_reason` is still the right next read tool — once you can
split `admin_manual` from `oneshot_check`.

2.0 writes hidden rows only at `persist_parsed` for items the model
mentioned and the check hid. Unmentioned items may have **no row**.
`SCAN_DISPOSITIONS` does not fill that hole (`oneshot_digest.py` has
no dispositions write).

## The fix this case wants

Live 2.0 only (not shadows): if the letter is over `HARD_FIT_CEILING`,
**drop leftovers and re-render once**, then send.

Leftover =

- conserved and not Today/Tomorrow, or
- an undated to-do (empty deadline / `9999` sentinel)

Keep =

- Today and Tomorrow (never dropped)
- dated Coming Up events the model named

Then whale-30 still runs if the slim letter is still over.

If Today/Tomorrow alone is over the ceiling, leftover-fit finds
nothing to drop and the gate parks. That is the remaining hold.

Render-only. Rows stay in the DB and can come back tomorrow. The
parent gets this morning's letter.

Code: `DigestSender._v2_oneshot_leftover_fit_if_needed`.
Log line: `[oneshot leftover-fit]`.

## Numbers to keep in your pocket

- Hold 249 HTML: **80,090**
- Ceiling: **71,608**
- Sent HTML: **60,959**
- Brief morning: `events=14 actions=33 conserved_events=1 conserved_actions=34`
- Brief send: `events=16 actions=18 conserved=0/0`
- Admin send job: `c682366e-dcaf-45c8-aaa3-9b84460dbb54`
- User id: `5e68b0c6-db75-4ad6-91b3-b7e132672d8c`
