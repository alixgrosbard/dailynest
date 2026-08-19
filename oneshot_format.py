"""Digest 2.0 format lock.

The bar is Alix's 7am letter (tests/fixtures/oneshot_2026_08_14/alix_7am.html):
white page, "Your daily briefing.", calendar then To do, no On-your-list,
no Who's-got-it, no Coming Up section.

Callers used to stamp five force-flags by hand. Miss one — especially
leaving `_render_variant` at its default `prod` — and `_is_refresh()`
stayed False, so a 2.0 test send looked like the old letter. Stamp here.
Check the HTML after render so a future path cannot quietly drift.
"""


# Strings that never appear in the 7am letter. `Coming Up</div>` is the
# old section header (the 7am letter says Later / Today / Tomorrow).
_FORBIDDEN = (
    ('On your list', 'standing list still says On your list'),
    ("Who's got it", "Who's got it chip is not in the 7am format"),
    ('Coming Up</div>', 'Coming Up section leaked (7am uses Later)'),
    ('Your first one', 'first-digest hero leaked'),
    ('Clear until', 'quiet-day copy leaked into the hero'),
    ('background:#FDF8F3', 'cream page (7am is white)'),
    ('To do:</span>', 'nested To do subtitle under an event'),
)


def stamp_live_format(sender):
    """Pin a DigestSender to the 7am layout. Does not set live vs shadow."""
    sender._use_v2_layout = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._force_todo_surface = True
    sender._force_static_digest_body = True
    return sender


def format_drift(html):
    """Why this HTML is not the 7am letter. Empty list = it matches."""
    if not html:
        return ['empty html']
    issues = []
    for needle, why in _FORBIDDEN:
        if needle in html:
            issues.append(why)
    if 'background:#FFFFFF' not in html:
        issues.append('missing white page background')
    if 'Your daily briefing' not in html:
        issues.append('missing Your daily briefing hero')
    return issues


def log_format_drift(html, where=''):
    """Print drift on a 2.0 render. Never raises — a log is not a hold."""
    issues = format_drift(html)
    if issues:
        tag = where or 'render'
        print(f'[oneshot-format] DRIFT {tag}: {"; ".join(issues)}')
    return issues
