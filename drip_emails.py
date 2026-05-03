"""
Drip email templates for the DailyNest 30-day nurture sequence.

Six emails over 28 days, plus one runtime branch at day 14 (drip 4 vs 4_alt
depending on whether the user has already added a digest recipient).
Schedule + copy from Luckie's Apr 24 rewrite.

The standalone "Co-parent reminder" and "Customization nudge" cron jobs
are no longer needed — both are folded into this main sequence.
"""


DRIP_SCHEDULE = {
    1: {'day_offset': 0, 'hour_offset': 2, 'trigger': 'after_first_digest'},
    # Drip 8 — Day-2 tour. Recipients, kid details, dashboard, PDF
    # upload, Saturday recap PS. Slotted before drip 2 (which is the
    # focused settings nudge at day 3) so the user sees the broader
    # tour first and the focused nudge second.
    8: {'day_offset': 2, 'hour_offset': 0},
    2: {'day_offset': 3, 'hour_offset': 0},
    # Drip 9 — Day-5 share-the-load. The Jordan-inspired story drip,
    # gated to users who still have zero co-parent recipients. If
    # they've already added someone, get_drip_email returns None and
    # the scheduler skips. Sits between drip 2's settings nudge and
    # drip 3's "one week in" so the partner-add idea has its own
    # moment instead of competing with the broader tour.
    9: {'day_offset': 5, 'hour_offset': 0},
    3: {'day_offset': 7, 'hour_offset': 0},
    # Drip 7 — PDF upload feature announcement (added May 1, 2026).
    # Slotted at day 10 between the "one week in" drip and the day-14
    # conversion ask. Only fires for new signups going forward;
    # existing users got the rollout announcement separately.
    7: {'day_offset': 10, 'hour_offset': 0},
    4: {'day_offset': 14, 'hour_offset': 0},
    5: {'day_offset': 22, 'hour_offset': 0},
    6: {'day_offset': 28, 'hour_offset': 0},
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
    first_name = (user_name or '').split()[0] if user_name else ''
    greeting = f"Hi {first_name}," if first_name else "Hi there,"

    if drip_number == 1:
        emails_processed = stats.get('emails_processed', 0)
        if emails_processed > 0:
            count_line = (
                f"It pulled {emails_processed} emails out of your inbox "
                "so you didn't have to."
            )
        else:
            count_line = (
                "More will come as your school and activity senders "
                "start emailing this week."
            )
        return _drip_1(greeting, count_line)

    if drip_number == 2:
        return _drip_2(
            greeting,
            is_pm_only=_is_pm_only(digest_time),
            is_am_only=_is_am_only(digest_time),
            time_label=_format_time_label(digest_time),
            has_recipients=has_recipients,
        )

    if drip_number == 3:
        emails_processed = stats.get('emails_processed', 0)
        events_found = stats.get('events_found', 0)
        # Luckie's rule: only render stats when they're large enough to
        # impress. Otherwise the line is omitted entirely.
        if emails_processed >= 30 and events_found >= 3:
            stats_line = (
                f"DailyNest pulled {emails_processed} school and activity "
                f"emails out of your inbox and surfaced {events_found} events "
                "you'd otherwise have hunted for."
            )
        else:
            stats_line = ""
        return _drip_3(greeting, stats_line)

    if drip_number == 4:
        return _drip_4_alt(greeting) if has_recipients else _drip_4(greeting)

    if drip_number == 5:
        return _drip_5(greeting)

    if drip_number == 6:
        return _drip_6(greeting)

    if drip_number == 7:
        return _drip_7(greeting)

    if drip_number == 8:
        return _drip_8(greeting)

    if drip_number == 9:
        # Skip if user already added a recipient. Returning None makes
        # the scheduler short-circuit cleanly and mark the drip sent.
        if has_recipients:
            return None
        return _drip_9(greeting)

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


def _branded_shell(content_html: str) -> str:
    """Wrap drip body content in the brand-v2 email shell.

    Cream paper bg (#FDF8F3 not the old cool gray), brand-kit
    horizontal logo at top, Fraunces + Nunito loaded via Google
    Fonts, branded footer matching the digest. Same chrome family
    as the daily digest so a recipient on the drip flow recognizes
    the visual system without confusion.
    """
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
    <a href="https://dailynest.io/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a></td></tr>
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


# ============ DRIP TEMPLATES ============


def _drip_1(greeting: str, count_line: str) -> dict:
    """Day 0 + 2h. First digest follow-up."""
    text_body = (
        f"{greeting}\n\n"
        f"Your first DailyNest digest just went out. {count_line}\n\n"
        "If something looked off, or there's a sender DailyNest missed, "
        "reply to this email.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para(f"Your first DailyNest digest just went out. {count_line}")
        + _para(
            "If something looked off, or there's a sender DailyNest missed, "
            "reply to this email.",
            margin='24px',
        )
        + _signoff_alix()
    )

    return {
        'subject': 'Your first digest is in',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_2(greeting: str, is_pm_only: bool = False, is_am_only: bool = False,
            time_label: str = '', has_recipients: bool = True) -> dict:
    """Day 3. A few settings that sharpen the digest. Renders 3-4 bullets
    depending on user state: the two universal nudges (kids' names + watch
    list) always show; one of two mutually-exclusive time bullets shows
    based on whether they're on AM or PM (the PM version is a stronger
    "shift to morning" pitch, the AM version is a lighter "you can always
    change it" reassurance); the recipient bullet shows only for users
    who haven't added anyone else."""

    # Conditional time bullet - text version (PM = stronger nudge, AM = soft reminder)
    time_bullet_text = ''
    if is_pm_only:
        time_bullet_text = (
            f"Shift to a morning digest. You're set for {time_label} ET right "
            "now. Most users prefer mornings. Picture day, what to pack, "
            "today's pickup, all surfaced before the day starts.\n\n"
        )
    elif is_am_only:
        time_bullet_text = (
            f"Change your digest time. You're set for {time_label} ET right "
            "now. You can always change it to a time that works better.\n\n"
        )

    recipients_bullet_text = ''
    if not has_recipients:
        recipients_bullet_text = (
            "Add other recipients. Co-parent, nanny, grandparent. Everyone "
            "gets the same digest, no group text needed.\n\n"
        )

    text_body = (
        f"{greeting}\n\n"
        "You've gotten a few digests now. A few things that make them sharper:\n\n"
        + time_bullet_text
        + recipients_bullet_text
        + "Add your kids' names. DailyNest will skip other families' kids "
        "who show up in class threads.\n\n"
        "Tell DailyNest what to watch for. Is there something specific you "
        "want to make sure you never miss? Tell us.\n\n"
        "All quick. About thirty seconds each in Settings: "
        "https://dailynest.io/settings\n\n"
        "If the digests already feel right, ignore this.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    # Conditional time bullet - HTML version
    time_bullet_html = ''
    if is_pm_only:
        time_bullet_html = _para(
            f"<strong>Shift to a morning digest.</strong> You're set for "
            f"{time_label} ET right now. Most users prefer mornings. "
            "Picture day, what to pack, today's pickup, all surfaced before "
            "the day starts."
        )
    elif is_am_only:
        time_bullet_html = _para(
            f"<strong>Change your digest time.</strong> You're set for "
            f"{time_label} ET right now. You can always change it to a "
            "time that works better."
        )

    recipients_bullet_html = ''
    if not has_recipients:
        recipients_bullet_html = _para(
            "<strong>Add other recipients.</strong> Co-parent, nanny, "
            "grandparent. Everyone gets the same digest, no group "
            "text needed."
        )

    content = (
        _greeting_block(greeting)
        + _para("You've gotten a few digests now. A few things that make them sharper:")
        + time_bullet_html
        + recipients_bullet_html
        + _para(
            "<strong>Add your kids' names.</strong> DailyNest will skip "
            "other families' kids who show up in class threads."
        )
        + _para(
            "<strong>Tell DailyNest what to watch for.</strong> Is there "
            "something specific you want to make sure you never miss? Tell us."
        )
        + _cta_button("https://dailynest.io/settings", "Open Settings")
        + _para("If the digests already feel right, ignore this.", margin='24px')
        + _signoff_alix()
    )

    return {
        'subject': 'A few settings to sharpen your digest',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_3(greeting: str, stats_line: str) -> dict:
    """Day 7. One week in. stats_line only renders when emails_processed >= 30
    AND events_found >= 3."""
    body_lead = "A week of DailyNest."
    if stats_line:
        body_lead = f"A week of DailyNest. {stats_line}"

    text_body = (
        f"{greeting}\n\n"
        f"{body_lead}\n\n"
        "Most people use the first week to figure out what they actually want "
        "in the digest and what they don't. If yours feels noisy, tighten it. "
        "If it feels thin, add senders.\n\n"
        "Settings live here: https://dailynest.io/settings\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    paras = [_greeting_block(greeting), _para(body_lead)]
    paras.append(_para(
        "Most people use the first week to figure out what they actually "
        "want in the digest and what they don't. If yours feels noisy, "
        "tighten it. If it feels thin, add senders."
    ))
    paras.append(_cta_button("https://dailynest.io/settings", "Open Settings"))
    paras.append(_signoff_alix(margin_top='8px'))
    content = ''.join(paras)

    return {
        'subject': 'One week in',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_4(greeting: str) -> dict:
    """Day 14. The conversion email. Sent only when user has 0 active
    digest recipients. Replaces the old standalone Day-5 co-parent reminder."""
    text_body = (
        f"{greeting}\n\n"
        "Two weeks in, the question I get most is: \"How do I get my "
        "husband (or wife, or mom, or sitter) to stop asking me what's "
        "happening this week?\"\n\n"
        "Add them as a recipient. They get the same digest you do. Same "
        "time, same information, no forwarding.\n\n"
        "It's the difference between being the household's calendar and "
        "being a person who happens to also have a calendar.\n\n"
        "Add a recipient: https://dailynest.io/settings/recipients\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para(
            "Two weeks in, the question I get most is: "
            "&ldquo;How do I get my husband (or wife, or mom, or sitter) "
            "to stop asking me what's happening this week?&rdquo;"
        )
        + _para(
            "Add them as a recipient. They get the same digest you do. "
            "Same time, same information, no forwarding."
        )
        + _para(
            "It's the difference between being the household's calendar "
            "and being a person who happens to also have a calendar."
        )
        + _cta_button("https://dailynest.io/settings/recipients", "Add a recipient")
        + _signoff_alix(margin_top='8px')
    )

    return {
        'subject': 'The thing that makes DailyNest actually work',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_4_alt(greeting: str) -> dict:
    """Day 14, alt branch. Sent when user already has at least one active
    digest recipient. Reflective rather than conversion-y."""
    text_body = (
        f"{greeting}\n\n"
        "Two weeks in. If DailyNest is doing its job, you've stopped "
        "opening school emails one by one.\n\n"
        "If you haven't yet, that's the real shift. The product works "
        "once the inbox stops feeling like a thing you have to manage.\n\n"
        "Reply with anything you'd change. I read these.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para(
            "Two weeks in. If DailyNest is doing its job, you've stopped "
            "opening school emails one by one."
        )
        + _para(
            "If you haven't yet, that's the real shift. The product works "
            "once the inbox stops feeling like a thing you have to manage."
        )
        + _para(
            "Reply with anything you'd change. I read these.",
            margin='24px',
        )
        + _signoff_alix()
    )

    return {
        'subject': 'A week of quiet mornings',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_5(greeting: str) -> dict:
    """Day 22. Soft check-in that names the cancel button. Counter-intuitive
    move that paradoxically reduces churn."""
    text_body = (
        f"{greeting}\n\n"
        "You've had DailyNest for three weeks. It's either become part "
        "of your morning or it hasn't.\n\n"
        "If it has, no action needed. The digests will keep coming.\n\n"
        "If it hasn't, reply and tell me what's missing. If it isn't "
        "right for you, settings has a cancel button.\n\n"
        "Either way, no hard feelings.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para(
            "You've had DailyNest for three weeks. It's either become "
            "part of your morning or it hasn't."
        )
        + _para(
            "If it has, no action needed. The digests will keep coming."
        )
        + _para(
            "If it hasn't, reply and tell me what's missing. If it isn't "
            "right for you, settings has a cancel button."
        )
        + _para("Either way, no hard feelings.", margin='24px')
        + _signoff_alix()
    )

    return {
        'subject': 'Still finding it useful?',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_6(greeting: str) -> dict:
    """Day 28. Light retention email teaching the watched-senders feature."""
    text_body = (
        f"{greeting}\n\n"
        "You can add a sender DailyNest doesn't recognize as a watched "
        "sender, and the next digest will include them.\n\n"
        "Coaches who email from personal Gmail. The class parent "
        "organizing the teacher gift. The pediatrician's office that "
        "sends from a different address than the portal. All add-able.\n\n"
        "Watched senders live here: https://dailynest.io/settings\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para(
            "You can add a sender DailyNest doesn't recognize as a "
            "watched sender, and the next digest will include them."
        )
        + _para(
            "Coaches who email from personal Gmail. The class parent "
            "organizing the teacher gift. The pediatrician's office that "
            "sends from a different address than the portal. All add-able."
        )
        + _cta_button("https://dailynest.io/settings", "Open Settings")
        + _signoff_alix(margin_top='8px')
    )

    return {
        'subject': 'One more thing DailyNest does',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_7(greeting: str) -> dict:
    """Day 10. PDF upload feature announcement. Added May 1, 2026 when
    we shipped /upload. Slotted between drip 3 (one week in) and drip 4
    (day 14 conversion ask) — far enough into the trial that the user
    has seen the digest cadence and is ready to think about adding their
    own data."""
    text_body = (
        f"{greeting}\n\n"
        "You probably have a school year calendar (or a camp schedule, "
        "or an activity flyer) sitting in a PDF somewhere. Now you can "
        "drop it into DailyNest.\n\n"
        "We use AI to read the file and pull every dated event out. You "
        "review the list — uncheck what you don't need, edit titles "
        "inline if you want — and the ones you keep land in your "
        "DailyNest timeline. They'll show up in your daily digests "
        "under \"Coming up this week\" and \"Looking ahead\" so you "
        "stop having to look them up.\n\n"
        "Try it: https://dailynest.io/upload\n\n"
        "Free for all users. PDFs only for now — photo support is "
        "coming.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para(
            "You probably have a school year calendar (or a camp schedule, "
            "or an activity flyer) sitting in a PDF somewhere. Now you "
            "can drop it into DailyNest."
        )
        + _para(
            "We use AI to read the file and pull every dated event out. "
            "You review the list — uncheck what you don't need, edit "
            "titles inline if you want — and the ones you keep land in "
            "your DailyNest timeline. They'll show up in your daily "
            "digests under <strong>Coming up this week</strong> and "
            "<strong>Looking ahead</strong>, so you stop having to look "
            "them up."
        )
        + _cta_button("https://dailynest.io/upload", "Upload a PDF")
        + _para(
            "Free for all users. PDFs only for now &mdash; photo support is coming.",
            margin='24px',
        )
        + _signoff_alix()
    )

    return {
        'subject': 'Drop a PDF, skip the typing',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_8(greeting: str) -> dict:
    """Day 2 — quick tour of DailyNest. Four numbered asks (recipients,
    kid info, dashboard, PDF upload) plus a Saturday recap heads-up.
    Slotted at day 2 so the user sees the broader tour BEFORE the
    focused settings nudge in drip 2 (day 3)."""
    text_body = (
        f"{greeting}\n\n"
        "You've gotten a couple of digests now. A few things that make "
        "DailyNest work better for your family:\n\n"
        "1. Add a co-parent, caregiver, or grandparent. They'll get the "
        "same daily digest you do, no setup on their end.\n"
        "    https://dailynest.io/settings/recipients\n\n"
        "2. Fill in details about your kids. School name, class, "
        "activities, allergies. The more we know, the more accurately "
        "we route emails to the right kid.\n"
        "    https://dailynest.io/settings/children\n\n"
        "3. Open your dashboard. Each kid has their own running timeline "
        "of moments — field trips, teachers, friends mentioned. The "
        "longer DailyNest runs, the richer their record gets.\n"
        "    https://dailynest.io/dashboard\n\n"
        "4. Got a school calendar PDF? Drop it in. We pull every dated "
        "event into your timeline so they show up in upcoming digests.\n"
        "    https://dailynest.io/upload\n\n"
        "PS: A Saturday weekly recap is launching soon — every Saturday "
        "your digest will look like a magazine-style summary of what "
        "your kids' teachers shared that week. You'll see it land "
        "naturally; nothing you need to do.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para(
            "You've gotten a couple of digests now. A few things that "
            "make DailyNest work better for your family:"
        )
        + _para(
            "<strong>1. Add a co-parent, caregiver, or grandparent.</strong> "
            "They'll get the same daily digest you do, no setup on their end. "
            "<a href=\"https://dailynest.io/settings/recipients\" "
            "style=\"color:#4A7AE5;text-decoration:none;font-weight:700;\">"
            "Add a recipient &rarr;</a>"
        )
        + _para(
            "<strong>2. Fill in details about your kids.</strong> "
            "School name, class, activities, allergies. The more we know, "
            "the more accurately we route emails to the right kid. "
            "<a href=\"https://dailynest.io/settings/children\" "
            "style=\"color:#4A7AE5;text-decoration:none;font-weight:700;\">"
            "Open Family settings &rarr;</a>"
        )
        + _para(
            "<strong>3. Open your dashboard.</strong> Each kid has their "
            "own running timeline of moments &mdash; field trips, teachers, "
            "friends mentioned. The longer DailyNest runs, the richer "
            "their record gets. "
            "<a href=\"https://dailynest.io/dashboard\" "
            "style=\"color:#4A7AE5;text-decoration:none;font-weight:700;\">"
            "Open dashboard &rarr;</a>"
        )
        + _para(
            "<strong>4. Got a school calendar PDF?</strong> Drop it in. "
            "We pull every dated event into your timeline so they show "
            "up in upcoming digests. "
            "<a href=\"https://dailynest.io/upload\" "
            "style=\"color:#4A7AE5;text-decoration:none;font-weight:700;\">"
            "Upload a PDF &rarr;</a>"
        )
        + _para(
            "<em style=\"color:#7C7C8A;\">PS: A Saturday weekly recap is "
            "launching soon &mdash; every Saturday your digest will look "
            "like a magazine-style summary of what your kids' teachers "
            "shared that week. You'll see it land naturally; nothing you "
            "need to do.</em>",
            margin='28px',
        )
        + _signoff_alix()
    )

    return {
        'subject': 'A quick tour of DailyNest',
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }


def _drip_9(greeting: str) -> dict:
    """Day 5 — On Deck intro for solo digest readers. Gated to users
    with zero co-parent recipients (get_drip_email returns None when
    has_recipients=True). Anonymized story drawn from a real customer
    incident."""
    text_body = (
        f"{greeting}\n\n"
        "Quick story.\n\n"
        "A DailyNest user texted me this weekend: her husband forgot he "
        "was supposed to take their son to a birthday party. He'd made "
        "other plans. They'd both gotten the briefing. They'd both seen "
        "the invite. But somehow the remembering still landed on her.\n\n"
        "That's the part of parenting we don't talk about enough — the "
        "mental load of being the one who keeps track of everything. "
        "Sharing the calendar isn't the same as sharing the weight.\n\n"
        "On Deck is the part of DailyNest that helps with that.\n\n"
        "Add a co-parent, a sitter, a grandparent — anyone who helps run "
        "your week. They'll get the same briefing in their own inbox. "
        "No app. No account. Then tap \"Who's on deck?\" next to any "
        "event in your briefing and pick a name. Tomorrow's briefing "
        "shows the plan to both of you, with names attached.\n\n"
        "Names on every event. A quiet end to \"I thought you had it.\"\n\n"
        "Add someone to your briefing: https://dailynest.io/settings/recipients\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para("Quick story.")
        + _para(
            "A DailyNest user texted me this weekend: her husband forgot "
            "he was supposed to take their son to a birthday party. He'd "
            "made other plans. They'd both gotten the briefing. They'd "
            "both seen the invite. <em style=\"color:#4A7AE5;font-style:italic;\">"
            "But somehow the remembering still landed on her.</em>"
        )
        + _para(
            "That's the part of parenting we don't talk about enough — "
            "the mental load of being the one who keeps track of "
            "everything. Sharing the calendar isn't the same as sharing "
            "the weight."
        )
        + _para(
            "<strong>On Deck</strong> is the part of DailyNest that "
            "helps with that."
        )
        + _para(
            "Add a co-parent, a sitter, a grandparent — anyone who helps "
            "run your week. They'll get the same briefing in their own "
            "inbox. Then tap <em style=\"color:#4A7AE5;font-style:italic;\">"
            "\"Who's on deck?\"</em> next to any event and pick a name. "
            "Tomorrow's briefing shows the plan to both of you, with "
            "names attached."
        )
        + _cta_button(
            "https://dailynest.io/settings/recipients",
            "Add someone to your briefing"
        )
        + _para(
            "<em style=\"color:#7C7C8A;\">Names on every event. A quiet "
            "end to \"I thought you had it.\"</em>",
            margin='8px',
        )
        + _signoff_alix()
    )

    return {
        'subject': "On Deck — for the parent who's tired of being the planner",
        'text_body': text_body,
        'html_body': _branded_shell(content),
    }
