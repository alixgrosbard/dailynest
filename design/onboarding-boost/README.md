# DailyNest onboarding and homepage design review

Date: September 9, 2026

This is a private, local design prototype for a proposed DailyNest homepage and signup flow. It lets reviewers inspect a complete example briefing before the payment step, while keeping school and grade details in the family setup.

## Run locally

From the repository worktree:

```sh
python3 design/onboarding-boost/serve.py
```

Then open [http://localhost:8765](http://localhost:8765). Use the dark review bar to open every route and state. The “Use sample family” button adds two fictional children so the family and connection screens can be reviewed without typing.

The server binds to localhost and serves only this prototype directory plus the existing `static/brand` assets. It does not serve the repository root.

## Draft boundaries

- All names, schools, messages, briefings, and sources are fictional sample data.
- Family drafts are stored only in browser session storage and are never transmitted.
- Gmail consent is a clearly labeled simulation. The prototype does not access an account or inbox.
- Preview generation is simulated. It does not scan, classify, or summarize email.
- Stripe is a boundary screen. No card, trial, payment, or subscription is created.
- Partner invitations, email-return links, delivery schedules, and text reminders do not send or save outside the browser session.
- Pricing and the September 15 offer date reproduce values observed for design review. Production must use current server data.
- This directory is isolated from the production application. Nothing here is deployed or wired to live services.

## Review routes

The selector covers the homepage, family form, Gmail boundary, building, slow, reconnect, quiet, failed, full sample preview, plan choice, checkout boundary, welcome settings, email return, and Instagram entry.

## Focused checks

The prototype keeps its state and validation rules in `logic.js`. Run the small dependency-free test file with:

```sh
node --test design/onboarding-boost/logic.test.js
```

These checks cover child draft completeness, same-school suggestions, welcome preference persistence, US phone format validation for text opt-in, Instagram continuation, and source-aware preview return routes. Browser review remains the main check for layout, focus, back navigation, and interactive flow behavior.

## Revision log

September 9, 2026 ET, intermediate screen removal (current direction):

- Alix clarified that the opened practice-email screen should be removed, not only its caption. The phone now moves from the full Gmail inbox to the filtered inbox and directly to the existing DailyNest briefing.
- Keep the two-line headline, realistic phone and inbox, Pause and Replay. Remove the practice-specific screen and spotlight; retain the public sample content and all nonhero changes. Instagram remains paused and this remains a draft.


September 9, 2026 ET, headline and practice-change story (opened-email screen later removed):

- Put “All the kid chaos.” and “One daily summary.” on separate complete lines, with responsive sizing.
- Keep the same phone and fictional mobile Gmail opening. Extend the loop to show a fictional Coach Mike email about practice moving from 9:00 AM to 11:00 AM, highlight the new time, then highlight the corresponding unchanged public-sample item.
- Add Replay beside Pause. Preserve the static reduced-motion digest, all nonhero content and the paused Instagram work. The demonstration uses fictional content and performs no account or provider action.


September 9, 2026 ET, mobile reference correction:

- Corrected the hero so the inbox and DailyNest briefing stay inside one stable phone.
- Recreated the opening scene as a fictional mobile Gmail inbox with seven flat, spacious rows, native search, Inbox controls, Compose button, and bottom navigation. Three ordinary fictional messages visibly collapse while four fictional family messages are selected before the unchanged public Sarah, Ethan, and Lily briefing crossfades into the same screen.
- This remains a local visual simulation. It does not connect to Gmail, read an inbox, generate a briefing, send email, or prove any live provider behavior. The attached visual reference informed only interface geometry; none of its sender, subject, preview, profile, or image content was copied.


September 9, 2026:

- Removed only the hero pricing line. The complete pricing section remains in place.
- Reworked the hero draft into a ten-second filtering sequence: a full-width fictional desktop Gmail inbox appeared first (this direction was subsequently rejected and is superseded by the mobile correction above), unrelated rows collapse away, four family messages remain as checked flat rows in Gmail's native pale blue, and the unchanged Sarah sample digest appears in the phone for the final hold.
- Kept the existing pause and play control, reduced-motion static digest, 9:41 status bar, and synchronized “Your inbox,” “The updates that matter,” and “Your DailyNest briefing” captions.
- Restyled the existing Lauren quote in normal bold Nunito without changing its text or attribution.
- Renamed the texting section “Beyond email” and “Capture from anywhere,” with direct copy explaining what parents can text into a briefing. The existing SMS examples remain unchanged.
- Changed the closing section to the same black field used by “What makes the cut,” with a coral button and light text.
- Replaced the earlier two-row cut section with three concrete included-content groups: schedule changes, forms and deadlines, and what to bring or know. This draft adds no exclusion rules or one-child rule.
- Tightened only the current homepage copy: removed the hero eyebrow, explained the daily briefing in concrete terms, simplified the delivery and Gmail helper lines, clarified all three “How it works” steps, and made the partner value direct.
- Kept this homepage work as a local design draft. The separate Instagram animation remains paused pending direction.
- Added `current-home.html` as a local, review-only snapshot based on the public homepage HTML saved at `/tmp/dailynest-current-home.html` after a successful `dailynest.io` fetch.
- Preserved the current public page layout, copy, sections, pricing display, trust content, and footer. Removed analytics, tracking pixels, inline scripts, event handlers, and all live signup destinations from the local snapshot.
- Pointed signup calls to the local onboarding prototype. Other internal site links open the public read-only page in a new tab, while the email link is visibly disabled in this draft.
- Replaced only the current hero phone scene with an eight-second loop: a clearly labeled fictional mobile Gmail inbox, highlighted messages for Ethan and Lily, then the existing Sarah sample digest for the long hold.
- Added a keyboard-accessible pause and play control. Reduced-motion preferences show the sample digest as a static frame.
- Added the approved two-row “What makes the cut” section after “How it works,” with “A date moved” and “A parent needs to act.” Removed the third child-detail row from the earlier homepage draft.
- Copied only `how-it-works.png`, `how-it-works.webp`, and `logo-new.svg` into `current-assets`. Existing brand images continue through the server’s approved brand path.
- Added a small local review bar linking the earlier onboarding homepage and the separate Instagram animation preview. No provider behavior, account connection, form submission, or deployment is included.

September 8, 2026:

- Replaced the homepage’s floating email slips and invented phone letter with a high-fidelity fictional Gmail inbox and a crisp upright phone showing the current public sample digest.
- Reused one public-sample renderer in the hero phone and the larger “From inbox to briefing” section so both presentations contain the same Sarah, Ethan, Lily, Pre-K, and changed-soccer content.
- Replaced the old invented lower demo with the fictional Gmail inbox beside the public sample and added a direct “Read the full sample” link to `https://dailynest.io/sample-digest`.
- Changed “See how it works” from a toy modal trigger to a normal link that scrolls to the genuine sample section.
- The digest markup is attributed in `app.js` to `templates/sample_digest.html`, checked against the public sample on September 8, 2026. Gmail chrome is a local visual recreation with fictional messages and no Google or inbox connection.

September 6, 2026:

- Changed the new-child action from “Add child” to “Save child.” Editing still uses “Save changes.”
- Rewrote the welcome screen as customer-facing setup copy while keeping the time, partner, texting, and skip choices in place.
- Rewrote the Instagram return as a Gmail continuation flow with “Email me a link.” The private review note and submission confirmation state that no email is actually sent.
- Changed the welcome headline to “Make DailyNest work for you” because briefings can arrive at any time.
- Expanded delivery time to the full day in half-hour choices and preserved every selected option.
- Replaced the morning-specific completion promise with “Your preferences are saved.”
- Compressed the Instagram screen into one centered “Connect Gmail” card, removed the direct-to-family link, and placed the no-send simulation note below the card.
- Removed the redundant partner confirmation checkbox. The partner email field and main preference save action remain.
- Fixed Family Continue so a valid child draft or edit is saved before moving on, while an empty sibling draft can proceed after at least one saved child.
- Added an explicit save, discard, or keep-editing choice before another child is edited or removed. Same-school suggestions now use only a saved enrolled child with a nonempty school.
- Split welcome form drafts from saved preferences. Delivery time, time zone, partner email, phone, and text opt-in now survive navigation and refresh, while “Skip for now” does not apply unsaved changes.
- Added all-day delivery times, an editable browser-detected time zone, truthful completion summaries, and a working “Edit preferences” path.
- Added basic US phone format validation when text reminders are selected. An unchecked number does not enable texting.
- Kept building, slow, quiet, and failed results distinct. Quiet and failed states do not create a personal preview, and plan and checkout return to the actual prior preview state.
- Made the Instagram handoff resumable through an explicit review-only example link. It continues to Gmail connection only after a valid family is saved.
- Closed open dialogs on route changes, limited main-content focus moves to route changes, and corrected flow progress labels.
- Added fictional sent dates and fixed calendar dates to every sample source so the September 8 example briefing is internally coherent.
- Broadened the Gmail connection copy to cover school, activities, camp, and other updates for children who are not currently in school.

## Production integration still required

This prototype does not test real Google OAuth or Gmail access, preview generation, secure email links, Stripe checkout, partner invitations, SMS consent or delivery, or scheduler and time-zone propagation. Those provider and production behaviors need separate implementation and acceptance testing before any live claim.
