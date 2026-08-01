"""
Drip email templates for the DailyNest 30-day nurture sequence.

Six emails over 28 days, plus one runtime branch at day 14 (drip 4 vs 4_alt
depending on whether the user has already added a digest recipient).
Schedule + copy from Luckie's Apr 24 rewrite.

The standalone "Co-parent reminder" and "Customization nudge" cron jobs
are no longer needed — both are folded into this main sequence.
"""

import os


def _forward_in_address() -> str:
    """The address customers forward PDFs to, from the SAME source of truth the
    receiver + confirmation reply use (email_service.send_forward_in_confirmation
    reads this env var; the inbound route in web_server handles save@). Never
    hardcode a second literal here — a customer-facing 'forward to X' must always
    match the mailbox that is actually listening. `upload@dailynest.io` is an
    internal source_sender label for dashboard uploads, NOT an inbound address."""
    return os.environ.get('FORWARD_IN_ADDRESS', 'save@dailynest.io')


DRIP_SCHEDULE = {
    # Campaign v2 (May 16 2026). Five recurring drips + one one-shot
    # (drip 10) that's NOT on the schedule and gets queued manually
    # via /admin/refresher/queue.
    #
    # Drip 1 — 2h after first digest. Was the welcome; reframed 2026-07-31
    # when the real welcome moved to the moment of payment. Now it explains
    # why the arrived first digest reads like a backlog, and points to
    # settings. Offset unchanged: it has to land after she's seen it.
    1: {'day_offset': 0, 'hour_offset': 2, 'trigger': 'after_first_digest'},
    # Drip 8 — Day 2. How to use your digest: three affordances (Edit,
    # Who's got it?, + Calendar) + settings education with hyperlinks.
    8: {'day_offset': 2, 'hour_offset': 0},
    # Drip 9 — Day 5. Share-the-load. Gated to users with no recipients.
    9: {'day_offset': 5, 'hour_offset': 0},
    # Drip 7 — Day 11. Forward a PDF. (Was day 10 in v1.)
    7: {'day_offset': 11, 'hour_offset': 0},
    # Drip 4 — Day 14. Your first two weeks. Receipt-of-value moment.
    4: {'day_offset': 14, 'hour_offset': 0},
    # Drips 5 and 6 retired May 16 2026. Campaign now ends at day 14.
    # Drip 10 is a one-shot to existing users, not on the day-offset schedule.
}


# Brand v2 colors. See static/brand/BRAND.md.
_BLUE = '#4A7AE5'
_CORAL = '#E8726A'
_INK = '#1A1A1F'
_TEXT = '#3A3A3C'
_TEXT_MUTE = '#AEAEB2'


def get_drip_email(drip_number, user_stats: dict = None, user_name: str = None,
                   has_recipients: bool = False, digest_time: str = None) -> dict:
    """
    Return the drip email template for the given drip number.

    drip_number: int 1-6. When drip_number == 4, the `has_recipients`
    flag selects between the conversion ask (4) and the alt reflection
    email (4_alt) per Luckie's runtime branch. Drip 2 also reads
    `has_recipients` and `digest_time` to render conditional bullets
    (shift-to-morning, add-recipients) only when relevant.

    user_stats keys used by the templates:
        - emails_processed: int (drips 1, 3)
        - events_found: int (drip 3)

    Returns dict with 'subject', 'text_body', and 'html_body', or None
    if drip_number is unrecognized.
    """
    stats = user_stats or {}

    if drip_number == 1:
        # Day 0 + 2h welcome. Uses digest_time to render the user's
        # scheduled delivery time in the body.
        return _drip_1(digest_time=digest_time)

    if drip_number == 4:
        # Day 14 receipt of value. Uses real user_stats — digests_sent,
        # emails_processed, action_items. No longer gated by recipients.
        return _drip_4(user_stats=stats)

    if drip_number == 5 or drip_number == 6:
        # Retired May 16 2026. Any straggler user_drips rows resolve to
        # None here; the scheduler skips cleanly.
        return None

    if drip_number == 7:
        # Day 11 (was day 10). Forward a PDF.
        return _drip_7()

    if drip_number == 8:
        # Day 2. How to use your digest. No longer takes time_label.
        return _drip_8()

    if drip_number == 9:
        # Day 5 share-the-load. Still gated on no-recipients.
        if has_recipients:
            return None
        return _drip_9()

    if drip_number == 10:
        # One-shot refresher for existing users. Not in DRIP_SCHEDULE;
        # queued manually via /admin/refresher/queue.
        return _drip_10()

    return None


# ============ HELPERS FOR CONDITIONAL DRIP COPY ============


def _is_pm_only(digest_time: str) -> bool:
    """Returns True if the user's digest_time is a single PM-time slot
    (noon or later). Used to gate the "shift to morning" bullet in drip 2.
    Twice-daily users (comma-separated times) are excluded - they already
    have an AM digest, so the nudge doesn't apply."""
    if not digest_time or ',' in digest_time:
        return False
    try:
        return int(digest_time.split(':')[0]) >= 12
    except (ValueError, IndexError):
        return False


def _is_am_only(digest_time: str) -> bool:
    """Returns True if the user's digest_time is a single AM-time slot
    (before noon). Used to gate the lighter "you can always change your
    digest time" bullet in drip 2 - a reassurance, not a strong nudge."""
    if not digest_time or ',' in digest_time:
        return False
    try:
        return int(digest_time.split(':')[0]) < 12
    except (ValueError, IndexError):
        return False


def _format_time_label(digest_time: str) -> str:
    """Convert a 24h time string ('19:00') into a friendly label ('7 PM').
    Returns the input unchanged if it can't be parsed (e.g. comma-list)."""
    if not digest_time or ',' in digest_time:
        return digest_time or ''
    try:
        hour = int(digest_time.split(':')[0])
    except (ValueError, IndexError):
        return digest_time
    if hour == 0:
        return '12 AM'
    if hour < 12:
        return f'{hour} AM'
    if hour == 12:
        return '12 PM'
    return f'{hour - 12} PM'


# ============ EMAIL SHELL ============


def _branded_shell(content_html: str, unsubscribe_url: str = None) -> str:
    """Wrap drip body content in the brand-v2 email shell.

    Cream paper bg (#FDF8F3 not the old cool gray), brand-kit
    horizontal logo at top, Fraunces + Nunito loaded via Google
    Fonts, branded footer matching the digest. Same chrome family
    as the daily digest so a recipient on the drip flow recognizes
    the visual system without confusion.

    unsubscribe_url: optional per-user tokenized one-click unsubscribe link
    for the footer. Defaults to the bare /unsubscribe path for backward
    compatibility with callers that don't (yet) pass a tokenized link.
    """
    unsub_href = unsubscribe_url or 'https://dailynest.io/unsubscribe'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only">
<meta name="supported-color-schemes" content="light only">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,300;0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 24px !important; padding-right: 24px !important; }}
  }}
</style>
</head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
<tr><td align="center" style="padding:40px 16px;">
<table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
<tr><td class="dn-pad" style="padding:0 28px;">

<div style="margin:0 0 36px 0;line-height:0;">
  <img src="https://dailynest.io/static/brand/logo-horizontal.svg" alt="DailyNest" width="168" height="44"
       style="display:block;width:168px;height:auto;max-width:168px;" />
</div>

{content_html}

<div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:48px 0 22px;">&nbsp;</div>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
  <tr><td style="font-family:Nunito,sans-serif;font-size:13px;font-weight:600;color:#4A7AE5;line-height:1.5;">
    <a href="https://dailynest.io/dashboard" style="color:#4A7AE5;text-decoration:none;">Open Dashboard</a>
    <span style="color:#8a8a94;font-weight:400;">&nbsp; &middot; &nbsp;</span>
    <a href="https://dailynest.io/settings" style="color:#4A7AE5;text-decoration:none;">Settings</a>
    <span style="color:#8a8a94;font-weight:400;">&nbsp; &middot; &nbsp;</span>
    <a href="{unsub_href}" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a></td></tr>
  <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;padding-top:10px;">
    <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a></td></tr>
</table>

</td></tr></table></td></tr></table>
</body>
</html>"""


def _greeting_block(greeting: str) -> str:
    """Fraunces hairline greeting line. Matches the digest's hero
    typography so the drip flow reads as the same product."""
    return f"""<h1 style="font-family:'Fraunces',Georgia,serif;font-weight:300;font-size:32px;line-height:1.1;letter-spacing:-0.6px;color:#1A1A1F;margin:0 0 18px 0;">
{greeting}
</h1>
"""


def _para(text: str, margin: str = '16px') -> str:
    """Fraunces body paragraph — matches the warm narrative voice in
    the daily digest's narrative_html block. Slightly larger than
    the old Nunito body for better readability of letter-style copy."""
    return f"""<p style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:16px;line-height:1.65;color:#2A2A33;margin:0 0 {margin} 0;">
{text}
</p>
"""


def _signoff_alix(margin_top: str = '24px') -> str:
    """Just 'Alix' on its own line, per Luckie's voice rules.
    Italic Fraunces to feel like a hand-signed letter."""
    return f"""<p style="font-family:'Fraunces',Georgia,serif;font-style:italic;font-weight:400;font-size:16px;color:#4A4A52;margin:{margin_top} 0 0 0;">
Alix
</p>
"""


def _cta_button(href: str, label: str) -> str:
    """Pill CTA button — matches the daily digest's primary action
    treatment (blue background, white text, fully rounded). Drops
    the centered alignment in favor of left-aligned (lets the CTA
    sit inline with the rest of the letter copy)."""
    return f"""<div style="margin:18px 0 24px 0;">
  <a href="{href}" style="display:inline-block;background:#4A7AE5;color:#FFFFFF;text-decoration:none;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:12px 24px;border-radius:100px;letter-spacing:0.2px;">{label}</a>
</div>
"""


# ============ V2 HELPERS (campaign rebuild May 2026) ============


def _brand_headline(text_html: str) -> str:
    """Big brand-style headline. Coral upright by default. Wrap any
    portion in <em>...</em> to render as blue italic — the signature
    DailyNest pattern.

    Example: _brand_headline("Your morning briefing. <em>Built to be tapped.</em>")
    """
    return (
        f'<h1 style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;'
        f'font-size:30px;line-height:1.15;letter-spacing:-0.5px;'
        f'color:#E8726A;margin:0 0 18px 0;">{text_html}'
        f'<style>.dn-h em{{color:#4A7AE5;font-style:italic;}}</style></h1>'
    )


def _eyebrow(text: str) -> str:
    """Small uppercase coral label that sits above the headline."""
    return (
        f'<div style="font-family:Nunito,sans-serif;font-size:11px;'
        f'font-weight:800;letter-spacing:2px;text-transform:uppercase;'
        f'color:#8A8A94;margin:0 0 12px 0;">{text}</div>'
    )


def _body_para(text_html: str, margin: str = '14px') -> str:
    """Nunito body paragraph for the v2 drips. Replaces _para's
    Fraunces body — v2 drips are informational, not narrative, so
    Nunito reads correctly."""
    return (
        f'<p style="font-family:Nunito,sans-serif;font-size:14px;'
        f'line-height:1.6;color:#2A2A33;margin:0 0 {margin} 0;">'
        f'{text_html}</p>'
    )


def _sublist_block(items: list) -> str:
    """Affordance sublist for drip 8 and 10. Each item is a dict with
    'label' (e.g., 'Edit') and 'desc' (the sentence explaining it).

    Rendered as a vertical list with a coral-bold label and a body
    description underneath each entry.
    """
    rows = []
    for it in items:
        label = it.get('label', '')
        desc = it.get('desc', '')
        rows.append(
            f'<div style="padding:14px 0;border-bottom:1px solid rgba(228,220,208,0.55);">'
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
            f'font-weight:800;letter-spacing:1px;text-transform:uppercase;'
            f'color:#4A7AE5;margin:0 0 4px 0;">{label}</div>'
            f'<div style="font-family:Nunito,sans-serif;font-size:14px;'
            f'line-height:1.55;color:#2A2A33;">{desc}</div></div>'
        )
    # Drop the bottom border on the last row by overriding inline
    rows_html = ''.join(rows)
    if rows_html:
        rows_html = rows_html.rsplit(
            'border-bottom:1px solid rgba(228,220,208,0.55);', 1
        )
        rows_html = 'border-bottom:1px solid rgba(228,220,208,0.55);'.join(rows_html[:-1] + ['border-bottom:0;' + rows_html[-1] if len(rows_html) > 1 else rows_html[0]])
    return f'<div style="margin:8px 0 18px 0;">{rows_html}</div>'


def _settings_list_block(items: list) -> str:
    """Settings education list. Each item is a dict with 'href' and 'text'.
    Renders as hyperlinked sentences separated by thin lines."""
    rows = []
    for i, it in enumerate(items):
        is_last = i == len(items) - 1
        border = '' if is_last else 'border-bottom:1px solid rgba(228,220,208,0.4);'
        rows.append(
            f'<a href="{it["href"]}" style="display:block;padding:11px 0;'
            f'{border}font-family:Nunito,sans-serif;font-size:14px;'
            f'font-weight:600;color:#4A7AE5;text-decoration:none;'
            f'line-height:1.5;">{it["text"]}</a>'
        )
    return (
        f'<div style="background:#FFFFFF;border:1px solid #EFE8DD;'
        f'border-radius:10px;padding:4px 16px;margin:6px 0 20px 0;">'
        f'{"".join(rows)}</div>'
    )


def _stat_grid(stats: list, cols: int = 3) -> str:
    """Receipt-style stat grid for drip 4. Each stat is a dict with
    'num' (the number) and 'label' (caption underneath).

    Renders as an email-safe table grid with the given number of columns
    per row. Defaults to 3 (the day-14 receipt has 3 real stats from
    the database)."""
    width_pct = 100 // cols
    cells = []
    for s in stats:
        cells.append(
            f'<td style="width:{width_pct}%;padding:6px;" valign="top">'
            f'<div style="background:#FFFFFF;border:1px solid #EFE8DD;'
            f'border-radius:10px;padding:16px 12px;text-align:center;">'
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;'
            f'font-size:34px;line-height:1;color:#E8726A;">{s["num"]}</div>'
            f'<div style="font-family:Nunito,sans-serif;font-size:11px;'
            f'font-weight:800;letter-spacing:1.2px;text-transform:uppercase;'
            f'color:#8A8A94;margin-top:6px;line-height:1.3;">{s["label"]}</div>'
            f'</div></td>'
        )
    rows = []
    for i in range(0, len(cells), cols):
        rows.append(f'<tr>{"".join(cells[i:i+cols])}</tr>')
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="width:100%;border-collapse:separate;border-spacing:0;'
        f'margin:8px 0 16px 0;">{"".join(rows)}</table>'
    )


# ============ DRIP TEMPLATES ============


def _drip_1(digest_time: str = None) -> dict:
    """Day 0 + 2h. NOT the welcome any more (2026-07-31).

    The welcome moved to the moment of payment, where it belongs: see
    email_service.build_signup_confirmation_email, which confirms the purchase
    and names the exact time the daily digest starts. Two emails both opening
    "Welcome to DailyNest" two hours apart is the redundancy that change would
    have created.

    So this one keeps only the job the confirmation CANNOT do, which is the job
    that needs the digest to have actually ARRIVED: it explains why that first
    one looked like a backlog rather than a day, and points at settings as the
    place to fix anything it got wrong. Two hours is still the right offset for
    that, because it's the first moment we can talk about an email she's seen.

    Still gated behind CRM_EMAILS_PAUSED, unchanged. No size claims, no
    temporal assumptions about the next digest beyond 'at your scheduled time.'
    """
    time_label = _format_time_label(digest_time) if digest_time else '7 AM'
    time_phrase = f"{time_label} if you haven't changed it" if digest_time else "your scheduled time"

    text_body = (
        "About that first digest.\n\n"
        "It should be in your inbox by now. It covered the last 30 days of "
        "your inbox, not just today, so it reads more like a backlog than a "
        "normal morning.\n\n"
        f"From here you'll get one a day at your scheduled time "
        f"({time_phrase}), and it'll be a lot shorter.\n\n"
        "If anything in there landed under the wrong kid or shouldn't have "
        "been there at all, settings is where you fix it. You can change the "
        "delivery time and add your kids' names, school or grade there too: "
        "https://dailynest.io/settings\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest · dailynest.io\n"
        "Unsubscribe: https://dailynest.io/unsubscribe"
    )

    content = (
        _brand_headline("About that first digest.")
        + _body_para("It should be in your inbox by now. It covered the last "
                     "30 days of your inbox, not just today, so it reads more "
                     "like a backlog than a normal morning.")
        + _body_para(
            f"From here you'll get one a day at your scheduled time "
            f"(<strong>{time_phrase}</strong>), and it'll be a lot shorter."
        )
        + _body_para(
            'If anything in there landed under the wrong kid or shouldn\'t '
            'have been there at all, '
            '<a href="https://dailynest.io/settings" '
            'style="color:#4A7AE5;font-weight:600;text-decoration:none;">settings</a> '
            'is where you fix it. You can change the delivery time and add '
            'your kids\' names, school or grade there too.',
            margin='24px',
        )
        + _signoff_alix()
    )

    return {
        'subject': 'About that first digest',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


# Day-14 receipt-of-value threshold (founder rule, Notion "Email drips" row 3).
# The stat grid renders ONLY when the inbox produced real signal; below this
# the numbers make the product look small on the exact day the card is charged,
# so the grid is OMITTED entirely — never softened to filler like "a few".
_DRIP4_MIN_EMAILS = 30
_DRIP4_MIN_EVENTS = 3


def _drip_4(user_stats: dict = None) -> dict:
    """Day 14. Receipt of value. When the first two weeks produced real signal
    (>= 30 emails scanned AND >= 3 events found) we show the tally; otherwise
    we OMIT the grid and let the email stand on the ongoing value, because a
    grid of small/zero numbers on charge day makes the product look small
    (founder rule; the send gate only guards digests_sent, so emails/events
    can still be zero here for a low-signal co-parent inbox)."""
    stats = user_stats or {}
    digests = int(stats.get('digests_sent') or 0)
    emails = int(stats.get('emails_processed') or 0)
    events = int(stats.get('events_found') or 0)
    items = int(stats.get('action_items') or 0)

    show_grid = emails >= _DRIP4_MIN_EMAILS and events >= _DRIP4_MIN_EVENTS

    if show_grid:
        text_body = (
            "Two weeks of DailyNest.\n\n"
            "You've been on DailyNest for two weeks. Here's what we did together.\n\n"
            f"  - {digests} digests delivered\n"
            f"  - {emails} emails scanned\n"
            f"  - {items} items pulled out for you\n\n"
            "Every time you correct something we got wrong, the digest gets "
            "sharper.\n\n"
            "Alix\n\n"
            "--\n"
            "DailyNest · dailynest.io\n"
            "Unsubscribe: https://dailynest.io/unsubscribe"
        )

        grid_stats = [
            {'num': digests, 'label': 'Digests<br>delivered'},
            {'num': emails,  'label': 'Emails<br>scanned'},
            {'num': items,   'label': 'Items pulled<br>out for you'},
        ]

        content = (
            _brand_headline('Two weeks of DailyNest. <em>Here\'s what happened.</em>')
            + _body_para("You've been on DailyNest for two weeks. "
                         "Here's what we did together.")
            + _stat_grid(grid_stats, cols=3)
            + _body_para(
                "Every time you correct something we got wrong, the digest "
                "gets sharper.",
                margin='24px',
            )
            + _signoff_alix()
        )
    else:
        # Below threshold: NO grid, NO numbers, NO filler. The email works as a
        # short note about what DailyNest keeps doing in the background, so it
        # never promises a tally it isn't going to show.
        text_body = (
            "Two weeks in.\n\n"
            "You've been on DailyNest for two weeks. It's quietly watching "
            "your school inbox so you don't have to. It pulls the dates, the "
            "forms, and the things that need a reply into one place, out of "
            "the pile of everything else.\n\n"
            "Every time you correct something we got wrong, the digest gets "
            "sharper.\n\n"
            "Alix\n\n"
            "--\n"
            "DailyNest · dailynest.io\n"
            "Unsubscribe: https://dailynest.io/unsubscribe"
        )

        content = (
            _brand_headline('Two weeks in. <em>DailyNest\'s got your inbox.</em>')
            + _body_para(
                "You've been on DailyNest for two weeks. It's quietly watching "
                "your school inbox so you don't have to. It pulls the dates, "
                "the forms, and the things that need a reply into one place, "
                "out of the pile of everything else."
            )
            + _body_para(
                "Every time you correct something we got wrong, the digest "
                "gets sharper.",
                margin='24px',
            )
            + _signoff_alix()
        )

    return {
        'subject': 'Your first two weeks',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


# _drip_5 and _drip_6 retired May 16 2026. Campaign v2 ends at day 14.
# Any user_drips rows still pointing at drip_number=5 or 6 will resolve
# to None via get_drip_email and the scheduler will skip them.


def _drip_7(greeting: str = '') -> dict:
    """Day 11. Forward a PDF. Anchors on a real moment (school calendar,
    camp schedule, spring season PDF) and gives the forward-to address.
    The address is resolved from _forward_in_address() — the same source of
    truth the inbound receiver uses — so the instruction can never point a
    customer at a mailbox nothing is listening on (the upload@ dead-mailbox
    bug, 2026-07-28)."""
    fwd = _forward_in_address()
    text_body = (
        "Got a PDF schedule? Forward it to us.\n\n"
        "School calendars. Camp schedules. Spring season practice times. "
        "If a school or activity sends you a PDF, you don't have to type "
        "it in yourself.\n\n"
        f"Forward the email to {fwd} and we'll parse it, tag "
        "the right kid, and add the dates to your digest.\n\n"
        "Anyone on your digest can forward to that address. Co-parent, "
        "sitter, anyone you've added.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest · dailynest.io\n"
        "Unsubscribe: https://dailynest.io/unsubscribe"
    )

    content = (
        _brand_headline('Got a PDF schedule? <em>Forward it to us.</em>')
        + _body_para(
            "School calendars. Camp schedules. Spring season practice times. "
            "If a school or activity sends you a PDF, you don't have to "
            "type it in yourself."
        )
        + _body_para(
            f'Forward the email to <strong>{fwd}</strong> and '
            "we'll parse it, tag the right kid, and add the dates to your "
            "digest."
        )
        + _body_para(
            "Anyone on your digest can forward to that address. Co-parent, "
            "sitter, anyone you've added.",
            margin='24px',
        )
        + _signoff_alix()
    )

    return {
        'subject': 'Forward a PDF',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_8(greeting: str = '', time_label: str = '') -> dict:
    """Day 2 — how to use your digest. Three affordances + settings
    education. Replaces the old 5-bullet quick tour with a focused
    Edit / Who's got it? / + Calendar walkthrough plus a hyperlinked
    settings list. Rewrite May 16 2026."""

    text_body = (
        "How to use your digest.\n\n"
        "You've gotten a couple now. Each item in your digest has buttons "
        "under it. Four are worth knowing about.\n\n"
        "EDIT - When we tag the wrong kid or wrong date. DailyNest gets "
        "smarter every time you tap it.\n\n"
        "WHO'S GOT IT? - Hand the item to a co-parent, sitter, or "
        "grandparent. Once it's assigned, everyone knows who's covering "
        "pickup.\n\n"
        "+ CALENDAR - One tap, the event goes to Google Calendar. No "
        "copying, no typing.\n\n"
        "DISMISS - Not relevant? Tap it. DailyNest learns what to keep "
        "out of your digest next time.\n\n"
        "Try tapping one on your next digest.\n\n"
        "MORE YOU CAN DO IN SETTINGS\n"
        "Edit your kids' names, schools, grades, classes, and nicknames: "
        "https://dailynest.io/settings/children\n"
        "Tell us which senders to watch, block ones you don't want: "
        "https://dailynest.io/settings/senders\n"
        "Add a co-parent, sitter, or grandparent: "
        "https://dailynest.io/settings/recipients\n"
        "Change your digest time, timezone, or pause: "
        "https://dailynest.io/settings\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest · dailynest.io\n"
        "Unsubscribe: https://dailynest.io/unsubscribe"
    )

    affordances = [
        {'label': 'See email', 'desc': 'Opens the original school email, '
         'for the full context or to reply to the teacher.'},
        {'label': '+ Calendar', 'desc': 'One tap, the event goes to Google '
         'Calendar. No copying, no typing.'},
        {'label': 'Hide', 'desc': 'Not relevant? Tap it and it comes '
         'out of your digest.'},
    ]

    settings_items = [
        {'href': 'https://dailynest.io/settings/children',
         'text': "Edit your kids' names, schools, grades, classes, and nicknames."},
        {'href': 'https://dailynest.io/settings/senders',
         'text': "Tell us which senders to watch. Block senders you don't want surfaced."},
        {'href': 'https://dailynest.io/settings/recipients',
         'text': "Add a co-parent, sitter, or grandparent to your digest."},
        {'href': 'https://dailynest.io/settings',
         'text': "Change your digest time, timezone, or pause your digest."},
    ]

    content = (
        _brand_headline("You've gotten a couple now. <em>Here's how to use them.</em>")
        + _body_para("Each item in your digest has buttons under it. "
                     "Four are worth knowing about.")
        + _sublist_block(affordances)
        + _body_para("Try tapping one on your next digest.", margin='26px')
        + _body_para('<strong>More you can do in settings.</strong>', margin='6px')
        + _settings_list_block(settings_items)
        + _signoff_alix()
    )

    return {
        'subject': 'How to use your digest',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_9(greeting: str = '') -> dict:
    """Day 5 — share-the-load. Gated to users with zero co-parent
    recipients (get_drip_email returns None when has_recipients=True).
    Rewritten May 16 2026 to drop the narrative story and lead with
    the value proposition directly."""
    text_body = (
        "Sharing the load. It's the easiest fix.\n\n"
        "If you've got a co-parent, sitter, or grandparent who helps with "
        "kid logistics, add them to your digest.\n\n"
        "They'll get the same morning email you do. When something needs "
        "covering, like a dentist pickup or a permission slip, you tap "
        "\"Who's got it?\" and assign it to them. Everyone stays on the "
        "same page.\n\n"
        "You can add as many people as you want. They don't need a "
        "DailyNest account.\n\n"
        "Add a recipient: https://dailynest.io/settings/recipients\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest · dailynest.io\n"
        "Unsubscribe: https://dailynest.io/unsubscribe"
    )

    content = (
        _brand_headline("Sharing the load. <em>It's the easiest fix.</em>")
        + _body_para(
            "If you've got a co-parent, sitter, or grandparent who helps "
            "with kid logistics, add them to your digest."
        )
        + _body_para(
            "They'll get the same morning email you do. When something "
            "needs covering, like a dentist pickup or a permission slip, "
            'you tap "Who\'s got it?" and assign it to them. Everyone '
            "stays on the same page."
        )
        + _body_para(
            "You can add as many people as you want. They don't need a "
            "DailyNest account.",
            margin='20px',
        )
        + _cta_button(
            "https://dailynest.io/settings/recipients",
            "Add a recipient"
        )
        + _signoff_alix(margin_top='8px')
    )

    return {
        'subject': 'Share your digest with someone',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_10(greeting: str = '') -> dict:
    """One-shot refresher for existing users who joined before the
    campaign v2 rewrite. Sends the affordance education and settings
    list that the new drip 8 covers, but with an opener that
    acknowledges they've been on DailyNest a while.

    NOT in DRIP_SCHEDULE — queued manually via /admin/refresher/queue.
    """
    text_body = (
        "A quick refresher.\n\n"
        "You've been on DailyNest for a while. Here are a few things in "
        "your digest you might not be using yet.\n\n"
        "Each item has four buttons under it.\n\n"
        "EDIT - When we tag the wrong kid or wrong date. DailyNest gets "
        "smarter every time you tap it.\n\n"
        "WHO'S GOT IT? - Hand the item to a co-parent, sitter, or "
        "grandparent. Once it's assigned, everyone knows who's covering "
        "pickup.\n\n"
        "+ CALENDAR - One tap, the event goes to Google Calendar. No "
        "copying, no typing.\n\n"
        "DISMISS - Not relevant? Tap it. DailyNest learns what to keep "
        "out of your digest next time.\n\n"
        "MORE YOU CAN DO IN SETTINGS\n"
        "Edit your kids' names, schools, grades, classes, and nicknames: "
        "https://dailynest.io/settings/children\n"
        "Tell us which senders to watch, block ones you don't want: "
        "https://dailynest.io/settings/senders\n"
        "Add a co-parent, sitter, or grandparent: "
        "https://dailynest.io/settings/recipients\n"
        "Change your digest time, timezone, or pause: "
        "https://dailynest.io/settings\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest · dailynest.io\n"
        "Unsubscribe: https://dailynest.io/unsubscribe"
    )

    affordances = [
        {'label': 'See email', 'desc': 'Opens the original school email, '
         'for the full context or to reply to the teacher.'},
        {'label': '+ Calendar', 'desc': 'One tap, the event goes to Google '
         'Calendar. No copying, no typing.'},
        {'label': 'Hide', 'desc': 'Not relevant? Tap it and it comes '
         'out of your digest.'},
    ]

    settings_items = [
        {'href': 'https://dailynest.io/settings/children',
         'text': "Edit your kids' names, schools, grades, classes, and nicknames."},
        {'href': 'https://dailynest.io/settings/senders',
         'text': "Tell us which senders to watch. Block senders you don't want surfaced."},
        {'href': 'https://dailynest.io/settings/recipients',
         'text': "Add a co-parent, sitter, or grandparent to your digest."},
        {'href': 'https://dailynest.io/settings',
         'text': "Change your digest time, timezone, or pause your digest."},
    ]

    content = (
        _brand_headline("A quick refresher.")
        + _body_para(
            "You've been on DailyNest for a while. Here are a few things "
            "in your digest you might not be using yet."
        )
        + _body_para("Each item has four buttons under it.")
        + _sublist_block(affordances)
        + _body_para('<strong>More you can do in settings.</strong>', margin='6px')
        + _settings_list_block(settings_items)
        + _signoff_alix()
    )

    return {
        'subject': 'A refresher on your digest',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }
