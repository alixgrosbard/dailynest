"""Digest 2.0 format lock.

The 7am email Alix called about 80% excellent
(`tests/fixtures/oneshot_2026_08_14/alix_7am.html`) is the format.
Every 2.0 render — live send, shadow, preview, admin test — must look
like that letter: white page, "Your daily briefing.", Today / Tomorrow /
Later, then To do, + Calendar / Hide / See email.

Callers have been forgetting the layout flags, so test sends sometimes
drifted to cream / On your list / Coming Up / Who's got it. This module
is the guarantee:

1. `stamp_oneshot_sender` pins the flags. `_generate_html_v2` calls it
   whenever the send is 2.0, so a forgotten caller cannot ship the old
   page.
2. `lint_oneshot_html` reads the bytes that would actually send. Live
   and shadow refuse to mail a drifted letter.

Sunset: when 2.0 is the only renderer, the stamp becomes default init.
The lint stays as the send-time net. Not a flag — 2.0 either looks like
7am or it does not go out.
"""

import re


class OneshotFormatError(ValueError):
    """2.0 HTML drifted from the 7am format. Do not send it."""

    def __init__(self, violations):
        self.violations = list(violations or [])
        super().__init__(format_violations_text(self.violations))


def stamp_oneshot_sender(sender):
    """Pin the 7am layout flags on a DigestSender. Safe to call twice."""
    sender._use_v2_layout = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._force_todo_surface = True
    sender._force_static_digest_body = True
    return sender


def format_violations_text(violations):
    if not violations:
        return ''
    return '; '.join(
        f"{v.get('rule')}: {v.get('detail')}" for v in violations)


def lint_oneshot_html(html):
    """Return violation dicts for drifted 2.0 HTML. Empty = the 7am format.

    Pure: no DB, no clock. Never raises — a lint that trips over itself
    returns whatever it found, so the lock cannot crash a send by accident.
    """
    out = []
    try:
        _lint_oneshot_html(html or '', out)
    except Exception as e:
        out.append({
            'rule': 'F0_LINT_CRASH',
            'detail': f'{type(e).__name__}: {e}',
        })
    return out


def _lint_oneshot_html(html, out):
    if not html.strip():
        out.append({'rule': 'F0_EMPTY', 'detail': '2.0 HTML is empty'})
        return

    # White page, not cream. The 7am letter sets this on <body>.
    if 'background:#FFFFFF' not in html:
        out.append({
            'rule': 'F1_WHITE_PAGE',
            'detail': 'page is not white (missing background:#FFFFFF)',
        })
    # Cream on the PAGE (body / outer wrapper) is the old layout. Cards
    # and pills also use tints; only the body background is the tell.
    if re.search(
            r'<body\b[^>]*background:#FDF8F3', html, re.IGNORECASE):
        out.append({
            'rule': 'F1_CREAM_PAGE',
            'detail': 'page background is cream — that is the old letter',
        })

    if 'Your daily briefing' not in html:
        out.append({
            'rule': 'F2_HERO',
            'detail': 'missing "Your daily briefing" hero',
        })

    forbidden = (
        ('On your list', 'F3_ON_YOUR_LIST',
         'old to-do label "On your list"'),
        ("Who's got it", 'F4_WHOS_GOT_IT',
         'old "Who\'s got it" button'),
        ('Coming Up</div>', 'F5_COMING_UP',
         'old "Coming Up" section'),
        ('Clear until', 'F7_CLEAR_UNTIL',
         'guessed "Clear until" hero — 2.0 is a fixed briefing'),
        ('To do:</span>', 'F8_NESTED_TODO',
         'to-do nested under an event row'),
        ('>Dismiss<', 'F9_DISMISS_LABEL',
         'old Dismiss label — 2.0 says Hide'),
        ('>Edit<', 'F10_EDIT_LABEL',
         'old Edit button — 2.0 dropped it'),
    )
    for needle, rule, detail in forbidden:
        if needle in html:
            out.append({'rule': rule, 'detail': detail})

    cal_at = _first_index(html, ('>Today<', '>Tomorrow<', '>Later<'))
    todo_at = html.lower().find('>to do')
    if cal_at != -1 and todo_at != -1 and not (cal_at < todo_at):
        out.append({
            'rule': 'F11_CALENDAR_FIRST',
            'detail': 'To do appeared before Today/Tomorrow/Later',
        })

    # Dated rows keep + Calendar and See email. Hide needs a stored row
    # id (live) or a dummy link (shadow). An un-persisted preview can
    # have Calendar without Hide — that is not the old letter.
    if '+ Calendar' in html and 'See email' not in html:
        out.append({
            'rule': 'F13_SEE_EMAIL',
            'detail': 'calendar rows are missing See email',
        })


def _first_index(html, needles):
    found = [html.find(n) for n in needles]
    hits = [i for i in found if i != -1]
    return min(hits) if hits else -1
