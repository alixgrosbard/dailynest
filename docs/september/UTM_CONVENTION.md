# DailyNest UTM Convention (written 2026-07-14, master plan section 4)

One convention, applied to every link we control. Lowercase everything, hyphens not underscores, no spaces.

## The three tags

- `utm_source` = where the click physically happens: `meta`, `google`, `instagram`, `email`, `referral`, `blog`, `press`
- `utm_medium` = the kind of placement: `cpc` (any paid click), `social` (organic social), `email`, `referral`
- `utm_campaign` = `bts26-<wave>-<piece>`:
  - waves: `w1la`, `w2private`, `w3public`
  - pieces: `avalanche`, `almostmissed`, `handoff` (Meta concepts), `milo`, `sense`, `skylight`, `pain`, `brand` (Google clusters), `referral-email`, `ig-batch`, `eve-post`

## Examples

- Meta ad, Avalanche concept, LA wave: `?utm_source=meta&utm_medium=cpc&utm_campaign=bts26-w1la-avalanche`
- Google Milo-cluster ad: `?utm_source=google&utm_medium=cpc&utm_campaign=bts26-w1la-milo`
- Referral email button: `?utm_source=email&utm_medium=email&utm_campaign=bts26-referral-email`
- Instagram bio link during the batch: `?utm_source=instagram&utm_medium=social&utm_campaign=bts26-ig-batch`
- Sep 9 eve-of-first-day post: `?utm_source=instagram&utm_medium=social&utm_campaign=bts26-w3public-eve-post`

## Where it's captured

`web_server.py:_capture_attribution` already stashes utm_source / utm_medium / utm_campaign / utm_content from request args into the session, and `create_user` persists them on signup. No code change needed; the discipline is entirely in tagging the links.

## Rules

1. Never send a paid click to an untagged URL.
2. `utm_content` is reserved for creative variants inside one campaign (e.g. `utm_content=hook-a`).
3. The weekly cost-per-trial sheet groups by `utm_source` + `utm_campaign`. If a link isn't tagged, its trials are invisible, so the channel looks worse than it is: tag first, post second.
4. The referral flow's `/r/<code>` links do NOT need UTMs; attribution rides the dn_ref cookie.
