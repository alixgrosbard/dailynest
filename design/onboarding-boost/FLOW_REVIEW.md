# Signup draft flow review

Date: September 6, 2026 (ET).

Single project record: [DailyNest signup project](https://www.notion.so/3d34f2f99ec5813f9c27e5268fcc5682). This file holds reproducible review evidence for the draft PR, not production signoff.

## Review boundaries

The prototype uses fictional data and simulated Gmail, email and Stripe boundaries. Browser checks cannot prove provider delivery, authentication, billing, scheduling or source accuracy. Real integration still needs the acceptance tests in the preview integration audit. The selected screens must inherit the current site's shared styling when integrated; a standalone stylesheet is not proof of deployed visual parity.

## Baseline defects reproduced before fixes

- Edit a saved child's name, then choose Continue to Gmail. The summary shows the original name because Continue bypasses the pending form.
- Change delivery time and select text reminders, then refresh. The form resets both choices because draft settings are only captured on submission.
- Select text reminders with a blank phone, then Save my preferences. The form completes because opt-in is not read or validated.
- Skip a slow preview and continue to plan. Plan says the parent saw the complete example and offers a return link that creates a completed sample rather than restoring the slow state.
- Source review also found missing settings edit-after-save, contradictory quiet-state buttons, and an Instagram demonstration without an inspectable email-return step.

## Required regression coverage

- Family: empty/partial validation, first-child Continue, siblings, same-school reuse, enrolled/not-enrolled state, edit/cancel/remove, pending changes, refresh and browser Back.
- Gmail: explicit simulation, cancel, approval, failed connection, reconnect, saved-family continuity.
- Preview: building/slow/quiet/failed are distinct; sample sources remain labeled; no fabricated completion; plan back/cancel restores the prior state.
- Billing: annual/monthly continuity across plan, checkout, cancel/back and refresh; no charge or subscription from the draft.
- Welcome: all-day time selection, optional partner, text opt-in validation and persistence, blank fields, saved-versus-draft settings, skip, edit after completion.
- Instagram: compact page with exact approved copy; invalid email; no-send confirmation; simulated return preserves family and resumes the correct step.
- Accessibility/layout: keyboard focus, dialogs and Escape, readable phone layout, no clipped controls, no stale-tab copy after reload.

## Final results

Completed September 6, 2026, 11:59 PM ET. Three review passes: independent source review, principal browser regression, and final focused tests plus phone/typography checks. These are draft results, not production approval.

Principal browser checks passed:

- A pending saved-child rename is applied by Continue and appears on the Gmail summary. Browser Back preserves it.
- A partially entered sibling remains on the form with school/grade errors. Reusing the existing school and saving adds the correct child.
- Switching Edit or Remove while another draft is unfinished opens an explicit save/discard/keep-editing choice. Explicit discard removes only the chosen child.
- Google simulation Cancel returns to the connection page. Retry/reconnect returns to building. Browser Back closes source dialogs; keyboard Shift+Tab wraps within the Google dialog and Escape returns focus to its trigger.
- Welcome draft time, timezone, partner email, phone and opt-in survive reload. Blank and invalid opted-in phone values remain on the form with an error. Saved summaries reflect the selected evening time, zone, recipient and text preference. Edit works after completion; Skip preserves previously saved settings; clearing optional selections leaves them off.
- Slow preview to plan no longer claims completion. Monthly checkout retains its price after refresh and its return link restores the slow state. Quiet has distinct sample/continue/check-connection choices. Failed connection has a retry route. Sample sources show explicit fictional dates.
- Instagram rejects an invalid email, shows an explicit no-send confirmation and retains it after refresh. The example link resumes at Gmail with a valid saved family and at Family for a fresh signup.
- Fresh phone journey: Instagram to Family, empty validation, first child outside school, Continue auto-save, Gmail simulation, building, sample, annual plan, checkout cancellation/back preserving cadence, successful-checkout simulation, and optional settings.
- Every review route rendered at 390px without horizontal document overflow; no visible form/link/button control exceeded the viewport. Screenshots of Family, Instagram and Welcome were inspected. This is browser emulation, not a real-device certification.
- Computed desktop titles on Family, Gmail, Plan, Welcome and Instagram use Fraunces at 30px with 17px primary buttons, matching the inspected signup V2 scale. Full deployed visual integration remains pending.
- Local server returned expected prototype/brand assets and denied parent-directory requests; response policy blocks connections, frames and form submissions.
- All 7 focused native Node tests passed, covering child draft validity, sibling school selection, SMS validation/opt-in, welcome normalization, email resumption and allowed preview return states. JavaScript syntax and diff whitespace checks passed.

No real Gmail connection, preview generation, email/SMS delivery, Stripe checkout, trial clock, household scheduling or authenticated current-site journey was exercised. Those remain required before live integration, along with normal release checks and Alix's explicit deployment approval.

## Integration checks for the selected pages

Inspected against base checkout `434055ea`; these are source findings, not live provider results.

- Current `onboard_plan` saves time and timezone, synchronizes household schedule, registers scheduling and invokes the first-digest helper before checkout. Removing the time control from that page requires an explicit default and a correct post-signup update, not just hiding a field.
- Current `welcome` is a GET page. It does not save the proposed combined settings form. Saving and skipping must be wired deliberately, with timezone shown accurately and confirmation copy based on the actual saved next delivery.
- `settings_digest` is not a safe blind target for a smaller form: omitted `saturday_recap_enabled` becomes off and omitted frequency becomes daily. A welcome save must preserve unrelated preferences, sync the household schedule and refresh the scheduled job exactly once.
- Recipient addition must preserve the existing self-recipient, duplicate and prior-opt-out checks. Do not treat the visible 'Invite a partner' field as interchangeable with the separate household-pairing/billing operation.
- Moving settings after signup must keep both card-required and card-free completion paths, failed/cancelled checkout, existing/returning users and Instagram resumption correct. Do not start a trial or send an invite from a design-preview route.
- Exact source references: `web_server.py:5485` plan finalization, `:5725` welcome, `:7322` digest settings, `:8450` recipient settings, and the separate `/household/invite` route after recipient settings.


## Homepage imagery revision verified September 9, 2026 ET

Requested September 8 ET: keep the homepage direction and replace the illustrative graphics with recognizable Gmail, realistic phone hardware, and the existing public sample digest.

- Principal visually reviewed the revised desktop hero and lower Gmail/sample comparison, plus the phone at 390px. The signup CTA remains visible in the first 1280x720 screen; the phone no longer hides every inbox subject.
- At 390px and 320px there is no horizontal document overflow or clipped main link, button, Gmail frame or phone. The mobile figure caption is below the phone hardware.
- The large sample's content matches the existing public `/sample-digest` text after normalizing markup whitespace and straight/curly apostrophes. Both homepage samples use the same renderer and the existing brand logo. This is a public example, not a delivered customer's digest.
- Gmail is a visual reconstruction with labeled fictional messages. Its decorative controls, and the sample's Calendar/Hide/See email labels, do not perform account actions.
- The homepage signup CTA reaches Family details; browser Back returns to the homepage. See how it works scrolls to the revised sample section; Read the full sample targets the existing public sample URL in a new tab.
- All brand images loaded. Principal ran the existing seven native helper tests successfully; final syntax and whitespace checks passed. Production templates, onboarding state logic, server/CSP and external providers were not changed.

These checks cover the draft visual revision. The PR remains draft; no merge, deployment or live flag changes were authorized or performed.

## Current homepage and Instagram revision, September 9, 2026 ET

The current public homepage is now the base for the proposed homepage work. The earlier full homepage redesign remains available for comparison and is superseded as the implementation direction. Review `current-home.html` for the current direction.

- Principal inspected the Gmail and public-sample phases on desktop. The hero repeats every eight seconds, reaches the digest within the first half of the loop, and holds it before resetting. Pause and play update both animation state and the accessible control state. Both phone phases keep the same 9:41 time and status icons.
- Principal checked 390px and 320px layouts: no horizontal document overflow and all images loaded. The two approved “What makes the cut” examples fit at the narrow width. The current page's static “Do nothing. Miss nothing.” image is preserved.
- Mobile menu opens and closes. Monthly and annual display controls switch locally. “Try it free” opens the existing local Family details draft with “Save child.” This checks navigation, not billing prices or checkout integration.
- Source review confirms one local script, no forms, no inline event handlers, and local signup destinations. Public informational links remain available in separate tabs. Reduced-motion CSS shows a static digest; a real operating-system reduced-motion setting was not exercised.
- Principal reran all seven existing helper tests successfully. Homepage changes do not modify the previously reviewed onboarding state logic. No production templates, provider connections, live flags, account creation, payment or posting were exercised.
- The Instagram draft is a separate 4:5 feed animation. Principal reviewed the browser presentation and opening, transition and final-hold export frames. Corrected the export's screen-corner clipping and unsupported status glyphs, then reviewed the new final hold. The final MP4 decodes all 300 frames without error: 1080 by 1350, 30 fps, ten seconds, H.264/yuv420p and no audio. These are local export checks; no Instagram upload or platform transcoding was tested.

Broader homepage recommendations are recorded separately on the canonical Notion project as proposals. They include clearer email-to-briefing examples, a higher shared-parent benefit, parent proof near the demo, shorter security copy, clearer pricing wording and separate explanations of the two texting uses. They are not implemented by this revision.

## Homepage copy pass, September 9, 2026 ET

Alix requested more direct homepage copy and removal of “Stop being the only one who remembers.” Removed that eyebrow, replaced the lead with the concrete email-to-briefing description, shortened the delivery/Gmail helper lines and setup steps, and clarified adding a partner. The existing main headline, pricing, security, testimonials and two approved examples are preserved.

Principal reviewed the exact text diff and desktop/390px browser presentation, including the setup steps. The removed eyebrow is absent; new text wraps without horizontal document overflow at 390px. No behavior, CSS, JavaScript or provider changes were made, so no new tests or provider checks were needed. Whitespace check passed.

The earlier animation drafts remain visually unapproved. The live hero's larger transition remains the reference for a future revision; Instagram animation work is paused. This copy pass does not approve, revise or publish either animation. No merge or deployment.

## Homepage content and contrast refinement, September 9, 2026 ET

- Removed the offer sentence from the top hero only. The pricing section remains intact.
- Preserved Lauren's quote and attribution exactly, with larger upright Nunito text. Principal verified normal font style and the desktop presentation at 24px.
- Replaced the abstract inclusion examples with events and schedule changes; forms, fees and deadlines; and what to bring and know. Concrete examples include camp dates, pickup changes, permission slips, payments, packing lists, and updates from teachers and coaches.
- Promoted “Capture from anywhere” to the texting headline and clarified texting details into the next briefing. Existing SMS examples are unchanged.
- Changed the closing banner to the same near-black color as the inclusion section, with cream text and a coral button. Principal verified matching computed backgrounds and reviewed the banner and texting section visually.

The intermediate mobile inbox with rounded selected-email cards was rejected during review because it did not look like Gmail. The subsequent desktop Gmail direction was also rejected: Alix supplied a mobile Gmail reference and explicitly required the inbox to remain inside the phone. Instagram motion remains paused.

## Desktop Gmail revision verified September 9, 2026 ET

Historical technical checks only. This visual direction was rejected by Alix and is superseded by the mobile Gmail correction below.

- Principal reviewed a standalone desktop Gmail recreation with normal rows, sidebar, toolbar, SVG icons, checkboxes and stars. It uses labeled fictional messages. The inbox is no longer inside phone hardware; the phone appears for the DailyNest briefing phase.
- The ten-second loop has a distinct middle stage. At the inspected middle frame the four unrelated rows had zero height and opacity, all four relevant rows remained flat and pale blue with checked boxes, Gmail opacity was one, and phone opacity was zero. The later frame showed the phone at full opacity and Gmail hidden. The public sample's text is unchanged.
- Pause froze the pane, phone and every email-row animation; play resumed them. Computed duration is ten seconds with infinite repetition. Reduced-motion CSS provides a static phone; the operating-system setting was not exercised.
- Desktop and 390px screenshots were inspected. Fixed two mobile bounds issues before completion: the pane now contains the last email, and the phone no longer overlaps the pause control. Both conditions passed the final browser check. At 320px the Gmail pane stayed inside the viewport, the document had no horizontal overflow, and all three inclusion examples wrapped correctly.
- All images loaded during mobile review. The first quote uses upright 20px type on mobile. The black closing button still reaches the local Family details draft. HTML text comparison preserved Lauren's words and attribution and the public sample body. No forms or provider actions were added.

This is a new visual draft for Alix to assess, not a statement of visual approval or production readiness. No onboarding logic, billing configuration, security claims, Instagram animation, live flags, merge or deployment changed.


## Mobile Gmail reference correction verified September 9, 2026 ET

Alix explicitly required the inbox to stay inside the phone and supplied a mobile Gmail screenshot as a layout reference. The screenshot and its personal/message contents were not copied into this draft. The desktop inbox direction is superseded.

- Principal visually inspected the full mobile Gmail inbox, held selection, and final briefing on desktop. The same 280 by 576 phone remained visible throughout. The three ordinary rows collapsed to zero height; four relevant rows remained flat and selected. Sender initials disappeared when checks appeared. Inbox and digest opacity were inverse in the inspected middle and final frames.
- Mobile Gmail uses the reference's search pill, circular sender initials, three-line rows, small timestamps and outline stars, floating Compose button and bottom navigation. Seven fictional messages fit without Compose covering the last row; the inspected full-inbox gap was 9px.
- Principal inspected the phone and quote at 390px and verified document and phone bounds at 320px. No horizontal overflow; the phone stayed above the pause control and all images loaded. The dark closing and inclusion sections still have matching backgrounds.
- Pause set every animated hero element to paused and play resumed the inbox animation. CSS retains a ten-second infinite loop and a static digest for reduced motion. The operating-system reduced-motion preference was not exercised.
- Exact markup comparison against the preceding commit confirmed the public sample, homepage lead and all nonhero HTML were unchanged. Reference message names are absent. JavaScript syntax and whitespace checks passed; no behavior helpers changed, so their earlier tests were not rerun for this visual correction.

This is a reconstructed sample inbox, not an actual screenshot or connected Gmail account. Await Alix's visual assessment. PR remains draft; Instagram animation remains paused. No merge, deployment, flag changes or provider actions were performed.


## Two-line headline and practice-change story verified September 9, 2026 ET

Alix requested the two headline phrases on separate lines and a stronger animation, referencing [Peggy](https://www.peggyapp.com/). Principal inspected Peggy's public demonstration as a composition reference; no competitor assets or copy were copied. The new draft shows a specific changed time traveling conceptually from a fictional source email into the existing briefing.

- Principal visually reviewed the two-line headline at desktop and 390px; measured both child blocks as exactly one line at 390px and 320px, with no text or document horizontal overflow.
- Reviewed full inbox, filtered inbox, opened practice-change email and final briefing. The same phone remained fully visible throughout. The opened email shows 11:00 AM instead of 9:00 AM with an animated coral marker; the existing soccer item receives a matching temporary highlight. The public sample body is unchanged apart from a presentation class.
- At the filtered phase all three ordinary rows had zero height. The opened-email phase had email opacity one and inbox/digest opacity zero; the final phase had the inverse stage visibility. The loop is twelve seconds. Principal visually inspected the opened email and highlighted sample on mobile, with all images loaded.
- Pause froze every animated hero element. Replay from the paused filtered stage cleared pause, reset every ordinary row to its full height and returned to the full inbox with animation running. The accessible pause state also reset. Reduced-motion CSS shows only the static digest and hides both controls; OS preference behavior was not exercised.
- Exact comparison confirmed all nonhero HTML unchanged. JavaScript syntax and whitespace checks passed. The existing signup logic was not changed or retested; these are local visual/interaction checks, not Gmail, email, Stripe or SMS integration evidence.

Await Alix's visual assessment. PR remains draft, Instagram remains paused, and no merge, deployment, flags or provider actions occurred.


## Opened-email screen removed, September 9, 2026 ET

Alix clarified that the intermediate practice-email screen should be removed entirely. Removed its markup, styles, timing and practice-specific spotlight. The phone now shows the full fictional Gmail inbox, holds the filtered family messages, and transitions directly to the unchanged public DailyNest briefing. The two-line headline and Pause/Replay remain.

Principal verified in the browser that the removed screen is absent. During the filtered hold the ordinary rows had zero height, inbox opacity was one and digest opacity zero. The later frame showed the inverse, with the same phone fully visible throughout. Replay returned to the full inbox without pause. The synchronized loop is ten seconds. Exact comparison preserved all nonhero HTML and the public sample apart from removing the presentation class. Whitespace checks passed. Reduced-motion CSS retains the static digest; the OS preference was not exercised. No provider behavior or signup logic changed.

PR remains draft and awaits Alix's visual assessment. No merge or deployment; Instagram remains paused.
