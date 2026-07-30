"""KID_NAME_STOPWORDS_DERIVED (default OFF) — stop using the FOUNDER's kids'
names as fleet-wide stopwords. Founder directive 2026-07-30: "do not ignore
peoples' kids names."

WHAT WAS THERE. Five render-time token-overlap comparisons in digest_sender.py
inlined `'jack', 'lucie'` into their stopword set:

    _v2_dedup_events                      (which events are duplicates)
    _v2_today_event_is_stale              (does a past row shadow a today row)
    _v2_attach_rsvp_actions_to_events     (which event an action folds into)
    _v2_hero_overlaps_shadowed_title      (is the hero line pointing at a dropped row)
    the completeness floor in _generate_html_v2   (re-add a near-term item, or not)

THE DESIGN QUESTION, ANSWERED WITH THE RULES AS THEY RUN (not with intent):

1. Is discarding a kid's name correct in these passes? For the user's OWN kids,
   YES, and it is load-bearing. Every one of these rules treats a shared long
   non-generic token as evidence that two items are the same item, and every one
   of them only ever compares two items belonging to the SAME kid. A first name
   is therefore the one token guaranteed to be shared by everything that child
   does. Left in, it manufactures sameness:
     * test_charles_family_loses_two_real_items_today  — two unrelated rows are
       merged away in the RENDERED BYTES because 'charles' pushed the overlap
       over the line.
     * test_charles_family_loses_a_schedule_change_today — the completeness
       floor, whose entire job is to stop silent omissions, judges an Early
       Dismissal already-rendered because it shares 'charles' with a swim group.
   The founder's household was immune to both. Nobody else was. So the fix is
   not to delete the subtraction, it is to derive it per user.

2. Should two items differing ONLY by kid name merge? No — and these stopword
   sets are NOT what decides that. test_cross_kid_pair_merges_for_every_family
   pins it: "Soccer practice for Jack" and "Soccer practice for Lucie" (both
   stored child='Family') merge identically for a Jack/Lucie family AND for a
   Charles/Luca family whose names were never in the literal, with the flag on
   or off. That merge comes from the 50%-with-floor-2 overlap rule in
   _v2_dedup_events, and keeping the names would not fix it (the pinned test
   shows the outcome is unchanged either way). It is reported as its own class;
   it is not this flag's, and "keep the names" would buy nothing there while
   costing the same-kid protection above.

WHAT THE FLAG CHANGES. Same subtraction, right roster: `children.name` for the
user being rendered. For the founder the derived set IS {'jack','lucie'}, so her
digest does not move by a byte (test_founder_household_bytes_do_not_move).

Flag: KID_NAME_STOPWORDS_DERIVED, read at call time. OFF = byte-identical.
"""
import ast
import datetime
import os
import re
import sys
import uuid

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_sender as ds
from digest_sender import DigestSender

FLAG = 'KID_NAME_STOPWORDS_DERIVED'
NY = pytz.timezone('America/New_York')
NOW = NY.localize(datetime.datetime(2026, 9, 8, 7, 0))      # a Tuesday
SRC = os.path.join(os.path.dirname(__file__), '..', 'digest_sender.py')


@pytest.fixture(autouse=True)
def _clean_flag():
    saved = os.environ.get(FLAG)
    os.environ.pop(FLAG, None)
    yield
    if saved is None:
        os.environ.pop(FLAG, None)
    else:
        os.environ[FLAG] = saved


def _on():
    os.environ[FLAG] = '1'


def _off():
    os.environ.pop(FLAG, None)


class _RosterDB:
    """Just enough DB for _v2_registered_kid_first_names."""

    def __init__(self, kids):
        self._kids = list(kids)

    def get_user_children(self, user_id):
        return [{'name': n} for n in self._kids]


def _bare(kids):
    """A DigestSender with a roster and nothing else (unit-level passes)."""
    s = DigestSender.__new__(DigestSender)
    s.db = _RosterDB(kids)
    s.user_id = 'u1'
    return s


# ---------------------------------------------------------------------------
# the derivation itself
# ---------------------------------------------------------------------------

def test_flag_off_is_the_exact_literal_it_replaced():
    """OFF must reproduce the old bytes, so it returns the founder-name literal
    verbatim — for every family, which is precisely the bug being flagged."""
    _off()
    for kids in (['Charles', 'Luca'], ['Jack'], [], ['Stevie']):
        assert _bare(kids)._kid_stop_tokens() == frozenset({'jack', 'lucie'})


def test_flag_on_derives_this_users_own_children():
    _on()
    assert _bare(['Charles', 'Luca'])._kid_stop_tokens() == frozenset({'charles', 'luca'})
    assert _bare(['Jack', 'Nora'])._kid_stop_tokens() == frozenset({'jack', 'nora'})
    # The founder's own household: derived == legacy, so nothing moves for her.
    assert _bare(['Jack', 'Lucie'])._kid_stop_tokens() == frozenset({'jack', 'lucie'})


def test_flag_on_uses_first_names_only():
    _on()
    assert _bare(['Charles Grosbard', 'Luca R. Grosbard'])._kid_stop_tokens() == \
        frozenset({'charles', 'luca'})


def test_flag_on_fails_open_to_no_subtraction():
    """No roster, or a DB that raises: strip nothing. An unstripped token can
    only keep two items apart, which is the safe direction."""
    _on()
    assert _bare([])._kid_stop_tokens() == frozenset()

    class _Boom:
        def get_user_children(self, user_id):
            raise RuntimeError('db down')

    s = DigestSender.__new__(DigestSender)
    s.db, s.user_id = _Boom(), 'u1'
    assert s._kid_stop_tokens() == frozenset()


def test_another_familys_items_keep_jack_and_lucie_as_real_tokens():
    """THE LEAK, at the token level. A Charles/Luca family invited to a classmate
    Jack's party had 'jack' deleted before their items were compared."""
    s = _bare(['Charles', 'Luca'])
    title = "Jack and Lucie birthday party"
    toks = set(s._v2_normalize_text(title).split())

    _off()
    assert not (toks - s._kid_stop_tokens()) & {'jack', 'lucie'}

    _on()
    s._kid_stop_tokens_cache = None
    assert {'jack', 'lucie'} <= (toks - s._kid_stop_tokens())


# ---------------------------------------------------------------------------
# site 1 — _v2_dedup_events
# ---------------------------------------------------------------------------

def _two_events(t1, t2, child='Charles', d1='2026-09-10', d2='2026-09-10'):
    return [{'title': t1, 'date': d1, 'child': child, 'id': 'e1'},
            {'title': t2, 'date': d2, 'child': child, 'id': 'e2'}]


def test_dedup_events_own_kid_name_no_longer_manufactures_a_duplicate():
    """'Charles -- Poetry Reading' vs 'Charles -- Reading Buddy Signup': one
    real shared word ('reading') is below the bar; 'charles' is what carried it
    over. The founder's family never had this because 'lucie' was stripped."""
    evs = _two_events('Charles -- Poetry Reading', 'Charles -- Reading Buddy Signup')

    _off()
    assert len(_bare(['Charles', 'Luca'])._v2_dedup_events(list(evs))) == 1

    _on()
    assert len(_bare(['Charles', 'Luca'])._v2_dedup_events(list(evs))) == 2


def test_dedup_events_founder_household_unchanged():
    evs = _two_events('Lucie -- Poetry Reading', 'Lucie -- Reading Buddy Signup',
                      child='Lucie')
    _off()
    off = [e['title'] for e in _bare(['Jack', 'Lucie'])._v2_dedup_events(list(evs))]
    _on()
    on = [e['title'] for e in _bare(['Jack', 'Lucie'])._v2_dedup_events(list(evs))]
    assert off == on == ['Lucie -- Poetry Reading', 'Lucie -- Reading Buddy Signup']


def test_dedup_events_still_collapses_a_true_duplicate():
    """The pass keeps doing its job: a genuine re-extraction of one event still
    collapses with the flag on."""
    _on()
    evs = _two_events('Charles -- Fall Soccer Practice at Ridge Field',
                      'Charles -- Fall Soccer Practice, Ridge Field')
    assert len(_bare(['Charles', 'Luca'])._v2_dedup_events(evs)) == 1


def test_cross_kid_pair_merges_for_every_family():
    """THE EVIDENCE for design question 2. Two items differing only by kid name,
    both stored child='Family', merge for EVERY family and under BOTH flag
    states — so these stopword sets are not what keeps two children's items
    apart, and keeping the names here would fix nothing. Separate class, filed
    against the 50%-with-floor-2 overlap rule."""
    for kids, a, b in ((['Jack', 'Lucie'], 'Soccer practice for Jack',
                        'Soccer practice for Lucie'),
                       (['Charles', 'Luca'], 'Soccer practice for Charles',
                        'Soccer practice for Luca')):
        for setter in (_off, _on):
            setter()
            out = _bare(kids)._v2_dedup_events(
                _two_events(a, b, child='Family'))
            assert len(out) == 1, (kids, os.environ.get(FLAG), out)


# ---------------------------------------------------------------------------
# site 2 — _v2_today_event_is_stale
# ---------------------------------------------------------------------------

def test_stale_filter_own_kid_name_no_longer_shadows_a_today_row():
    today_ev = {'title': 'Charles -- Field Trip', 'child': 'Charles'}
    anchor = {'title': 'Charles -- Field Day', 'child_name': 'Charles'}

    _off()
    assert _bare(['Charles', 'Luca'])._v2_today_event_is_stale(today_ev, anchor) is True

    _on()
    assert _bare(['Charles', 'Luca'])._v2_today_event_is_stale(today_ev, anchor) is False


def test_stale_filter_founder_household_unchanged():
    today_ev = {'title': 'Lucie -- Field Trip', 'child': 'Lucie'}
    anchor = {'title': 'Lucie -- Field Day', 'child_name': 'Lucie'}
    _off()
    off = _bare(['Jack', 'Lucie'])._v2_today_event_is_stale(today_ev, anchor)
    _on()
    on = _bare(['Jack', 'Lucie'])._v2_today_event_is_stale(today_ev, anchor)
    assert off is on is False


def test_stale_filter_still_shadows_a_real_restatement():
    _on()
    assert _bare(['Charles'])._v2_today_event_is_stale(
        {'title': 'Parent Teacher Conferences', 'child': 'Charles'},
        {'title': 'Parent Teacher Conferences', 'child_name': 'Charles'}) is True


# ---------------------------------------------------------------------------
# site 3 — _v2_attach_rsvp_actions_to_events
# ---------------------------------------------------------------------------

def _rsvp_pair(kid):
    actions = [{'task': f'RSVP for {kid} pizza night', 'deadline': '2026-09-10',
                'child': kid}]
    events = [{'title': f'{kid} pizza party', 'date': '2026-09-10', 'child': kid}]
    return actions, events


def test_rsvp_attach_own_kid_name_no_longer_forces_the_fold():
    a, e = _rsvp_pair('Charles')
    _off()
    remaining, events = _bare(['Charles', 'Luca'])._v2_attach_rsvp_actions_to_events(
        [dict(a[0])], [dict(e[0])])
    assert remaining == [] and events[0].get('_attached_actions')

    a, e = _rsvp_pair('Charles')
    _on()
    remaining, events = _bare(['Charles', 'Luca'])._v2_attach_rsvp_actions_to_events(
        [dict(a[0])], [dict(e[0])])
    assert len(remaining) == 1 and not events[0].get('_attached_actions')


def test_rsvp_attach_founder_household_unchanged():
    for setter in (_off, _on):
        setter()
        a, e = _rsvp_pair('Lucie')
        remaining, events = _bare(['Jack', 'Lucie'])._v2_attach_rsvp_actions_to_events(
            [dict(a[0])], [dict(e[0])])
        assert len(remaining) == 1 and not events[0].get('_attached_actions')


def test_rsvp_attach_still_folds_its_anchor_case():
    """The founder's own anchor for this pass keeps folding with the flag on."""
    _on()
    remaining, events = _bare(['Charles'])._v2_attach_rsvp_actions_to_events(
        [{'task': "RSVP for Charlie's 4th Birthday Party",
          'deadline': '2026-09-10', 'child': 'Charles'}],
        [{'title': "Charlie's 4th Birthday", 'date': '2026-09-10',
          'child': 'Charles'}])
    assert remaining == [] and events[0].get('_attached_actions')


# ---------------------------------------------------------------------------
# site 4 — _v2_hero_overlaps_shadowed_title
# ---------------------------------------------------------------------------

def test_hero_overlap_own_kid_name_no_longer_suppresses_the_hero():
    s_off, s_on = _bare(['Charles', 'Luca']), _bare(['Charles', 'Luca'])
    s_off._v2_shadowed_titles = ['Charles pizza soccer']
    s_on._v2_shadowed_titles = ['Charles pizza soccer']

    _off()
    assert s_off._v2_hero_overlaps_shadowed_title('Charles pizza') is True

    _on()
    assert s_on._v2_hero_overlaps_shadowed_title('Charles pizza') is False


def test_hero_overlap_founder_household_unchanged():
    for setter in (_off, _on):
        setter()
        s = _bare(['Jack', 'Lucie'])
        s._v2_shadowed_titles = ['Lucie pizza soccer']
        assert s._v2_hero_overlaps_shadowed_title('Lucie pizza') is False


# ---------------------------------------------------------------------------
# site 5 + the acceptance artifact — rendered digest bytes
# ---------------------------------------------------------------------------

@pytest.fixture
def household(temp_db):
    def _mk(kids):
        email = f'kns-{uuid.uuid4().hex[:8]}@example.com'
        uid = temp_db.create_user(email, uuid.uuid4().hex, 'Pat')
        temp_db.update_user(uid, timezone='America/New_York')
        for k in kids:
            temp_db.add_child(uid, k, grade=3, school='Maple Elementary')

        def _render(parsed):
            s = DigestSender(None, 'https://dailynest.io', temp_db, user_id=uid)
            s._v2_local_now_cache = NOW
            return s._generate_html_v2(parsed, email_count=4)
        return _render
    return _mk


def _row(title, kid, day_offset, **extra):
    d = (NOW + datetime.timedelta(days=day_offset)).strftime('%Y-%m-%d')
    row = {'title': title, 'start_time': d, 'child_name': kid,
           'source_email_id': f'm-{abs(hash(title)) % 9999}',
           'id': f'ev-{abs(hash(title)) % 9999}',
           'event_id': f'ev-{abs(hash(title)) % 9999}'}
    row.update(extra)
    return row


def _parsed(rows):
    return {'summary': '', 'events': [], 'action_items': [],
            'items_to_bring': [], 'schedule_changes': [], 'coming_up': rows}


_MERGE_FIXTURE = [('Reading Buddy Signup', 1), ('Poetry Reading', 1),
                  ('Karate Belt Test', 2), ('Rowing Erg Test', 3),
                  ('Swim Group', 2), ('Art Show', 3)]


def _merge_parsed(kid):
    return _parsed([_row(f'{kid} -- {t}', kid, off) for t, off in _MERGE_FIXTURE])


def test_charles_family_loses_two_real_items_today(household):
    """ARTIFACT (a), rendered digest bytes. Flag OFF, a Charles/Luca family: two
    unrelated commitments are gone from the digest, merged into rows they have
    nothing to do with, because 'charles' counted as evidence of sameness. Flag
    ON: all six render."""
    render = household(['Charles', 'Luca'])

    _off()
    off = render(_merge_parsed('Charles'))
    _on()
    on = render(_merge_parsed('Charles'))

    assert 'Poetry Reading' not in off and 'Rowing Erg Test' not in off
    for title, _ in _MERGE_FIXTURE:
        assert title in on, title
    assert off != on


def test_founder_household_bytes_do_not_move(household):
    """ARTIFACT (b). The derived roster for the founder IS the old literal, so
    her rendered digest is byte-identical with the flag on."""
    render = household(['Jack', 'Lucie'])

    _off()
    off = render(_merge_parsed('Lucie'))
    _on()
    on = render(_merge_parsed('Lucie'))

    assert off == on
    for title, _ in _MERGE_FIXTURE:
        assert title in off, title


def test_charles_family_loses_a_schedule_change_today(household):
    """SITE 5 (the completeness floor) in rendered bytes. A stored
    schedule_change row is not rendered by the normal coming_up loop, so the
    floor is the only thing that can put it on screen. Flag OFF it decides the
    Early Dismissal is already on screen — because it shares 'charles' with an
    unrelated swim group — and the parent never sees it."""
    rows = [_row('Charles -- Swim Group', 'Charles', 1),
            _row('Charles -- Early Dismissal', 'Charles', 2,
                 memory_type='schedule_change')]
    render = household(['Charles', 'Luca'])

    _off()
    off = render(_parsed(rows))
    _on()
    on = render(_parsed(rows))

    assert 'Swim Group' in off and 'Early Dismissal' not in off
    assert 'Swim Group' in on and 'Early Dismissal' in on


def test_floor_founder_household_unchanged(household):
    rows = [_row('Lucie -- Swim Group', 'Lucie', 1),
            _row('Lucie -- Early Dismissal', 'Lucie', 2,
                 memory_type='schedule_change')]
    render = household(['Jack', 'Lucie'])

    _off()
    off = render(_parsed(rows))
    _on()
    on = render(_parsed(rows))

    assert off == on
    assert 'Early Dismissal' in off


def test_multi_kid_combined_pill_unchanged(household):
    """ARTIFACT (c), the control. A shared row carrying BOTH kids keeps its
    combined pill and its bytes, flag on or off — the fan-out and the combined
    label live in attribution_rules/the pill resolver, which this change does
    not touch."""
    rows = [_row('Camp Ramapo Water Day', 'Charles,Luca', 1),
            _row('Fall Soccer Jersey Pickup', 'Charles,Luca', 2),
            _row('Charles -- Violin Lesson', 'Charles', 3)]
    render = household(['Charles', 'Luca'])

    _off()
    off = render(_parsed(rows))
    _on()
    on = render(_parsed(rows))

    assert off == on
    for title in ('Water Day', 'Jersey Pickup', 'Violin Lesson'):
        assert title in off, title
    # the combined pill still names both kids on the shared rows
    assert 'Charles' in off and 'Luca' in off


# ---------------------------------------------------------------------------
# the regression guard — no human first name may be hardcoded again
# ---------------------------------------------------------------------------

# Names that have appeared as hardcodes in this codebase but are absent from
# camp_detection's common-given-name roster. Kept here (a test, where knowing a
# real family's names is harmless) and nowhere in the shipped module.
_EXTRA_NAMES = frozenset({
    'lucie', 'luca', 'stevie', 'addie', 'celina', 'gabe', 'silas', 'lyla',
    'bodie', 'caroline', 'julian', 'charles', 'nora', 'riley',
})


def _name_roster():
    from camp_detection import _COMMON_GIVEN_NAMES
    return frozenset(_COMMON_GIVEN_NAMES) | _EXTRA_NAMES


def _string_elements(node):
    if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
        return [e.value for e in node.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ('frozenset', 'set') and node.args):
        return _string_elements(node.args[0])
    return []


def _stopword_sets():
    """Every set/list/tuple literal in digest_sender.py bound to a name that
    looks like a stopword or generic-token set, at any scope (module, class, or
    inside a function — the leak lived in four function-local sets)."""
    tree = ast.parse(open(SRC, encoding='utf-8').read())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            nm = target.id
            if 'STOP' not in nm.upper() and 'GEN' not in nm.upper():
                continue
            vals = _string_elements(node.value)
            if vals:
                out.append((nm, node.lineno, vals))
    return out


def test_no_hardcoded_first_name_in_stopword_sets():
    """THE GUARD. No stopword / generic-token set in digest_sender.py may
    contain a human first name. The single documented exception is the
    quarantined flag-OFF literal, which exists only so OFF stays byte-identical
    and is unreachable once the flag is on."""
    roster = _name_roster()
    offenders = []
    for nm, lineno, vals in _stopword_sets():
        if nm == '_FOUNDER_KID_STOPWORDS_LEGACY':
            continue
        hits = sorted({v for v in vals if v.lower() in roster})
        if hits:
            offenders.append(f'{nm} (digest_sender.py:{lineno}): {hits}')
    assert not offenders, (
        'a person\'s first name is hardcoded as a stopword again:\n  '
        + '\n  '.join(offenders))


def test_the_scan_actually_sees_the_function_local_sets():
    """Guard on the guard: the four leaking sets were function-local, so a scan
    that only walked module scope would have passed while the bug was live."""
    names = {nm for nm, _, _ in _stopword_sets()}
    assert {'STOP', '_STOP', '_CF_STOP'} <= names, names
    # And it would have caught the original defect.
    assert 'jack' in {v.lower() for _, _, vals in _stopword_sets() for v in vals}


def test_founder_literal_is_referenced_only_by_the_flag_off_path():
    """One reference, inside _kid_stop_tokens. If a second call site starts
    using the literal directly, the flag stops being one switch."""
    tree = ast.parse(open(SRC, encoding='utf-8').read())
    loads = [n for n in ast.walk(tree)
             if isinstance(n, ast.Name)
             and n.id == '_FOUNDER_KID_STOPWORDS_LEGACY'
             and isinstance(n.ctx, ast.Load)]
    assert len(loads) == 1, [n.lineno for n in loads]
    # and that one read is the flag-OFF return inside _kid_stop_tokens
    owner = [f for f in ast.walk(tree)
             if isinstance(f, ast.FunctionDef)
             and any(isinstance(n, ast.Name)
                     and n.id == '_FOUNDER_KID_STOPWORDS_LEGACY'
                     and isinstance(n.ctx, ast.Load)
                     for n in ast.walk(f))]
    assert [f.name for f in owner] == ['_kid_stop_tokens']


def test_flag_is_registered_for_admin_flags():
    """R10: a flag absent from the registry reads as "unknown in production"."""
    reg = open(os.path.join(os.path.dirname(__file__), '..', 'web_server.py'),
               encoding='utf-8').read()
    assert f"('{FLAG}', 'bool', None)" in reg
