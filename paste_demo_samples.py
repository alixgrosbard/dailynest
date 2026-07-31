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

WE SHOW HER THE EMAIL. That is the actual argument: the wall of prose she
would otherwise have to read, next to the one line she needed. Rows she
cannot check against anything are a claim, not proof.

DATES ARE RE-ANCHORED IN BOTH, FROM ONE ANCHOR. A fixture minted in July
is all past dates by September, and build_rows correctly drops past
dates, so the sample would quietly empty itself out. So every date shifts
forward by a whole number of WEEKS (whole weeks, so "Visiting Day is
Sunday" stays a Sunday).

The catch: if only the ROWS shifted, the email would say August 9 while
the row said September 13, and showing both would make that a visible
lie. So dates in the email body are TOKENS relative to the sample's
base_date, and the same integer shift moves the base_date and the frozen
row dates in one operation. The email and the rows cannot disagree by
construction, and a test pins it rather than trusting it
(tests/test_paste_demo_samples.py TestEmailAndRowsAgree).

Only the calendar anchor moves. Which items exist, what they are called,
who they belong to, and the spacing between them are exactly what the
parser returned.
"""

import json
import os
import re
from datetime import datetime, timedelta

FIXTURES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             'paste_demo_fixtures.json')


def live_paste_enabled() -> bool:
    """Second gate, on top of PASTE_DEMO_ENABLED: does the "paste your own"
    affordance exist at all? Default OFF so we can ship samples-only.
    Read at call time, same idiom as everything else here."""
    v = (os.environ.get('PASTE_DEMO_LIVE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# The corpus.
#
# EVERY ONE OF THESE IS COMPOSED. Not one is a real email from a real
# family's inbox. Every school, camp, venue, street, and person in them is
# invented for this page, checked against the repo so it collides with
# nothing we already use. These get published on a public marketing page
# whose entire pitch is that we are careful with a mother's inbox, so a
# real school's mail appearing here would be the most expensive
# contradiction available to us. If you add a sample, compose it.
#
# Chosen for the audience (kids 5-12, suburban school/camp/activity mail),
# for having several dated items plus a real to-do, and for NOT containing
# a per-child conditional (the Group A/B class that just failed).
#
# DATES ARE TOKENS: {{OFFSET|FORMAT}}, offset in days from base_date.
#   full -> "Sunday, August 9"    md -> "August 9"    dow -> "Sunday"
# base_date is a real calendar date, so the weekday words are true; the
# whole-week shift keeps them true forever. Never hardcode a date in the
# body — test_no_hardcoded_dates_in_any_sample fails if you do, because a
# literal would sit still while everything around it moved.
SAMPLES = [
    {
        'key': 'camp_week',
        'label': 'A camp week-ahead email',
        'blurb': 'Four dates and a form, buried in a friendly newsletter.',
        'base_date': '2026-08-03',          # a Monday
        'source_template': (
            "Wrenfield Day Camp\n"
            "Week 5 News\n\n"
            "Hi families,\n\n"
            "What a week. The Frogs group finished their raft and it even "
            "floated, mostly. Photos are up in the parent portal.\n\n"
            "Looking ahead:\n\n"
            "Visiting Day is {{+6|full}}. Gates open at 10:00 and we ask "
            "that you park in the lower lot.\n\n"
            "Color War breaks {{+8|full}}. Campers should wear white.\n\n"
            "{{+10|full}} is our overnight for Frogs and Herons. Pickup is "
            "{{+11|dow}} morning at the usual time.\n\n"
            "Last day of camp is {{+18|full}}.\n\n"
            "One thing we need from you: the updated medication form is due "
            "back to the health office by {{+0|full}}. Campers without a "
            "form on file cannot attend the overnight.\n\n"
            "See you at drop-off,\n"
            "The Wrenfield Team"),
    },
    {
        'key': 'birthday_invite',
        'label': 'A birthday invite',
        'blurb': 'The party, the RSVP, and the date it actually is.',
        'base_date': '2026-09-12',          # a Saturday
        'source_template': (
            "You're invited!\n\n"
            "Maya is turning 8 and we would love for Ella to celebrate "
            "with us.\n\n"
            "{{+0|full}}\n"
            "2:00 - 4:00 pm\n"
            "The Pottery Loft, 12 Larkspur Lane\n\n"
            "We'll be throwing pots and eating cake, in that order. Wear "
            "something that can get messy.\n\n"
            "Please RSVP by {{-4|full}} so we can give the studio a final "
            "count. Just reply to this email.\n\n"
            "Thank you!\n"
            "Dana (Maya's mom)"),
    },
    {
        'key': 'school_week',
        'label': 'A school week-ahead note',
        'blurb': 'Picture day, an early dismissal, and a permission slip.',
        'base_date': '2026-09-16',          # a Wednesday
        'source_template': (
            "Brightwater Elementary\n"
            "The Week Ahead\n\n"
            "Good afternoon, families.\n\n"
            "A few things to put on your calendar for the coming week.\n\n"
            "Picture day is {{+0|full}}. Order envelopes went home in "
            "backpacks on Friday; you can also order online.\n\n"
            "{{+1|full}} is a half day. Dismissal is at 12:15 for staff "
            "development. There is no afternoon bus.\n\n"
            "The second grade walking trip to the town library is "
            "{{+2|full}}. Students should bring a water bottle and wear "
            "sneakers.\n\n"
            "Permission slips for the library trip are due back to your "
            "child's teacher by {{+0|full}}.\n\n"
            "Warmly,\n"
            "The Main Office"),
    },
]

SAMPLES_BY_KEY = {s['key']: s for s in SAMPLES}

TOKEN_RE = re.compile(r'\{\{([+-]?\d+)\|(\w+)\}\}')

# Any month-name date left in a rendered body. Used by the corpus test to
# catch a hardcoded date someone typed instead of a token — the one thing
# that could sit still while the rest of the sample moved.
LITERAL_DATE_RE = re.compile(
    r'\b(?:January|February|March|April|May|June|July|August|September|'
    r'October|November|December)\s+\d{1,2}\b')

_FORMATS = {
    'full': '%A, %B %-d',      # Sunday, August 9
    'md': '%B %-d',            # August 9
    'dow': '%A',               # Sunday
}


def _token_date(base_date, offset_days):
    return (datetime.strptime(base_date, '%Y-%m-%d')
            + timedelta(days=int(offset_days)))


def concretize(sample, shift_days=0):
    """The email body as a reader sees it, with every date token resolved
    against base_date + shift_days."""
    base = sample['base_date']

    def _sub(m):
        d = _token_date(base, int(m.group(1)) + shift_days)
        fmt = _FORMATS.get(m.group(2))
        if not fmt:                       # unknown format: fail loudly-ish
            return m.group(0)
        return d.strftime(fmt)
    return TOKEN_RE.sub(_sub, sample['source_template'])


def body_dates(sample, shift_days=0):
    """ISO dates every token in this body resolves to. The set the rendered
    rows must live inside — see TestEmailAndRowsAgree."""
    out = set()
    for m in TOKEN_RE.finditer(sample['source_template']):
        out.add(_token_date(sample['base_date'],
                            int(m.group(1)) + shift_days).strftime('%Y-%m-%d'))
    return out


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


# 52 weeks. A whole number of WEEKS so weekday words stay true ("Visiting
# Day is Sunday" is still a Sunday), and a whole number of YEARS-ish so the
# SEASON stays true too. Shifting by bare weeks was the first version and
# it put a summer camp's "Last day of camp" in April, which quietly
# undercuts the sample it was meant to protect. 364 keeps both; it drifts
# about 1.2 days earlier per year, which stays in season for decades.
SHIFT_QUANTUM_DAYS = 364


def week_shift_days(parsed, today_iso):
    """Days to add so the EARLIEST dated item lands on or after today,
    in whole SHIFT_QUANTUM_DAYS steps. Zero when the fixture is already in
    the future."""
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
    q = SHIFT_QUANTUM_DAYS
    return ((behind + q - 1) // q) * q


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
    # ONE shift, applied to the email body and the frozen rows together.
    # Splitting this is the only way the two can disagree, so they are
    # computed here and nowhere else.
    shift = week_shift_days(parsed, today_iso)
    shifted = shift_parsed(parsed, shift)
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
        # She reads this next to the rows. Same shift, same anchor.
        'source_text': concretize(sample, shift),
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
        # Mint at shift 0, i.e. against base_date, so the frozen dates and
        # the body tokens share one origin. Render then moves both.
        text = concretize(s, 0)
        parsed = paste_demo.parse_pasted_text(text,
                                              parser_factory=parser_factory)
        parsed = {k: v for k, v in parsed.items()
                  if k != paste_demo.ERROR_KEY}
        minted[s['key']] = {
            # verified stays FALSE until a human has read the rows and
            # said so. sample_payload refuses to render anything else.
            'verified': False,
            'minted_at': datetime.utcnow().strftime('%Y-%m-%d'),
            'base_date': s['base_date'],
            'source_label': paste_demo.source_label(text),
            'parsed': parsed,
        }
    return {'samples': minted}
