"""Camp-guide specials reliability backstop (2026-06-04): a focused,
label-agnostic extraction over the fetched guide content. Reliable where the
general batch parser is non-deterministic (got 15 for one family, 0 for another
from the same guide). Captures any dated special — not just literal "theme day".
"""
import os
from claude_parser import (_camp_guide_content, recover_camp_guide_events,
                           _date_in_guide, _date_paired_with_title)


# A guide where each special's date sits NEXT TO its label, with padding between
# entries so a window can't bridge two different entries (mirrors a real ~16k
# guide where 'opens' near June 29 is far from 'August 21').
_PAD = ' filler text here. ' * 40
_REAL_GUIDE = (
    "Camp Season Opens Monday June 29 — Week 1 begins." + _PAD +
    "Water Day is Wednesday July 15." + _PAD +
    "August 5: World Famous Ramapo Carnival." + _PAD +
    "Camp Closed July 3 for the holiday." + _PAD +
    "August 21 is Week 8 End, Camp Season Closes.")


def test_pairing_guard_keeps_correct_theme_days():
    assert _date_paired_with_title('2026-07-15', 'Water Day (Theme Day Week 3)', _REAL_GUIDE)
    assert _date_paired_with_title('2026-08-05', 'World Famous Ramapo Carnival', _REAL_GUIDE)
    assert _date_paired_with_title('2026-07-03', 'Camp Closed (No Camp Day)', _REAL_GUIDE)


def test_pairing_guard_keeps_correct_first_day():
    assert _date_paired_with_title('2026-06-29', 'Camp Season Opens / Week 1 Start', _REAL_GUIDE)


def test_pairing_guard_drops_mispaired_opener():
    # The real bug: 'Camp Season Opens / Week 1 Start' stamped on the LAST day
    # (Aug 21, whose context is 'Season Closes'). 'opens' is nowhere near Aug 21.
    assert not _date_paired_with_title('2026-08-21', 'Camp Season Opens / Week 1 Start', _REAL_GUIDE)


def test_pairing_guard_drops_titleless_week_boundary():
    # 'Week 1 Start' has no distinctive token -> can't be trusted -> dropped.
    assert not _date_paired_with_title('2026-06-29', 'Week 1 Start', _REAL_GUIDE)


def test_pairing_guard_drops_date_absent_from_guide():
    assert not _date_paired_with_title('2026-09-09', 'Mystery Day', _REAL_GUIDE)


class _FakeResp:
    def __init__(self, text):
        self.content = [type('B', (), {'type': 'text', 'text': text})()]


class _FakeClient:
    def __init__(self, text):
        self._t = text
        self.messages = self
        self.calls = 0

    def create(self, **kw):
        self.calls += 1
        return _FakeResp(self._t)


KIDS = [{'name': 'Lucie', 'camp': 'Ramapo Camp'}]
# Note: NOT all labeled "theme day" — Visiting Day + Carnival are the point.
GUIDE_JSON = ('[{"date":"2026-07-15","title":"Water Day"},'
              '{"date":"2026-08-05","title":"Ramapo Carnival"},'
              '{"date":"2026-07-20","title":"Visiting Day"}]')


def _email(body):
    return {'id': 'g1', 'sender': 'Ramapo Camp <office@ramapocamp.com>',
            'subject': '2026 Ramapo Parent Guide', 'body': body}


# Guide content where each special's date sits next to its label, so the
# pairing guard validates them.
_AUG_BODY = ('Ramapo guide teaser --- LINKED CAMP CONTENT (web_page) ---\n'
             'Water Day is July 15. World Famous Ramapo Carnival on August 5. '
             'Visiting Day is July 20.')


def test_guide_content_extract():
    out = _camp_guide_content('teaser --- LINKED CAMP CONTENT (web_page) ---\n\nTHEME DAYS schedule')
    assert 'THEME DAYS schedule' in out
    assert _camp_guide_content('no marker here') == ''


def test_synthesizes_all_specials_label_agnostic():
    res = {'events': []}
    added = recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=KIDS,
                                      client=_FakeClient(GUIDE_JSON), model='m')
    titles = {e['title'] for e in res['events']}
    assert added and len(added) == 3
    assert {'Water Day', 'Ramapo Carnival', 'Visiting Day'} <= titles
    assert all(e['child'] == 'Lucie' and e['activity_type'] == 'camp'
               and e['memory_type'] == 'durable' for e in res['events'])


def test_dedups_against_general_parser():
    # The general parser already extracted Water Day -> backstop must not double it.
    res = {'events': [{'date': '2026-07-15', 'title': 'Water Day', 'child': 'Lucie'}]}
    added = recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=KIDS,
                                      client=_FakeClient(GUIDE_JSON), model='m')
    assert len(added) == 2  # only Carnival + Visiting Day
    assert sum(1 for e in res['events'] if e['title'] == 'Water Day') == 1


def test_attributes_family_when_no_kid_resolved():
    # Founder mandate: render camp guides for ALL users, registered or not. With
    # no resolvable kid the specials are attributed Family (not skipped). Pairing
    # guard still applies (the dates are in _AUG_BODY).
    res = {'events': []}
    added = recover_camp_guide_events(res, [_email(_AUG_BODY)],
                                      known_children=[{'name': 'X', 'camp': 'Vega'}],
                                      client=_FakeClient(GUIDE_JSON), model='m')
    assert added and all(e['child'] == 'Family' for e in res['events'])


def test_keeps_generic_titled_general_parser_dates():
    # BLOCKER-1 guard: 'First Day of Camp' / 'Last Day of Camp' have no
    # distinctive token, so the pairing guard CAN'T judge them — they must be
    # KEPT (never silently drop a real camp date), even when the focused pass
    # returns nothing.
    res = {'events': [
        {'date': '2026-06-29', 'title': 'First Day of Camp', 'child': 'Family',
         'source_email_id': 'g1', 'gmail_id': 'g1'},
        {'date': '2026-08-21', 'title': 'Last Day of Camp', 'child': 'Family',
         'source_email_id': 'g1', 'gmail_id': 'g1'},
    ]}
    recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=KIDS,
                              client=_FakeClient('[]'), model='m')  # focused empty
    titles = [e['title'] for e in res['events']]
    assert 'First Day of Camp' in titles and 'Last Day of Camp' in titles


def test_drops_promo_general_parser_event():
    # BLOCKER-2 guard: an enrollment/promo deadline from the same guide email is
    # not a camp activity -> dropped; the real theme day stays.
    res = {'events': [
        {'date': '2026-06-15', 'title': 'Early Bird Pricing Ends', 'child': 'Family',
         'source_email_id': 'g1', 'gmail_id': 'g1'},
        {'date': '2026-07-15', 'title': 'Water Day', 'child': 'Family',
         'source_email_id': 'g1', 'gmail_id': 'g1'},
    ]}
    recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=KIDS,
                              client=_FakeClient('[]'), model='m')
    titles = [e['title'] for e in res['events']]
    assert 'Early Bird Pricing Ends' not in titles
    assert 'Water Day' in titles


def test_drops_promo_focused_special():
    # BLOCKER-2 guard: a registration deadline surfaced by the focused pass
    # (from a fetched marketing page) must not render as a camp event.
    j = '[{"date":"2026-07-15","title":"Water Day"},{"date":"2026-07-01","title":"Registration Deadline"}]'
    res = {'events': []}
    recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=KIDS,
                              client=_FakeClient(j), model='m')
    titles = [e['title'] for e in res['events']]
    assert 'Water Day' in titles
    assert 'Registration Deadline' not in titles


def test_drops_mispaired_general_parser_guide_event():
    # A general-parser event from the SAME guide email with a title<->date
    # mispair (camp doesn't open Aug 5) must be removed by the pairing guard.
    res = {'events': [{'date': '2026-08-05', 'title': 'Camp Season Opens / Week 1 Start',
                       'child': 'Family', 'source_email_id': 'g1', 'gmail_id': 'g1'}]}
    recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=KIDS,
                              client=_FakeClient(GUIDE_JSON), model='m')
    titles = [e['title'] for e in res['events']]
    assert 'Camp Season Opens / Week 1 Start' not in titles  # dropped (opens not near Aug 5)
    assert 'Ramapo Carnival' in titles  # the real Aug 5 special survives


def test_skips_when_body_not_augmented():
    res = {'events': []}
    fc = _FakeClient(GUIDE_JSON)
    added = recover_camp_guide_events(
        res, [{'id': 'g', 'sender': 'office@ramapocamp.com', 'subject': 's', 'body': 'no marker'}],
        known_children=KIDS, client=fc, model='m')
    assert added == [] and fc.calls == 0  # no focused call when no guide content


def test_kill_switch_off():
    prev = os.environ.get('CAMP_GUIDE_EXTRACT')
    os.environ['CAMP_GUIDE_EXTRACT'] = '0'
    try:
        res = {'events': []}
        added = recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=KIDS,
                                          client=_FakeClient(GUIDE_JSON), model='m')
        assert added == []
    finally:
        if prev is None:
            os.environ.pop('CAMP_GUIDE_EXTRACT', None)
        else:
            os.environ['CAMP_GUIDE_EXTRACT'] = prev


# ---- date corroboration (_date_in_guide) ----

def test_date_in_guide_common_formats():
    # The full guide text in several real-world renderings.
    content = ("Camp Dates: Week 1 begins Monday, June 29. "
               "Water Day - Wednesday, July 15th. "
               "August 5: World Famous Ramapo Carnival. "
               "Camp Closed 7/3. Green Out on Aug. 20. "
               "Tie-Dye Day 8-13.")
    assert _date_in_guide('2026-06-29', content)     # "June 29"
    assert _date_in_guide('2026-07-15', content)     # "July 15th"
    assert _date_in_guide('2026-08-05', content)     # "August 5"
    assert _date_in_guide('2026-07-03', content)     # "7/3"
    assert _date_in_guide('2026-08-20', content)     # "Aug. 20"
    assert _date_in_guide('2026-08-13', content)     # "8-13"


def test_date_in_guide_boundary_no_prefix_false_match():
    # "July 1" must NOT be corroborated by the presence of "July 15".
    content = "Water Day - July 15. Carnival August 5."
    assert not _date_in_guide('2026-07-01', content)
    assert not _date_in_guide('2026-08-01', content)  # not matched by "August 5"
    assert _date_in_guide('2026-07-15', content)


def test_date_in_guide_absent_and_invalid():
    content = "Theme days happen all summer. Visiting Day is mid-July."
    assert not _date_in_guide('2026-07-15', content)  # no concrete date present
    assert not _date_in_guide('2026-02-30', content)  # impossible date
    assert not _date_in_guide('not-a-date', content)


# ---- grounding-bypass + sanity wiring ----

_GUIDE_TEXT = ('--- LINKED CAMP CONTENT (web_page) ---\n'
               'Water Day - July 15. World Famous Ramapo Carnival on August 5. '
               'Visiting Day July 20.')
_GUIDE_JSON_DATED = ('[{"date":"2026-07-15","title":"Water Day"},'
                     '{"date":"2026-08-05","title":"Ramapo Carnival"},'
                     '{"date":"2026-07-20","title":"Visiting Day"}]')


def test_corroborated_specials_bypass_grounding():
    res = {'events': []}
    recover_camp_guide_events(res, [_email(_GUIDE_TEXT)], known_children=KIDS,
                              client=_FakeClient(_GUIDE_JSON_DATED), model='m')
    # All three dates appear verbatim in the guide -> all flagged for bypass.
    assert res['events'] and all(e.get('_recovered_from') == 'camp_guide'
                                 for e in res['events'])


def test_unpaired_special_is_dropped():
    # A date NOT in the guide (or not near its title) is DROPPED by the pairing
    # guard — we never render an uncorroborated camp date. The paired one stays.
    res = {'events': []}
    body = ('--- LINKED CAMP CONTENT (web_page) ---\n'
            'Water Day - July 15.')
    j = '[{"date":"2026-07-15","title":"Water Day"},{"date":"2026-09-09","title":"Mystery Day"}]'
    recover_camp_guide_events(res, [_email(body)], known_children=KIDS,
                              client=_FakeClient(j), model='m')
    titles = [e['title'] for e in res['events']]
    assert 'Water Day' in titles
    assert [e for e in res['events'] if e['title'] == 'Water Day'][0].get('_recovered_from') == 'camp_guide'
    assert 'Mystery Day' not in titles  # date absent from guide -> dropped


def test_out_of_range_year_dropped():
    res = {'events': []}
    body = '--- LINKED CAMP CONTENT (web_page) ---\nGala on January 1, 2099.'
    j = '[{"date":"2099-01-01","title":"Far Future Gala"},{"date":"2026-02-30","title":"Impossible Day"}]'
    added = recover_camp_guide_events(res, [_email(body)], known_children=KIDS,
                                      client=_FakeClient(j), model='m')
    assert added == []  # 2099 out of horizon, 2026-02-30 not a real date
