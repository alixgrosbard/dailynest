"""Pre-baked sample emails for /try.

WHY THIS EXISTS. The founder deployed the live-paste demo and tested it
with a real Pre-K transition-schedule email. The email said plainly that
her child was in GROUP A; we returned the schedule for both Group A and
Group B. One wrong answer at first contact is the most expensive failure
in this funnel, so live paste stops being the first thing a stranger
sees. She taps a sample instead and gets a result that is instant, free,
and cannot fail.

WHAT A FIXTURE IS. Not a mockup. Each sample's rows are the REAL output
of the REAL parser over the source email, captured once and frozen. Mint
them with scripts/mint_paste_demo_samples.py (or the admin endpoint
/admin/paste-demo/mint-samples, which runs the same code server-side
where the API key lives), read the result, and only then commit it. If a
sample parses badly the answer is a different sample, never a hand-edited
fixture — the entire value here is that what she sees is output we
verified rather than output we wrote.

FAILS CLOSED. A sample with no verified fixture does not render. There is
no code path that shows invented rows.

DATES ARE RE-ANCHORED, NOT REWRITTEN. A fixture minted in July would be
all past dates by September, and build_rows correctly drops past dates,
so the sample would empty itself out. Every date shifts forward by a
whole number of WEEKS, the smallest that puts the earliest item in the
future. Whole weeks so "Field trip Friday" is still a Friday. This moves
the calendar anchor only: which items exist, what they are called, who
they belong to, and the spacing between them are exactly what the parser
returned.
"""

import json
import os
from datetime import datetime, timedelta

FIXTURES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             'paste_demo_fixtures.json')


def live_paste_enabled() -> bool:
    """Second gate, on top of PASTE_DEMO_ENABLED: does the "paste your own"
    affordance exist at all? Default OFF so we can ship samples-only.
    Read at call time, same idiom as everything else here."""
    v = (os.environ.get('PASTE_DEMO_LIVE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# The corpus. Source text lives HERE, next to the card copy, so anyone can
# re-derive a fixture from the same input that produced it.
#
# Chosen for the audience (kids 5-12, suburban school/camp/activity mail),
# for having several dated items plus a real to-do, and for NOT containing
# a per-child conditional (the Group A/B class that just failed).
SAMPLES = [
    {
        'key': 'camp_week',
        'label': 'A camp week-ahead email',
        'blurb': 'Four dates and a form, buried in a friendly newsletter.',
        'source_text': (
            "Hollow Creek Day Camp\n"
            "Week 5 News\n\n"
            "Hi families,\n\n"
            "What a week. The Frogs group finished their raft and it even "
            "floated, mostly. Photos are up in the parent portal.\n\n"
            "Looking ahead:\n\n"
            "Visiting Day is Sunday, August 9. Gates open at 10:00 and we "
            "ask that you park in the lower lot.\n\n"
            "Color War breaks Tuesday, August 11. Campers should wear white.\n\n"
            "Thursday, August 13 is our overnight for Frogs and Herons. "
            "Pickup is Friday morning at the usual time.\n\n"
            "Last day of camp is Friday, August 21.\n\n"
            "One thing we need from you: the updated medication form is due "
            "back to the health office by Monday, August 3. Campers without "
            "a form on file cannot attend the overnight.\n\n"
            "See you at drop-off,\n"
            "The Hollow Creek Team"),
    },
    {
        'key': 'birthday_invite',
        'label': 'A birthday invite',
        'blurb': 'The party, the RSVP, and the date it actually is.',
        'source_text': (
            "You're invited!\n\n"
            "Maya is turning 8 and we would love for Ella to celebrate "
            "with us.\n\n"
            "Saturday, September 13\n"
            "2:00 - 4:00 pm\n"
            "The Clay Studio, 44 Sycamore Ave\n\n"
            "We'll be throwing pots and eating cake, in that order. Wear "
            "something that can get messy.\n\n"
            "Please RSVP by Tuesday, September 9 so we can give the studio "
            "a final count. Just reply to this email.\n\n"
            "Thank you!\n"
            "Dana (Maya's mom)"),
    },
    {
        'key': 'school_week',
        'label': 'A school week-ahead note',
        'blurb': 'Picture day, an early dismissal, and a permission slip.',
        'source_text': (
            "Maple Grove Elementary\n"
            "The Week Ahead\n\n"
            "Good afternoon, families.\n\n"
            "A few things to put on your calendar for the coming week.\n\n"
            "Picture day is Wednesday, September 17. Order envelopes went "
            "home in backpacks on Friday; you can also order online.\n\n"
            "Thursday, September 18 is a half day. Dismissal is at 12:15 "
            "for staff development. There is no afternoon bus.\n\n"
            "The second grade walking trip to the town library is Friday, "
            "September 19. Students should bring a water bottle and wear "
            "sneakers.\n\n"
            "Permission slips for the library trip are due back to your "
            "child's teacher by Wednesday, September 17.\n\n"
            "Warmly,\n"
            "The Main Office"),
    },
]

SAMPLES_BY_KEY = {s['key']: s for s in SAMPLES}


def load_fixtures(path=None):
    """Frozen minted output, keyed by sample key. {} when the file is
    missing or unreadable — which renders no samples, on purpose."""
    try:
        with open(path or FIXTURES_PATH, encoding='utf-8') as f:
            data = json.load(f) or {}
    except Exception as e:                                   # noqa: BLE001
        print(f"[paste-demo-samples] no fixtures loaded: "
              f"{type(e).__name__}: {e}")
        return {}
    return data.get('samples') or {}


def _iso_dates(parsed):
    out = []
    for key, field in (('events', 'date'), ('action_items', 'deadline'),
                       ('schedule_changes', 'date'),
                       ('items_to_bring', 'date_needed')):
        for it in (parsed or {}).get(key) or []:
            if isinstance(it, dict):
                d = str(it.get(field) or '')[:10]
                if len(d) == 10:
                    out.append(d)
    return out


def week_shift_days(parsed, today_iso):
    """Whole weeks to add so the EARLIEST dated item lands on or after
    today. Zero when the fixture is already in the future."""
    dates = sorted(_iso_dates(parsed))
    if not dates:
        return 0
    try:
        earliest = datetime.strptime(dates[0], '%Y-%m-%d').date()
        today = datetime.strptime(today_iso[:10], '%Y-%m-%d').date()
    except Exception:                                        # noqa: BLE001
        return 0
    if earliest >= today:
        return 0
    behind = (today - earliest).days
    return ((behind + 6) // 7) * 7


def shift_parsed(parsed, days):
    """Move every date forward by `days`, leaving everything else alone."""
    if not days:
        return parsed
    out = {}
    for key, field in (('events', 'date'), ('action_items', 'deadline'),
                       ('schedule_changes', 'date'),
                       ('items_to_bring', 'date_needed')):
        items = []
        for it in (parsed or {}).get(key) or []:
            if not isinstance(it, dict):
                continue
            it = dict(it)
            raw = str(it.get(field) or '')
            if len(raw) >= 10:
                try:
                    d = datetime.strptime(raw[:10], '%Y-%m-%d')
                    it[field] = ((d + timedelta(days=days)).strftime(
                        '%Y-%m-%d') + raw[10:])
                except Exception:                            # noqa: BLE001
                    pass
            items.append(it)
        out[key] = items
    return out


def sample_payload(key, fixtures=None, today_iso=None):
    """One sample, ready for the page: card copy plus real digest rows.

    None when the sample has no verified fixture or the fixture yields no
    rows — the caller drops it rather than showing an empty card.
    """
    import paste_demo

    sample = SAMPLES_BY_KEY.get(key)
    if not sample:
        return None
    fx = (fixtures if fixtures is not None else load_fixtures()).get(key)
    if not fx or not fx.get('verified'):
        return None
    parsed = fx.get('parsed') or {}
    if today_iso is None:
        from time_utils import today_iso as _today
        today_iso = _today('America/New_York')
    shifted = shift_parsed(parsed, week_shift_days(parsed, today_iso))
    rows = paste_demo.build_rows(shifted, today_iso=today_iso)
    if not rows:
        print(f"[paste-demo-samples] {key}: fixture produced no rows, "
              f"dropping the card")
        return None
    shown = rows[:paste_demo.MAX_ROWS]
    return {
        'key': key,
        'label': sample['label'],
        'blurb': sample['blurb'],
        'source_label': fx.get('source_label') or '',
        'rows': shown,
        'count': len(rows),
        'shown': len(shown),
        'more': len(rows) - len(shown),
    }


def available_samples(fixtures=None, today_iso=None):
    """Every sample we can honestly render, in corpus order."""
    fx = load_fixtures() if fixtures is None else fixtures
    out = []
    for s in SAMPLES:
        payload = sample_payload(s['key'], fixtures=fx, today_iso=today_iso)
        if payload:
            out.append(payload)
    return out


def mint(parser_factory=None, only=None):
    """Run the samples through the REAL parser and return fixture JSON.

    Deliberately does not write anything: a human reads the output and
    decides whether it is good enough to freeze. Used by both
    scripts/mint_paste_demo_samples.py and the admin endpoint.
    """
    import paste_demo

    minted = {}
    for s in SAMPLES:
        if only and s['key'] != only:
            continue
        parsed = paste_demo.parse_pasted_text(s['source_text'],
                                              parser_factory=parser_factory)
        parsed = {k: v for k, v in parsed.items()
                  if k != paste_demo.ERROR_KEY}
        minted[s['key']] = {
            # verified stays FALSE until a human has read the rows and
            # said so. sample_payload refuses to render anything else.
            'verified': False,
            'minted_at': datetime.utcnow().strftime('%Y-%m-%d'),
            'source_label': paste_demo.source_label(s['source_text']),
            'parsed': parsed,
        }
    return {'samples': minted}
