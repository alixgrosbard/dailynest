"""2026-06-28 leak fix: a hidden / retail-promo item (the Dick's Sporting Goods
golf-ball clearance blast) was rendering in the digest's "General School"
section AND leading the AI intro narrative, even though its pending_events row
was already hidden (hidden_reason='family_noise').

Two surfaces ignored the hide:
  PART 1 — digest_sender General-School + normal-row render lists.
  PART 2 — claude_parser._generate_conversational_summary narrative input.

Both are now stripped via attribution_rules.marketing_leak_drop (sender-domain
only, .edu/.org + camp exempt) plus an in-memory hidden_at/_hidden check. The
exclusion is additive — it can only remove a marketing/hidden row, never a real
school/camp item.
"""

from digest_sender import DigestSender
from claude_parser import ClaudeParser


DICKS = '"DICK\'S | Clearance" <DSG@e.dcsg.com>'
SCHOOL = 'PTA News <news@brownstoneschool.org>'


def _ds():
    s = DigestSender.__new__(DigestSender)
    s.db = None
    s.user_id = None
    s.base_url = 'https://dailynest.io'
    s._render_variant = 'prod'
    s._cached_user_email = ''
    s._v2_active_section_label = None
    return s


def _ev(title, sender=SCHOOL, **kw):
    e = {'title': title, 'child': 'Family', 'activity_type': 'school',
         'date': '2026-06-30', 'source_sender': sender}
    e.update(kw)
    return e


# ---- PART 1a: the marketing/hidden classifier ----

def test_marketing_sender_is_flagged():
    s = _ds()
    assert s._v2_is_hidden_or_marketing(
        _ev('Buy 2 for $100 TaylorMade TP5', sender=DICKS))


def test_hidden_at_is_flagged():
    s = _ds()
    assert s._v2_is_hidden_or_marketing(
        _ev('Open House', hidden_at='2026-06-28 21:16:47'))


def test_underscore_hidden_flag_is_flagged():
    s = _ds()
    assert s._v2_is_hidden_or_marketing(_ev('Open House', _hidden=True))


def test_normal_school_item_is_kept():
    s = _ds()
    assert not s._v2_is_hidden_or_marketing(_ev('Annual Fund Gift Deadline'))


def test_camp_platform_item_is_kept():
    s = _ds()
    assert not s._v2_is_hidden_or_marketing(
        _ev('Packing list', sender='Camp Walden <mail@campminder.com>'))


def test_non_dict_is_kept():
    s = _ds()
    assert not s._v2_is_hidden_or_marketing("not a dict")


# ---- PART 1b: the strip pass that feeds General School + normal rows ----

def test_strip_removes_marketing_keeps_school():
    s = _ds()
    events = [
        _ev('Buy 2 for $100 TaylorMade TP5', sender=DICKS),
        _ev('Annual Fund Gift Deadline'),
    ]
    (cleaned,) = s._v2_strip_hidden_marketing(events)
    titles = [e['title'] for e in cleaned]
    assert 'Annual Fund Gift Deadline' in titles
    assert all('TaylorMade' not in t for t in titles)


def test_strip_removes_hidden_row():
    s = _ds()
    events = [_ev('Open House', hidden_at='2026-06-28 21:16:47'),
              _ev('Spring Concert')]
    (cleaned,) = s._v2_strip_hidden_marketing(events)
    assert [e['title'] for e in cleaned] == ['Spring Concert']


def test_strip_preserves_order_and_handles_multiple_lists():
    s = _ds()
    a = [_ev('Keep A'), _ev('Drop', sender=DICKS)]
    b = [_ev('Keep B')]
    ca, cb = s._v2_strip_hidden_marketing(a, b)
    assert [e['title'] for e in ca] == ['Keep A']
    assert [e['title'] for e in cb] == ['Keep B']


def test_strip_empty_and_none_lists():
    s = _ds()
    out = s._v2_strip_hidden_marketing([], None)
    assert out == [[], []]


# ---- PART 2: the narrative input filter ----

class _FakeMessages:
    def __init__(self, holder):
        self._holder = holder

    def create(self, model=None, max_tokens=None, messages=None):
        # Capture the prompt the model would see.
        self._holder['prompt'] = messages[0]['content']

        class _Block:
            text = '{"narrative": "All set."}'

        class _Resp:
            content = [_Block()]

        return _Resp()


class _FakeClient:
    def __init__(self, holder):
        self.messages = _FakeMessages(holder)


def _parser(holder):
    p = ClaudeParser.__new__(ClaudeParser)
    p.client = _FakeClient(holder)
    p.model = 'test-model'
    p.user_name = 'Becky'
    p.user_id = None
    p.db = None
    p.timezone = 'America/New_York'
    return p


def test_narrative_input_drops_marketing_event():
    holder = {}
    p = _parser(holder)
    results = {
        'events': [
            {'title': 'Buy 2 for $100 TaylorMade TP5', 'child': 'Family',
             'date': '2026-06-30', 'source_sender': DICKS},
            {'title': 'Camp Walden first day', 'child': 'Family',
             'date': '2026-06-30', 'source_sender': SCHOOL},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    out = p._generate_conversational_summary(results, [])
    assert out == {'summary': 'All set.'}
    prompt = holder['prompt']
    assert 'TaylorMade' not in prompt           # marketing event excluded
    assert 'Camp Walden first day' in prompt     # real item retained


def test_narrative_input_does_not_mutate_caller_results():
    holder = {}
    p = _parser(holder)
    results = {
        'events': [
            {'title': 'Buy 2 for $100 TaylorMade TP5', 'child': 'Family',
             'date': '2026-06-30', 'source_sender': DICKS},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    p._generate_conversational_summary(results, [])
    # The render path reads the ORIGINAL results — must be untouched.
    assert len(results['events']) == 1


def test_narrative_input_drops_hidden_action():
    holder = {}
    p = _parser(holder)
    results = {
        'events': [],
        'action_items': [
            {'task': 'Return picture-day form', 'child': 'Family',
             'source_sender': SCHOOL},
            {'task': 'Buy golf balls clearance', 'child': 'Family',
             'source_sender': DICKS, 'hidden_at': '2026-06-28 21:16:47'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    p._generate_conversational_summary(results, [])
    prompt = holder['prompt']
    assert 'Return picture-day form' in prompt
    assert 'golf balls' not in prompt


def test_narrative_empty_after_filter_is_graceful():
    holder = {}
    p = _parser(holder)
    results = {
        'events': [
            {'title': 'Clearance blowout', 'child': 'Family',
             'date': '2026-06-30', 'source_sender': DICKS},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    out = p._generate_conversational_summary(results, [])
    # Filtered to empty -> total==0 branch -> still a clean summary, no crash.
    assert out == {'summary': 'All set.'}
    assert "No kid-related items" in holder['prompt']
