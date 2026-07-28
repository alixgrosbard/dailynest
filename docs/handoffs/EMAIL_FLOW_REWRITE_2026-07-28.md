# Email flow: recommended new version (July 28, 2026)

Written for Alix. Nothing here is shipped. The drip copy is mirrored in the
`Email drips` Notion database and is editorial, so it's her call, not mine.

## What's actually wrong

Drip 8 ("How to use your digest," Day 2) is the first real instruction a new
customer gets. It teaches four buttons. Three of them are wrong.

Verified by reading the live render path, not from memory. `_is_new_variant()`
is the shipping layout for every user since the 2026-07-15 fleet flip. Inside
that branch, both `_v2_render_action_row` (digest_sender.py:10614) and
`_v2_render_event_row` (digest_sender.py:11723) render exactly three controls:

| Drip 8 teaches | Actually in the digest |
|---|---|
| Edit | Does not exist |
| Who's got it? | Does not exist |
| + Calendar | Exists |
| Dismiss | Exists, but the button is labeled **Hide** |
| (not taught) | **See email** exists and is never mentioned |

So a new customer reads the email, goes looking for Edit, and finds nothing.
That happens on day two of a paid trial, which is the worst possible moment.

The four settings links in the same email all resolve to real routes. Those
are fine and should stay.

## Recommended drip 8 rewrite

Teach the three controls that exist, in the order a parent would use them.

> **How to use your digest.**
>
> You've gotten a couple now. Each item has three buttons under it.
>
> **+ Calendar** — One tap and it's in your Google Calendar. No copying, no typing.
>
> **See email** — Opens the original school email, for when you want the full
> context or need to reply to the teacher.
>
> **Hide** — Not relevant? Tap it. DailyNest learns what to keep out of your
> digest next time.
>
> Try tapping one on your next digest.

(Em dashes above are markdown formatting for readability only. In the actual
copy use commas or periods, per the house rule.)

Keep the "More you can do in settings" block exactly as is.

## Recommended co-parent drip rewrite

The co-parent drip currently sells per-item assignment: *"you tap 'Who's got
it?' and assign it to them."* That control doesn't exist, so the entire premise
of the email is selling something we don't have.

The co-parenting capability we DO have is better and should be what the email
sells:

1. **Add them as a recipient** (`/settings/recipients`) so the same digest
   lands in their inbox every morning. No app, no login, nothing for them to do.
2. **Pair inboxes** so DailyNest scans both parents' email, which catches the
   school mail that only ever goes to one of you.

Point two is worth leading with. It's the household feature, it's the upsell,
and per the September campaign notes it should be surfaced more, not less.

Suggested spine:

> Half the school email only goes to one parent. Whoever filled out the form in
> August gets the field trip notice, and the other one finds out at bedtime.
>
> Two ways to fix that:
>
> Add them as a recipient and they get the same digest you do, every morning.
> Nothing to install.
>
> Or connect their inbox too, and DailyNest reads both. Then it doesn't matter
> which parent the school emailed.

## Gap worth noting separately

No email in the flow mentions texting at all, even though it's now in the
onboarding form and on the dashboard. Once SMS behavior is settled, one drip
should introduce it. I'd hold that until the reply capability is real, since
the SMS overpromise on the dashboard is exactly the error we just cleaned up.

## Why I didn't just ship it

Two reasons. Customer-facing email copy is editorial and yours. And the drips
are mirrored in the `Email drips` Notion database (data source
`4cb17bc4-08a7-4195-9422-66e2db625b30`), so the sync protocol runs Notion first,
then code. Say the word and I'll write it into `drip_emails.py` directly, or
into Notion for you to edit first.
