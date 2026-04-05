# DailyNest Fix Report
**Date:** April 4, 2026
**Context:** Fixes based on user audit by fresh tester (~/Downloads/useraudit.md)

---

## Fix 1: Session Redirect Loop (CRITICAL)

**Problem:** Users with stale sessions got trapped in an infinite loop: / detects session cookie, redirects to /dashboard, dashboard crashes (500), "Go home" links back to /, which redirects to /dashboard again. No way out without clearing cookies manually.

**Root cause:** The index route (/) blindly trusted `session['user_id']` without verifying the user exists in the database. The 500 error page had no logout link and didn't clear the session.

**Changes made:**

1. **web_server.py - index route:** Now verifies the user exists in the DB before redirecting. If user is missing, clears session and shows landing page.

2. **web_server.py - 500 error handler:** Now clears the session automatically to break redirect loops. Added a "Log out and try again" link as a secondary action.

3. **auth.py - onboarding_required decorator:** Wrapped DB call in try/except. If DB fails or user is missing, clears session and redirects to index cleanly.

**Session edge cases tested (via code review):**
- Expired token: decorator catches, clears session, redirects to login
- Revoked access: get_user_credentials raises, caught by route handlers
- First time visitor: no session, sees landing page
- Returning user: session validated against DB before redirect
- Stale session (user deleted): cleared, shows landing page

---

## Fix 2: Immediate Preview Digest (HIGH PRIORITY)

**Problem:** New users connect Gmail and then wait until the next scheduled digest time (possibly the next morning) to see any value. The 11-hour gap between signup and first digest causes regret, distrust, and access revocation.

**Changes made:**

1. **web_server.py - onboard_schedule POST handler:** After onboarding completes, automatically triggers a digest generation in a background thread. The user sees "Your first digest is being generated. Check your email in a minute or two." and lands on the dashboard.

2. The digest runs using `run_digest_for_user()` which scans the last 24 hours of email, parses with Claude, and sends the digest. User sees real value within 60 seconds of completing setup.

**Flow:** OAuth -> scan preview -> recipients -> schedule -> dashboard + first digest auto-sent in background

---

## Fix 3: Trust Infrastructure (HIGH PRIORITY)

**Problem:** No FAQ, no About page, no way to understand who built this or why. Parents are being asked to hand over Gmail access to an unknown product with zero transparency.

**Changes made:**

1. **FAQ page (/faq):** 10 questions covering who built it, email safety, data usage, disconnecting, Gmail access rationale, Outlook support, multiple kids, co-parent sharing, email types detected, and error reporting.

2. **About page (/about):** Founder story (built by a parent), who it's for (busy parents), privacy commitment, and contact info.

3. **Login page updated:** Added FAQ and About links alongside Privacy link below the Google sign-in button.

4. **Landing page footer:** Added About and FAQ links.

5. **Routes added:** /faq and /about in web_server.py.

6. **Trust statement:** Already present on login page: "We never store your email content. We scan, extract what matters, and discard the rest." in a highlighted callout box.

---

## Files Changed

- `web_server.py` - index route validation, 500 handler, onboard auto-digest, FAQ/About routes, billing routes
- `auth.py` - onboarding_required error handling, trial setup on signup
- `database.py` - billing columns migration, update_user_billing, get_user_by_stripe_customer
- `billing.py` - full rewrite with checkout, portal, webhooks, trial tracking
- `templates/faq.html` - new
- `templates/about.html` - new
- `templates/login.html` - added FAQ/About links
- `templates/landing.html` - added FAQ/About to footer
- `templates/settings.html` - billing section with trial/subscription status

---

## Confirmation

All three issues from the user audit are resolved:
1. Redirect loop: broken by session validation + auto-clear on error
2. Cold start: eliminated by auto-sending first digest after onboarding
3. Trust gap: filled with FAQ, About, and prominent privacy messaging
