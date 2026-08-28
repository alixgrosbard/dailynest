# Five disk-only 2.0 letters — Friday Aug 28, 5:34–6:11pm ET

Docs-only. **Do not merge.** Asking Claude to review the grades and the “did today’s pile actually show up in the letter?” calls.

No emails went to Alix. These are `/admin/oneshot-preview?memory=1&bg=1` copies: persist=False, send=False, HTML saved on disk. Grade the **HTML**, never a text dump. Login tokens stripped.

## What shipped, and when

Live site: `18730740` (`/health` matches). Deployed 2:51pm ET. We did **not** restart — 5:34pm ET is still next to a send hour.

Morning letters (Resend HTML, what Gmail showed) went out **before** that SHA:

| Family | Resend id | Sent (ET) | Subject Gmail showed |
|---|---|---|---|
| Alix | `d848e29c-f6e1-4ce9-a385-a0f91bb84c7b` | 7:08am | Today: Future Stars Basketball Camp + 16 more |
| Jordan | `94735a72-67b6-44b1-8e0c-bc9ef0aac782` | 8:07am | Today: Yankee Trails charter quote #39088 deadline + 15 more |
| Betty | `3e3f662e-7f3e-4fe7-8abd-fc6b1a573173` | 7:12am | Today: OWSC: Fall competitive games begin + 29 more |
| Becky | `4a0a7aa3-edf4-4ac1-886a-2b889c433c57` | 12:35pm | Today: North Street Bridge Construction Project + 25 more |
| Frances | `76a9e6f6-cb0c-41d5-a292-44d263216593` | Thu 9:08pm | Tomorrow: Hustle Spirit Cheer Summer Camp + 19 more |

Tonight’s previews are the first letters on `18730740`.

Letter-facing pile since last night (the ones a parent could notice):

1. A second AI pass is supposed to edit the letter, then it sends (#222, 2:32pm ET).
2. Don’t delete a first day of school from **today’s** letter (#219).
3. Hide-stays-hidden landed, then got pulled back the same hour (#183 then #221) — persist=False so these copies never hit that path.
4. Put dates back on this week’s games / don’t trust another machine’s summary (#207, last night).
5. ChatGPT re-reads every 2.0 letter and may act (already on).

## Draft call (please challenge)

**Engine ran.** Five of five built. Real briefing layout. Nobody was emailed.

**The afternoon “AI edits, then it sends” pass did not touch these letters.** Every run logged:

`[editor] review failed (no-op): Messages.create() got an unexpected keyword argument 'temperature'`

Same hole as the QA reviewers (`tests/test_spotcheck_temperature_fallback.py`). And even if it had returned a decision, 2.0 forces `_apply = False` on that editor (`digest_sender.py`: “if oneshot render, don’t apply”). Shadow log on Frances: `0 row would-decisions`. So #222 is unmeasured on 2.0.

**ChatGPT did act.** `gpt-5.6-sol` findings → acting counts: Alix 10, Becky 20, Jordan 4, Betty 10, Frances 59. That is the only extra pass that actually ran.

**First day of school is mixed, not a win.**

- Betty: Breck first day still in the letter. Good.
- Alix: first day of school is a **folded subline** under a Pre-K transition row, not its own row (this morning it was its own row).
- Frances: Thursday’s letter had “First Day at Sacred Heart (SH91)” and “first day of school (PS 198)”. Tonight’s copy has **neither**. Sacred Heart’s title is “First Day at …”, which the keep-alive pattern does not match (`first day of school/class`). PS 198 **does** match and still vanished — likely the checker (Frances had 3 stale + 28 marketing + 59 acting).

**Yesterday’s leftover defects are still in the HTML.**

- Becky: Congressman Himes internship and SAT still on the letter (no one-thing line, same as Thursday).
- Betty: two identical “Submit overdue health enrollment to Breck School” rows; `Fwd: There's Still Time to Join Us This Summer` still a dated row.
- Jordan: still no one-thing / we-read line. Yankee Trails deadline (this morning’s Today) is gone from the row list by evening, which may just be “the day ended.”
- Alix: Theme Day / Google Lab still out (good). Picture retake day dropped vs morning.

**“Today’s merges made tonight’s letters cleaner” is mostly unmeasured for the afternoon editor, and Frances’s two first-day rows got worse.**

## The five letters

HTML in this folder. Previews never went to Resend. Morning/Thursday files **are** Resend HTML.

### Alix — 5:34pm ET preview

- Subject: Coming up: New York Empire Baseball Wed + 27 more
- One thing today: Upload Jack’s OTC Medication Form to Magnus Health.
- We read 61 emails. 9 need you.
- 22 rows, Later only. First day of school present as a subline under Pre-K transition, Thu Sep 10.
- ChatGPT: adult 1, duplicate 4, wrong_kid 1, stale 1, date_suspect 1, newsletter_prose 1, marketing 1 (acting 10).
- vs 7:08am Resend: Future Stars (this morning’s camp) correctly gone; more Magnus to-dos (9 need you vs 3); picture retake day gone; first day no longer its own row.

### Becky — 5:42pm ET preview

- Subject: Coming up: Review Riverside School Summer Read Sun + 26 more
- No one-thing. No we-read. (She is on the allowlist. Same miss as Thursday.)
- 23 rows, Later only.
- Internship, SAT, GHS grant still in.
- No Riverside first-day **row** in morning or preview (only SAT “first day of Rosh Hashanah”).
- ChatGPT acting 20 (wrong_kid 5, marketing 4, date_suspect 4, duplicate 4, parent_admin 1).
- vs 12:35pm Resend: North Street Bridge / Today block gone; Meet & Greet Teachers gone; internship kept.

### Jordan — 5:50pm ET preview

- Subject: Coming up: Point O’Pines Reunion: charter bus Sun + 13 more
- No one-thing. No we-read. 9 rows, Later only.
- ChatGPT acting 4 (marketing 1, duplicate 3).
- vs 8:07am Resend: three Yankee Trails Today rows gone; added Central Synagogue last day, Flag Football, lice-check fee, camp meet-and-greet; dropped Family Camp Michigan/Maryland end rows and Dribbl basketball.

### Betty — 6:00pm ET preview

- Subject: Today: Breck Night at Target Field + 25 more
- 25 rows. Today / Tomorrow / Later.
- **Breck School: First Day of School 2026–27 still there** (Mon Aug 31, John).
- Duplicate Breck health enrollment still duplicated.
- `Fwd: There's Still Time to Join Us This Summer` still there.
- ChatGPT acting 10 (parent_admin 1, date_suspect 4, wrong_kid 3, newsletter_prose 1, adult 1).
- vs 7:12am Resend: Ireland vacation note and Delta Dublin flight gone (day ended, or the writer dropped parent travel); Hustle Spirit Cheer gone. First day kept.

### Frances — 6:11pm ET preview

- Subject: Coming up: Hamptons Flag Football Tournament Sun + 27 more
- 22 rows, Later only. No nanny / hiring (not in Thursday’s letter either).
- **Sacred Heart first day and PS 198 first day of school are gone.** Thursday Resend HTML had both. Tonight does not. No Hidden footer in the HTML.
- Conserved 1 event + 51 leftover to-dos. ChatGPT acting **59** (marketing 28, newsletter_prose 11, duplicate 7, date_suspect 4, stale 3, wrong_kid 2, …).
- Steve & Kate still in the blob (look-for=1), not a title.

## Challenge questions

1. Is Frances’s missing PS 198 first day a checker hide, a conserve miss, or the writer never putting it in tonight’s 2-day window? Thursday’s HTML had it. Tonight’s does not. There is no Hidden footer to recover from.
2. Should “First Day at Sacred Heart” match the keep-alive pattern, or is “at SchoolName” a different class?
3. The afternoon editor is a no-op on temperature **and** 2.0 forces apply=false. Is #222 supposed to edit 2.0 letters at all?
4. ChatGPT acting 59 on Frances with 28 marketing — did that delete real kid rows (the two first days), or only junk the parent never saw?
5. Jordan and Becky still have no one-thing / we-read line. Alix does. They are on the same allowlist. Same miss as Thursday. Why?
6. Betty’s duplicate health enrollment and “Still Time to Join Us This Summer” survived 10 ChatGPT actions. Wrong class, or acting didn’t include hide?
7. Becky’s internship-on-Millie survived 5 wrong_kid actions. Relabel blanked nothing we can see (still titled Congressman Himes…).
8. Alix’s first day folded under Pre-K transition — is that a win (one row) or a miss (the first-day title is no longer the headline)?

## Files

- `*_preview.html` — tonight’s disk copies (not Resend)
- `*_morning_resend.html` / `frances_thursday_resend.html` — what Gmail showed (Resend HTML)
- Tokens stripped from See-email links.

Live SHA `18730740`. Previews: Alix 5:34pm, Becky 5:42pm, Jordan 5:50pm, Betty 6:00pm, Frances 6:11pm ET. No send. No customer writes.
