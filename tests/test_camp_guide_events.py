"""Camp-guide specials reliability backstop (2026-06-04): a focused,
label-agnostic extraction over the fetched guide content. Reliable where the
general batch parser is non-deterministic (got 15 for one family, 0 for another
from the same guide). Captures any dated special — not just literal "theme day".
"""
import os
from claude_parser import _camp_guide_content, recover_camp_guide_events, _date_in_guide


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


_AUG_BODY = 'Ramapo guide teaser --- LINKED CAMP CONTENT (web_page) ---\nTHEME DAYS + schedule text'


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
    # Founder mandate 2026-06-04: render camp guides for ALL users, registered
    # or not. With no resolvable kid, specials are attributed to Family (not
    # skipped). The fetched guide content is the "this is a camp email" signal.
    res = {'events': []}
    added = recover_camp_guide_events(res, [_email(_AUG_BODY)],
                                      known_children=[{'name': 'X', 'camp': 'Vega'}],
                                      client=_FakeClient(GUIDE_JSON), model='m')
    assert added and all(e['child'] == 'Family' for e in res['events'])


def test_attributes_family_when_no_children_at_all():
    res = {'events': []}
    added = recover_camp_guide_events(res, [_email(_AUG_BODY)], known_children=[],
                                      client=_FakeClient(GUIDE_JSON), model='m')
    assert added and all(e['child'] == 'Family' for e in res['events'])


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


def test_uncorroborated_special_kept_without_bypass():
    # The model returns a date NOT present in the guide text -> kept (not
    # dropped) but left to flow through grounding (no bypass flag).
    res = {'events': []}
    body = ('--- LINKED CAMP CONTENT (web_page) ---\n'
            'Water Day - July 15.')
    j = '[{"date":"2026-07-15","title":"Water Day"},{"date":"2026-09-09","title":"Mystery Day"}]'
    recover_camp_guide_events(res, [_email(body)], known_children=KIDS,
                              client=_FakeClient(j), model='m')
    by_title = {e['title']: e for e in res['events']}
    assert by_title['Water Day'].get('_recovered_from') == 'camp_guide'
    assert 'Mystery Day' in by_title  # kept
    assert by_title['Mystery Day'].get('_recovered_from') is None  # no bypass


def test_out_of_range_year_dropped():
    res = {'events': []}
    body = '--- LINKED CAMP CONTENT (web_page) ---\nGala on January 1, 2099.'
    j = '[{"date":"2099-01-01","title":"Far Future Gala"},{"date":"2026-02-30","title":"Impossible Day"}]'
    added = recover_camp_guide_events(res, [_email(body)], known_children=KIDS,
                                      client=_FakeClient(j), model='m')
    assert added == []  # 2099 out of horizon, 2026-02-30 not a real date
