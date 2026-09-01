# Copy-paste prompt: who is disconnected from Gmail, and why

---

**The job: produce one list of every customer whose Gmail is not working,
with the reason for each, and a recommendation for each. Read-only first.
Do not email anybody and do not change any account until Alix has seen
the list and said go.**

## Why this exists

A briefing needs Gmail. When the token dies we stamp
`users.reauth_required_at`, mark that day's job `skipped_reauth` (not
`failed`, so the alarm loop stops), and queue a reconnect email that only
sends when `REAUTH_RESCUE_ENABLED` is on — **and it is off**. So these
customers go quiet, the alarms deliberately stay silent, and nobody tells
them. They are paying.

Seven surfaced by accident on 2026-09-01, from the pre-builder's own tick
log rather than from anything designed to report this:
`timjasoncc@gmail.com`, `indigodymond@icloud.com`, `linzkgeorge@gmail.com`,
`kevin.p.king@gmail.com`, `kalyanivasan@gmail.com`, `stegman223@gmail.com`,
and `alixanfang@gmail.com` — whose failure is a *different* shape
(`RefreshError: The credentials do not contain the necessary fields need
to refresh the access token. You must specify refresh_token, token_uri,
client_id, and client_secret`), meaning the stored token is structurally
incomplete, not merely expired.

**Assume seven is an undercount.** They were found by a side effect. Go
find the real number.

## What to produce

One table, one row per affected customer:

| Column | Notes |
|---|---|
| Email | |
| Since when | `users.reauth_required_at` |
| Days silent | Days since their last `digest_history` row — this is the number that matters, not the stamp |
| Paying? | Stripe subscription state; a paying customer getting nothing is the top of the list |
| Failure shape | Expired/revoked refresh token vs. structurally incomplete stored token (the Anfang shape) vs. never had a token vs. account deliberately off |
| Told yet? | `users.reauth_email_sent_at` — expect this to be empty for everyone |
| Recommendation | Reconnect email / needs a human / genuinely churned, leave alone |

Then a one-paragraph summary in plain English Alix can act on: how many,
how long, how much money, and what you want to send.

## Where to look

- `users.reauth_required_at` and `users.reauth_email_sent_at` (both added
  in `database.py:_init_db`); `database.mark_reauth_required` /
  `clear_reauth` / `mark_reauth_email_sent` show the semantics.
- `main._is_reauth_error` / `_handle_reauth_pause` — how a dead token is
  classified and what happens next.
- `digest_jobs` rows with `status='skipped_reauth'` — the history of it.
- `user_tokens` — for the Anfang shape, check which fields are actually
  present. A row with an access token and no refresh token can never
  recover on its own.
- `digest_history` — last letter per user, for "days silent".
- The freeze tick log line `[freeze] tick … skips=<email>: intentionally
  quiet (needs to reconnect Gmail)` is the accidental report that found
  the seven. Do not rely on it; query the table.
- Existing surfaces: `/admin/preview-reauth`,
  `POST /admin/reauth/clear`, and `REAUTH_RESCUE_ENABLED` +
  `send_reauth_reconnect_email` in `email_service.py`. Also check whether
  `CRM_MONEY_PROTECTION_ENABLED`'s Emails 7–9 (the 3-email reconnect
  sequence) overlap — do not build a third reconnect path.

Read the DB through an existing admin endpoint or a read-only query. Do
not write a migration for this.

## Then, and only with Alix's yes

Decide the sending path — the one-email `REAUTH_RESCUE_ENABLED` rescue or
the money-protection 7–9 sequence, **not both**, and check which of them
Stripe is already duplicating. Then send, then watch who comes back.

## Guard rails

- **Read-only until she says go.** Every one of these is a real person
  who will get a real email.
- **Do not clear `reauth_required_at`** to "test" — that un-pauses a
  digest that will fail again and re-alarm.
- Never deploy or save a Render env var inside a send window (11:00–12:00
  and 23:00–00:00 UTC are the busy ones); check
  `https://dailynest.io/deploy-safety` first. Turning on
  `REAUTH_RESCUE_ENABLED` restarts the box.
- Never paste `ADMIN_KEY` into git or chat.

## Boards

Per `CLAUDE.md`: a **Cursor Tasks** card before the work
(`collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`), a **Production
Log** row when something ships
(`collection://1d889967-162c-40b5-9aec-e5140265dda3`), and tick the
existing **Roadmap** row *"Seven families' Gmail is disconnected — they
are getting nothing"* (`collection://b9c83210-b7a4-4ecb-972e-e8d127fd81ec`)
when it is closed. Write them as the work happens, not at the end.

There is also a standing Roadmap row *"Don't treat a dead Gmail as
unfinished signup"* — check whether it is the same bug before opening a
new one.

**Talk to Alix like she's 5. Answer only. A few short sentences.**
