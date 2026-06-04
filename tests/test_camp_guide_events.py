"""Camp-guide specials reliability backstop (2026-06-04): a focused,
label-agnostic extraction over the fetched guide content. Reliable where the
general batch parser is non-deterministic (got 15 for one family, 0 for another
from the same guide). Captures any dated special — not just literal "theme day".
"""
import os
from claude_parser import _camp_guide_content, recover_camp_guide_events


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


def test_skips_when_no_registered_camp_match():
    res = {'events': []}
    added = recover_camp_guide_events(res, [_email(_AUG_BODY)],
                                      known_children=[{'name': 'X', 'camp': 'Vega'}],
                                      client=_FakeClient(GUIDE_JSON), model='m')
    assert added == [] and res['events'] == []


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
