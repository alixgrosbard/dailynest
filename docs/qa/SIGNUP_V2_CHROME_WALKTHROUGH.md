# SIGNUP_V2 live-site walkthrough (not yet run)

Founder asked for a full manual pass of the new signup flow (`SIGNUP_V2`,
turned on in Render 2026-09-03 11:03pm ET) before calling it done. This
checklist was written for that pass. As of 2026-09-06 it has not been run
against production, or if it was, the findings were never saved anywhere
(not this repo, not the Cursor Tasks card, not the Notion hub). Whoever
picks this up: run it for real against https://dailynest.io, save the
pass/fail + screenshots on the Cursor Tasks card, then flip that card to
"On the site."

A session's sandbox may have network egress to dailynest.io blocked
entirely (confirmed blocked for one session on 2026-09-06, via both
`curl` and WebFetch). Verify you can actually reach the live site with a
single test fetch before starting the full walk.

---

You are QA-testing the brand-new signup flow on https://dailynest.io. I am the founder and I want every link, every field, every screen checked. Take screenshots as you go. Do not guess: if something looks off, screenshot it and tell me exactly what you saw and what you expected. Use a fresh email address for the signup (make one up on a domain I control, or use an alias like myname+test1@gmail.com). Do NOT pay: stop at the card screen unless I say otherwise.

Do these in order and report on each one.

## PART A: Homepage
1. Open https://dailynest.io in a normal desktop window. The phone on the right should ANIMATE: an inbox at 6:58, junk emails fade, four kid emails light up with name pills, then it becomes the daily briefing (This week ahead, Sarah). Confirm it loops. Confirm the final briefing frame has a white background, not tan. Time one full loop with a stopwatch and tell me the seconds.
2. Shrink the window to phone width (about 390px) and confirm the same animation works and nothing overlaps.
3. Click "Get Started" at the top and "Start my 30-day free trial" lower down. Both must land on the kids screen.

## PART B: Kids screen (Step 1 of 3)
4. Headline must read "Help us sort through the inbox noise." Fields: Your kid's first name, School, Grade, then a collapsed line "Optional: nickname, camp or program". Nothing should be pre-filled.
5. Type only a first name and press Continue. It must accept it (school and grade are optional).
6. Go back, add a second kid with a school. Under the School box for the next kid, you should see "Same school as [name]? Use [school]" as a tap-to-fill link, and the box itself should be EMPTY until you tap it. Tap it and confirm it fills.
7. Try "+ Add another kid" with everything blank: it should refuse politely, not crash.
8. Open "Optional: nickname, camp or program", fill both, save the kid, and confirm the saved row shows the kid's name.
9. Press Continue. The line under it says "Next: connect the inbox where school mail lands. Read-only." Confirm you land on the Connect Gmail screen.

## PART C: Connect Gmail (Step 2 of 3)
10. Headline: "Now let's find your kids' emails." The animated inbox-to-briefing card must be moving. Three tiles: Read-only, Google verified, Revoke anytime. Button says "Connect Gmail". Your kids are listed above with an Edit link that goes back to the kids screen.
11. Check the small links: "Start without Gmail" (should go to an email screen), Privacy Policy, FAQ, About, and the hi@dailynest.io mail link. None may 404.
12. Click Connect Gmail and go through Google with the test account. Confirm Google only asks for read-only Gmail (no calendar, no send).

## PART D: Last step (Step 3 of 3)
13. After Google you should land directly on "Almost there. Pick your plan." (there must NOT be a separate schedule screen).
14. The card shows Kids (your names), "Every day at" a time between 6:30 and 7:30 AM with your timezone, and "Who else gets it: Just you". Tap Change: you should get 6:30 / 7:00 / 7:30 chips, a custom time box, and a timezone dropdown. Pick 7:30 and Pacific, tap Done, confirm the card updates.
15. Tap Edit next to Kids and confirm it goes back to the kids screen and returns.
16. Toggle Annual and Monthly: the price must change ($9.99/mo annual, $14/mo monthly during the back-to-school price). Confirm the "Start my free trial" button is always visible while you scroll (it is pinned to the bottom).
17. Press "Start my free trial". Tell me exactly where you land: the card screen, or a "no card needed" welcome. STOP before entering a card.

## PART E: Welcome (if you reach it without a card)
18. Page says "You're all set" and shows YOUR real kids, YOUR chosen time and timezone, "Just you" for recipients. It must not show any made-up briefing rows.
19. The texting section: enter a phone number and confirm it accepts, or tap "Not now" and confirm you land on the dashboard.
20. On the dashboard, confirm the kids you typed are there with the school and grade you entered, and the time is what you picked.

## PART F: Instagram path (use Chrome DevTools device mode with an Instagram user agent, or just open the links on your phone from an Instagram DM to yourself)
21. Open https://dailynest.io from inside Instagram. Tap Start. You must see ONE screen: the animated inbox-to-briefing card, "Every kid email. One daily briefing.", an email box, and "Send me the link". No kids form, no mention of Instagram.
22. Enter a fresh email and send. You must land on "Check your email." with the address shown and a "Send it again" button. Confirm "Send it again" works once and then politely refuses a second time within a minute.
23. Open the email. Subject "One tap and your briefings start". Tap "Connect Gmail". It must open in Safari (or the real browser), show "Let's connect your Gmail" with the email you typed, and a "Continue with Google" button.
24. After Google, you must land on the kids screen (same as Part B), then Continue goes to "Almost there. Pick your plan.", then the same as Parts D and E.

## PART G: Things that must NOT happen
25. Nowhere should you see "Instagram" or "Facebook" in copy unless you are inside those apps.
26. No screen should show placeholder or fake data as if it were mine.
27. Refresh every screen once mid-flow and confirm you are not logged out or sent back to the start.
28. Use the browser Back button on each screen and confirm nothing breaks.

At the end give me: a numbered pass/fail for every step above, the screenshots, and a short list of anything that felt slow, confusing, or broken.
