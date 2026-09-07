# DailyNest onboarding and homepage design review

Date: September 6, 2026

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

## Revision log

September 6, 2026:

- Changed the new-child action from “Add child” to “Save child.” Editing still uses “Save changes.”
- Rewrote the welcome screen as customer-facing setup copy while keeping the time, partner, texting, and skip choices in place.
- Rewrote the Instagram return as a Gmail continuation flow with “Email me a link.” The private review note and submission confirmation state that no email is actually sent.
- Changed the welcome headline to “Make DailyNest work for you” because briefings can arrive at any time.
- Expanded delivery time to the full day in half-hour choices and preserved every selected option.
- Replaced the morning-specific completion promise with “Your preferences are saved.”
- Compressed the Instagram screen into one centered “Connect Gmail” card, removed the direct-to-family link, and placed the no-send simulation note below the card.
- Removed the redundant partner confirmation checkbox. The partner email field and main preference save action remain.
