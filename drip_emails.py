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
                   has_recipients: bool = False) -> dict:
    """
    Return the drip email template for the given drip number.

    drip_number: int 1-6. When drip_number == 4, the `has_recipients`
    flag selects between the conversion ask (4) and the alt reflection
    email (4_alt) per Luckie's runtime branch.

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
        return _drip_2(greeting)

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

    return None


# ============ EMAIL SHELL ============


def _branded_shell(content_html: str) -> str:
    """Wrap drip body content in the v2 branded email shell."""
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: 'Nunito', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {_BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {_BLUE};">Daily</span><span style="color: {_CORAL};">Nest</span></span>
</td></tr>

<!-- Main content -->
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {_CORAL}; border-radius: 14px; padding: 28px 24px;">
{content_html}
    </td></tr>
    </table>
</td></tr>

<!-- Footer -->
<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 8px 20px;">
    <span style="font-size: 12px; font-weight: 700; color: {_BLUE};">Daily</span><span style="font-size: 12px; font-weight: 700; color: {_CORAL};">Nest</span>
    <span style="font-size: 12px; color: {_TEXT_MUTE};"> &middot; Your daily parent briefing</span>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 8px;">
        <a href="https://dailynest.io/settings" style="color: #C7C7CC; text-decoration: underline;">Manage preferences</a>
        <span style="margin: 0 4px;">&middot;</span>
        <a href="https://dailynest.io/unsubscribe" style="color: #C7C7CC; text-decoration: underline;">Unsubscribe</a>
    </div>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""


def _greeting_block(greeting: str) -> str:
    return f"""        <div style="font-size: 20px; font-weight: 700; color: {_INK}; margin-bottom: 16px;">
            {greeting}
        </div>
"""


def _para(text: str, margin: str = '16px') -> str:
    return f"""        <div style="font-size: 15px; line-height: 1.7; color: {_TEXT}; margin-bottom: {margin};">
            {text}
        </div>
"""


def _signoff_alix(margin_top: str = '24px') -> str:
    """Just 'Alix' on its own line, per Luckie's voice rules."""
    return f"""        <div style="font-size: 14px; line-height: 1.6; color: {_TEXT}; margin-top: {margin_top};">
            <span style="font-weight: 600;">Alix</span>
        </div>
"""


def _cta_button(href: str, label: str) -> str:
    return f"""        <div style="text-align: center; margin: 8px 0 24px;">
            <a href="{href}" style="display: inline-block; background-color: {_BLUE}; color: #FFFFFF; font-size: 15px; font-weight: 600; padding: 12px 28px; border-radius: 8px; text-decoration: none;">{label}</a>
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


def _drip_2(greeting: str) -> dict:
    """Day 3. Two settings most people change in week one (folds in the
    old standalone customization nudge)."""
    text_body = (
        f"{greeting}\n\n"
        "You've gotten a few digests now. Two things that make them sharper:\n\n"
        "Add your kids' names. DailyNest will skip other families' kids "
        "who show up in class threads.\n\n"
        "Tell DailyNest what to watch for. Allergies, permission slips, "
        "Coach Miller's emails, whatever you don't want to miss.\n\n"
        "Both take about thirty seconds: https://dailynest.io/settings\n\n"
        "If the digests already feel right, ignore this.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    content = (
        _greeting_block(greeting)
        + _para("You've gotten a few digests now. Two things that make them sharper:")
        + _para(
            "<strong>Add your kids' names.</strong> DailyNest will skip "
            "other families' kids who show up in class threads."
        )
        + _para(
            "<strong>Tell DailyNest what to watch for.</strong> Allergies, "
            "permission slips, Coach Miller's emails, whatever you don't "
            "want to miss."
        )
        + _cta_button("https://dailynest.io/settings", "Open Settings")
        + _para("If the digests already feel right, ignore this.", margin='24px')
        + _signoff_alix()
    )

    return {
        'subject': 'Two settings most people change in week one',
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
        "Most people don't find this until month three: you can add a "
        "sender DailyNest doesn't recognize as a watched sender, and the "
        "next digest will include them.\n\n"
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
            "Most people don't find this until month three: you can add "
            "a sender DailyNest doesn't recognize as a watched sender, "
            "and the next digest will include them."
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
