# Forward-in: finishing the loop (DNS + Resend + Render)

The code for forward-in is built and shipped DARK. A customer forwards any email
to a DailyNest inbox, it runs through the normal extraction pipeline, and they
get a short "Got it" reply. This doc is the founder-side setup that turns it on.

You do NOT need to touch any code. These are dashboard + DNS steps.

---

## READ THIS FIRST — which address to use

**Customers see `save@dailynest.io`. The machinery lives at
`save@in.dailynest.io`. Google Workspace quietly connects the two.**

Founder call 2026-07-16: "in.dailynest.io is very confusing" — agreed, so the
public address is the clean one. Here's how both truths coexist:

The root domain `dailynest.io` already has live MX records pointing at Google
Workspace (it serves your real mail):

```
dig MX dailynest.io
  1  aspmx.l.google.com.
  5  alt1.aspmx.l.google.com.
  ... (full Google Workspace set)
```

Resend inbound needs its own MX record, and if we pointed the root's MX at
Resend, **your actual email would break.** So Resend receives on the dedicated
subdomain `in.dailynest.io` (no MX today, safe to hand to Resend) — and Google
Workspace forwards the clean address to it:

### Extra step 0 — create save@dailynest.io as a Workspace forwarder (5 min)
1. Go to admin.google.com -> Directory -> Groups -> Create group.
2. Group email: `save@dailynest.io`. Name it "Forward-in relay".
3. Add ONE member: `save@in.dailynest.io` (external member — allow it).
4. Group settings -> "Who can post" -> **Anyone on the web** (customers must
   be able to email it), "Who can view conversations" -> owners only.
5. Done. Mail to save@dailynest.io lands in the group and auto-forwards to
   save@in.dailynest.io -> Resend -> DailyNest. The customer never sees the
   in. address. Forwarding preserves the customer's From header, which is
   what our sender matching reads — the founder pilot verifies this
   end-to-end before anyone else uses it.
6. In Render, set `FORWARD_IN_ADDRESS=save@dailynest.io` so the "Got it"
   confirmation replies come FROM the clean address too (Resend already
   sends from the root domain).

The rest of this doc's inbound setup still targets **save@in.dailynest.io** —
that goes on the homepage capture card and in any "forward it to us" copy. The
code already defaults to this via `FORWARD_IN_ADDRESS` (see step 5 if you ever
want to change it).

---

## Step 1 — Resend: add the inbound domain

In the Resend dashboard, add `in.dailynest.io` as a domain (Domains -> Add
Domain) if it's not already there. Resend will show you DNS records to add:

- An **MX record** for `in.dailynest.io` pointing at Resend's inbound host (Resend
  shows the exact `feedback-smtp` / inbound MX value — use theirs, don't guess).
- The usual **SPF / DKIM** TXT records so replies from `save@in.dailynest.io`
  (the "Got it" confirmations) pass authentication.

Add every record Resend lists at Namecheap (Advanced DNS for dailynest.io), as a
host on `in` (e.g. host = `in`, type = MX). Wait for Resend to show the domain as
Verified.

## Step 2 — Resend: add the inbound route

In Resend, create an **inbound route** for `save@in.dailynest.io` (or a
catch-all on the whole `in.dailynest.io` domain — either works; a catch-all is
more forgiving if you later want `forward@`, `add@`, etc.).

Point the route's webhook at:

```
https://dailynest.io/email/inbound
```

That's the live web service. It's the same host that serves the app, so no new
service is needed.

## Step 3 — Resend: get the signing secret

The inbound route (or the webhook you attach to it) has a **signing secret** that
starts with `whsec_`. Copy it. This is what proves a delivery actually came from
Resend and not a spoofer.

## Step 4 — Render: set the secret

In the Render dashboard, on the **web service** (`dailynest`), add an env var:

```
RESEND_INBOUND_WEBHOOK_SECRET = whsec_...   (the value from step 3)
```

Save. Render redeploys the web service. The endpoint reads this at request time.
Until it's set, `/email/inbound` returns 401 to everything (fail-closed), so
nothing can slip through unsigned.

## Step 5 — (optional) confirm the address env

The confirmation replies send FROM, and the docs reference, `save@in.dailynest.io`
by default. If you used a different local part, set on the web service:

```
FORWARD_IN_ADDRESS = save@in.dailynest.io
```

Leave it unset to accept the default.

---

## Go-live sequence

Do these IN ORDER. The point is to prove the plumbing works before any customer
email actually gets processed.

1. **Configure** — steps 1 through 4 above. Leave `FORWARD_IN_ENABLED` UNSET
   (the feature stays dark).

2. **Forward a test with the flag still OFF.** From your own DailyNest account
   email, forward any school/camp email to `save@in.dailynest.io`. Then check the
   web service logs in Render for:

   ```
   [forward-in] received but disabled
   ```

   Seeing that line means: DNS resolved, Resend delivered, the signature verified,
   and the endpoint correctly did nothing because the flag is off. This is the
   whole loop proven end to end with zero risk. If you DON'T see it, stop and
   debug DNS/route/secret before flipping anything.

3. **Flip the flag.** On the web service, set:

   ```
   FORWARD_IN_ENABLED = 1
   ```

   Read at request time, so it takes effect on the next forward (the redeploy
   Render does is incidental). To roll back instantly, set it to `0` (or delete
   it) — one switch, no code change.

4. **Founder pilot week.** Forward a handful of real emails to
   `save@in.dailynest.io` from your account. Confirm:
   - you get a "Got it" reply naming what was extracted (or the honest "we read
     it but didn't find a date or to-do" miss),
   - the items show up in your next briefing with a small "you forwarded this"
     note where the "See email" link normally sits,
   - forwarding from an address that ISN'T a DailyNest customer produces no reply
     and no bounce (silent by design).

   The daily limit is 20 forwards per user; the 21st gets a one-line "you've hit
   today's forwarding limit" reply and is not processed.

5. **Homepage.** Only AFTER the pilot week looks clean, add the fourth entry to
   the homepage capture card: **"Forward anything"** ->
   `save@in.dailynest.io`. (That copy change is a separate small task; don't add
   it before the pilot, so no visitor forwards into a feature you're still
   watching.)

---

## What's already handled in code (so you don't wonder)

- **Signature check** — HMAC-SHA256 over `{svix-id}.{svix-timestamp}.{body}`,
  constant-time compare, 5-minute timestamp tolerance, 401 on any mismatch.
- **Sender matching** — the forwarding address must match an ACTIVE customer
  (case-insensitive). No match = silent 200, last-4-only in logs, never reveals
  whether an address is a customer. A household partner's forward lands in the
  shared household state.
- **Pipeline** — reuses the exact parse + persist path the normal scan uses.
  Provenance is tagged (`source_email_id = fwd-<uuid>`). A later Gmail copy of
  the same email dedups against the forwarded item automatically.
- **Limits** — 50KB body cap (truncated beyond), 20 forwards/user/day.
- **Fail-open** — an extraction error still sends the honest-miss reply and never
  makes Resend retry.
- **Audit** — every accept/drop writes a `forward_in` row to
  `digest_quality_events`.

Env vars required on the web service: `RESEND_INBOUND_WEBHOOK_SECRET` (required),
`FORWARD_IN_ENABLED` (flip to `1` to go live), `FORWARD_IN_ADDRESS` (optional).
