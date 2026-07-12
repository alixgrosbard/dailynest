# Design Refresh Brief — the "new DailyNest" variant (2026-07-11)

You are the execution session for the digest design refresh. It ships as the
`variant=new` A/B render (machinery already exists in /admin/send-digest and
digest_sender's `_render_variant`) so the founder previews side by side in her
own inbox; NOTHING flips fleet until she says go. Read CLAUDE.md and obey it:
no push 6:30-8:30 am/pm ET, tests for everything, Notion log per push, brand
tokens only (static/brand/BRAND.md is law), no em-dashes or emoji in customer
copy, text glyphs (U+2713) allowed where specified.

This brief synthesizes a three-expert panel (brand-aware design audit of the
live renderer, fresh-eyes principal product designer, UX writer). Line numbers
reference digest_sender.py as of commit 2a5e98a and will drift; treat them as
starting points.

## The organizing idea

The day's schedule is NARRATIVE (Fraunces, air, occasion). The standing to-do
list is LEDGER (Nunito, density, counts, receipts). Every change below serves
that split. The refresh debuts together with the TODO_SURFACE launch (see
TODO_CLEANUP_BRIEF.md — coordinate on the "Did it" button, which that brief
wires and this brief styles).

## V1 SCOPE — the variant build

1. "DID IT" BUTTON (keystone). First element in the to-do row affordance area.
   Blue-soft tinted pill per BRAND (NOT solid blue — twelve solid pills read
   like marketing; NOT coral ghost — CTAs are blue by brand law):
   `display:inline-block;background:#DCE7FB;color:#3565C7;font-family:Nunito;
   font-size:14px;font-weight:800;line-height:20px;padding:12px 22px;
   border-radius:100px;` -> 44px touch target. Label: "Did it" + U+2713 text
   glyph (`&#10003;`), never emoji. (The writer argued for "Done"; founder
   picks at preview — both are one-string swaps. Default the variant to
   "Did it &#10003;".) Insert at ~9653; bump affordance wrapper margin-top
   10->12px. Tap target: the existing /done/<id> route; landing page gets the
   moment: cream bg, Fraunces 24px "Done.", Nunito 14px "One less thing. It
   won't show up tomorrow.", text-dim 13px "4 still open, they'll be in
   tomorrow's digest.", and a quiet 12px "Wait, undo that" link (mis-taps at
   7am are guaranteed). Done tap must log the LUP positive engagement signal
   (see cleanup brief item 4).

2. ROW LINKS QUIETED. Survivors: `+ Calendar · Hide · See email`, ALL one mute
   tier (`font-size:11px;font-weight:600;color:#8a8a94`). Drop the tier_gap
   spacer. "Dismiss" -> "Hide" label everywhere customer-visible (row builders
   ~9583, ~10356, subline affordance builders ~9310/~9358; also sweep
   dashboard + confirmation pages). Label only; dismissed_at plumbing and LUP
   semantics unchanged. CUTTING "Edit" + the "Who's got it" chip from rows is
   a QUEUED founder decision (July 6 memo) — build the variant WITHOUT them
   (that's the proposal), but the prod variant keeps them, so the side-by-side
   preview IS the decision surface. Net bytes: negative (two nested signed
   URLs ~450B/row removed vs ~430B button added).

3. THE STANDING LIST LOOKS LIKE A LEDGER, NOT A DAY.
   - Section name: "ON YOUR LIST" (writer's call: "Ongoing" reads as
     background noise at 7am; this answers why an undated item is there, and
     the system coheres: button "Did it", collapse state "Off your list",
     recap "you cleared N"). Eyebrow carries the count: "ON YOUR LIST · 5
     open" (count blue 700); when yesterday's count was higher append
     "· 2 fewer than yesterday" in text-dim (yesterday's count from
     digest_history).
   - Row titles in this section: Nunito 600 15px (NOT Fraunces), padding
     12px top/bottom. Suppress the per-row "Ongoing" date eyebrow (the same
     `_v2_active_section_label` suppression Tomorrow uses ~17881) — the word
     currently appears 13 times per screen. ~2.2KB back.
   - Band it: wrap the section's rows table in the brand section-band
     `background:#F8F0E6;border-radius:14px;padding:6px 20px;` with row
     hairlines switched to `1px solid #FDF8F3` so they read as gaps in the
     band. Tinted panel = standing list, no explanation needed.
   - Priority cue: reuse the EXISTING category pill system (a MEDICAL row
     earns its `#FBE6E1/#C0392B` pill per BRAND table) inside this section.
     No new chrome, no urgency colors on titles, no rank numbers ever.
   - Age as provenance, not guilt: rows older than 5 days get an 11px
     text-mute suffix "from last Tuesday's email". Never "sitting for 9 days".

4. FRAUNCES DISCIPLINE. Row titles (action ~9658, event ~10439) go
   Fraunces 17px -> Nunito 700 16px `#1a1a1f` line-height 1.45; narrative
   paragraph (~14719) -> Nunito 15px/500 `#4A4A52`. Fraunces survives ONLY in
   the hero h1 and the footer italic sign-off (the sole italic moment — the
   hero closer slot was retired May 9, keep it singular). Kid pill
   vertical-align 1px -> 2px against the new Nunito titles.

5. SECTIONS: TODAY / TOMORROW / LATER / ON YOUR LIST. Merge This Week +
   Looking Ahead into one date-sorted "Later" (assembly ~17899 + ~17930,
   one eyebrow, one overflow link). Per-row date eyebrows already carry
   chronology.

6. QUANTIFY THE SILENCE (the renewal argument). Under the hero on
   empty/quiet states, one Nunito 13px text-dim line with the REAL number
   from the scan log: "We read 11 school emails since yesterday. Nothing
   needs you." Truly-zero days: "Nothing new since yesterday. Enjoy it."
   Quiet days are when a $240/yr product most looks like it did nothing;
   this line is the proof of work.

7. FOOTER REWRITE (rows lose Edit, so the footer can't teach it):
     "Hide anything that isn't yours. See something wrong? Just reply and
     tell us."
     Fraunces italic (unchanged treatment): "We'll learn from it."
   The Hide sentence is the learning loop's only companion copy — never put
   "this trains the system" next to the button itself.

8. HIDDEN-ITEMS FOOTER, NAMED. "We hid 1 item we didn't think belonged.
   Take a look ->" becomes, when the hide-reason/sender supports it:
   "Left out: a promo from the karate studio. Take a look ->" (sender or
   category, whichever is available; fall back to the count form). "Review"
   is banned (last corporate verb in the set).

9. MICROCOPY SWEEP (writer's full pass — exact strings):
   - Hero headlines get consistent periods: "Clear until Thursday." /
     "Clear this week."
   - Terminology: "to-do" everywhere a parent sees it (never "task").
   - Overflow link stays: "+3 more on your family timeline".
   - Weekly recap (Saturday): "You cleared 6 to-dos this week." No praise
     copy; the number is the praise.
   - No glyphs in labels except the Did-it U+2713. No dashes anywhere.

10. CRAFT NITS.
    - Hanging indent: pill in its own fixed-width table cell, title in the
      adjacent cell, vertical-align top — wrapped titles leave a clean left
      rag. Table cells, so Outlook behaves.
    - Cool-gray cleanup: `#8E8E93`/`#AEAEB2`/`#3A3A3C` (undated block
      ~4988-5003) -> `#8A8A94`/`#8A8A94`/`#2A2A33`; `#6b6b73`/`#5a5a64`
      subtitles -> `#4A4A52`; hardcoded `#C9C2B5` separator dots -> `#8A8A94`.
    - Spacing: divider (~18526) margin 36px -> 28px top; Ongoing eyebrow
      bottom margin 14 -> 10px where it precedes the band.

## V1.5 — fast follows (build after the variant is approved, same flags)

- THREE-MORNING COMPLETION LOOP: the morning after a Did-it tap, render the
  item once more at the top of ON YOUR LIST: strikethrough, text-mute, coral
  U+2713, "done yesterday", no links; gone the day after. Tap today,
  strikethrough tomorrow, lower count the day after — the only way a static
  medium delivers progress.
- AUTO-CLEAR RECEIPT (pairs with the cleanup brief's auto-clear build):
  cream-deep receipt card at the top of the section: "Handled: camp balance.
  We saw PayPal's receipt Tuesday." + mandatory 10px undo link "Not actually
  done? Put it back." Naming the confirming email is what makes it assistant,
  not surveillance. One false positive without undo costs the feature.
  Auto-clear line elsewhere: "Looks like you handled this, so we took it off
  your list."
- ROTATING SIGN-OFF: keep Fraunces italic, rotate on day-of-week + yesterday's
  behavior (Friday "That's the week."; after a done-tap "Nice work on the
  permission slip."). Five lines keyed to real state beats one line of
  wallpaper.

## Verification bar
- Build behind `variant='new'` only; prod render byte-identical until flip.
- Net byte delta of items 1+2+3 must be <= 0 (verify against the ~102KB Gmail
  clip on a heavy account, e.g. sarahbober).
- Check the Did-it pill wraps cleanly at 375px with a long title.
- Founder preview: side-by-side `variant=new` vs `prod` sends of at least
  3 real accounts (zrousou small list, meg.murphy07 rich list, sarahbober
  heavy) to her inbox. Her explicit go flips the variant default; the same
  moment flips TODO_SURFACE=1 + JUDGE_ACTIONABLE_FLOOR=1.
- Outlook degradation check on the button + band (bordered link + table bg
  are acceptable).

## FOUNDER DECISIONS — MADE 2026-07-11 evening (mockup review). Build these:
1. Direction: OPTION A "calm ledger" (Nunito rows, #F8F0E6 band, blue-soft
   pill). Option B (Fraunces rows, coral rule) is dead.
2. Button label: "Did it" + U+2713. Founder-approved.
3. Button size: SMALLER than the panel spec — padding 8px 16px, font 12.5px,
   still >=40px effective touch target via line-height. Placement: bottom
   line of the row, pill LEFT, quiet links (Hide · See email) RIGHT on the
   same line (table cells). Single-column 560px on all clients — no
   responsive repositioning.
4. Edit + "Who's got it" chip: CUT from rows. Confirmed.
5. Section name: "On your list". Confirmed.
6. "Dismiss" -> "Hide": confirmed, sweep all customer surfaces.

## Part 2 — THE NEW HOME (settings-first, replaces the dashboard)
Founder direction 2026-07-11: "the dashboard is useless, forget it. Settings
must be easy to navigate from a phone (that's where moms use this). The PDF
uploader stays central." Approved mock: dn_refresh_mockups.html third screen.
- Layout: greeting ("Morning, Alix." Fraunces + blue italic name) + "Your
  digest arrives at 7:00 AM" subline; then card stack, thumb-first.
  FOUNDER AMENDMENT 2026-07-12: the PDF uploader is NOT the hero — "it just
  needs to be obviously findable." The kid cards lead; the uploader is a
  compact, clearly visible card directly after the family section (white card,
  blue-tinted upload icon + "Upload a school schedule" title + "PDF or photo.
  We'll pull every date out for you." subline, full-width tap target). Not
  buried in a submenu, not a chevron row — a real card you can't miss while
  scrolling, just not the loudest thing on the page.
  1. YOUR FAMILY: NOT chips — full-width kid CARDS (founder correction
     2026-07-11: "it's not obvious that's where you go to put camp and school
     information," and that data is the most important thing to keep current;
     schools change, camps aren't known until late spring). Each card shows
     the data itself so the edit path is visible:
       Jack · 3rd grade
       Riverside School · Camp: Ramapo
       [Update school or camp]   <- explicit text affordance, not just a chevron
     A missing field renders as its own call to action in coral-soft:
     "No camp yet — add it when you know". Tap anywhere on the card ->
     kid edit page (name, grade, school, class, keywords, camp).
     "+ Add a kid" stays as a final row.
     SEASONAL FRESHNESS NUDGE (same card, time-triggered): mid-Aug to
     mid-Sep the card leads with "New school year — still Riverside?"
     [Yes / Update]; Apr-May it leads with "Summer plans set? Add a camp."
     One-tap confirm writes a freshness timestamp so the nudge stops.
  2. UPLOAD CARD (compact, per the amendment above).
  3. YOUR DIGEST: rows with chevrons — "Arrives at · 7:00 AM", "Who gets
     it · You + Ben", "What we watch for · 5 categories", "Text
     reminders · Off" (SMS opt-in row; wire to the existing settings opt-in
     card, lights up when Twilio verification clears).
  4. DAILYNEST & YOU: "What we've learned", "Your family timeline", "Add
     another inbox", "Billing".
- Closing line: "Everything else happens in your inbox, where it belongs."
- Implementation: this is the /dashboard route's new render (keep the route,
  swap the template) — do NOT delete dashboard_v3.html (rollback artifact
  convention). Mobile-first CSS, 720px reading column on desktop.
- The old dashboard's on-deck/recent-days content is NOT carried over; the
  family timeline link covers history.
