"""FIX #4 (September class audit) — season-start extraction + the youth-sport
classifier asymmetry that dropped the Tennis Innovators confirmation.

MEASURED FAILURE (founder's real Sept-2025 corpus, class-audit run 2026-07-29):
activity_signup scored 0% EXTRACTED_FULL. Two receipts drive this file.

RECEIPT 1 — a season START was demanded and nothing was extracted
(detail.extracted.start == False). Traced, not guessed: the class-audit harness
parses with ClaudeParser._parse_batch, which returns the model's RAW JSON
(_parse_batch_single ends `return json.loads(response_text)`) with NONE of the
post-extraction validators attached, so no filter can be implicated — that miss
is the model's own output. Dumping the fully-assembled prompt confirms why:
nothing in it says a program's start date is an event. The only recurrence rule
(rule 4) was purely narrowing ("only create ONE event for the next upcoming
occurrence"), and the sole place a start event appears at all is two
ACTION-EVENT LINKING *examples*. Fix: rule 4 rewritten to say a stated
program/season start IS an event even inside a sign-up email, and to carry the
recurring weekly slot verbatim into that event's description. Flag
SEASON_START_EXTRACTION, default OFF.

RECEIPT 2 — programs@tennisinnovators.com "You're all set" was FAILED_CAPTURE.
Traced: the audit replays against a shadow DB that seeds children / priorities /
watched senders and nothing else (sim_september._seed_shadow_db), so Tier 0
(blocklist), Tier 1 (dismiss rule) and Tier 5 (learned skip) were structurally
inert on that run. Replaying the sender/subject through the real
_keyword_pre_filter with an empty learned table lands it in
needs_classification — no keyword tier drops it. So the AI classifier dropped
it. And the classifier prompt names tennis EXACTLY ONCE, on the NOT-kid-related
side ("Adult recreational sports leagues (the parent's own tennis, golf,
softball, etc.)"), while omitting tennis from the youth-activity enumeration.
Fix: symmetry — youth versions of adult-played sports join the include list,
and the adult exclusion is narrowed to require an actual adult signal. NOT a
new tier, NOT a keyword auto-include, NOT a domain allowlist. Flag
YOUTH_SPORT_CLASSIFIER_FIX, default OFF.

We cannot unit-test a model's behavior. What is guarded here: prompt
gating/assembly (flag-off is byte-identical), the deterministic scanner
waterfall for the tennis shape, the acceptance criterion expressed against the
CANONICAL scorer the audit itself uses, and an over-capture guard on both
sides.
"""
import os
import sys
import types
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import smart_scanner as ss
from smart_scanner import SmartScanner
from claude_parser import (ClaudeParser, _RULE_4_RECURRENCE_BASE,
                           _SEASON_START_RULE_4A,
                           _season_start_extraction_enabled)
from september_class_audit import score_email_class


# ===========================================================================
# Part A — parser prompt gating (SEASON_START_EXTRACTION)
# ===========================================================================

_SIGNUP_EMAIL = {
    'id': 's1',
    'sender': 'Tennis Innovators <programs@tennisinnovators.com>',
    'subject': "You're all set",
    'body': ("Thanks for registering! Payment is due by September 5. "
             "The fall session starts Saturday, September 13, and meets "
             "every Saturday at 9:00am."),
    'date': 'Mon, 01 Sep 2025 09:00:00 -0400',
}


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self):
        self.content = [types.SimpleNamespace(
            text='{"events": [], "action_items": [], '
                 '"schedule_changes": [], "items_to_bring": []}')]


def _capture_parser_prompt():
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Lyla', 'school': 'PS 9', 'grade': '2nd'}],
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    parser._parse_batch([dict(_SIGNUP_EMAIL)])
    return captured['prompt']


def _set_season_flag(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('SEASON_START_EXTRACTION', raising=False)
    else:
        monkeypatch.setenv('SEASON_START_EXTRACTION', value)


def test_season_flag_env_semantics(monkeypatch):
    _set_season_flag(monkeypatch, None)
    assert _season_start_extraction_enabled() is False
    for off in ('', '0', 'false', 'no', 'off', 'garbage'):
        _set_season_flag(monkeypatch, off)
        assert _season_start_extraction_enabled() is False, off
    for on in ('1', 'true', 'yes', 'on', 'ON'):
        _set_season_flag(monkeypatch, on)
        assert _season_start_extraction_enabled() is True, on


def test_flag_off_keeps_the_historical_rule_4_line(monkeypatch):
    _set_season_flag(monkeypatch, None)
    prompt = _capture_parser_prompt()
    assert _RULE_4_RECURRENCE_BASE in prompt
    assert "A PROGRAM'S START DATE IS AN EVENT" not in prompt


def test_flag_on_emits_the_season_start_rule(monkeypatch):
    _set_season_flag(monkeypatch, 'on')
    prompt = _capture_parser_prompt()
    assert _SEASON_START_RULE_4A in prompt
    assert "A PROGRAM'S START DATE IS AN EVENT" in prompt
    # The start must be emitted even when the email is a sign-up/confirmation
    # — the exact shape the corpus case had.
    assert 'EVEN WHEN the email' in prompt
    # The deadline stays its own action item, linked.
    assert 'related_event_title' in prompt


def test_flag_on_carries_the_recurring_slot_into_the_description(monkeypatch):
    """GAP 4a interim: recurrence is not modeled, but the parent's weekly
    planning fact must at least survive somewhere. The audit's slot check reads
    the event description, and so does the digest."""
    _set_season_flag(monkeypatch, 'on')
    prompt = _capture_parser_prompt()
    assert 'RECURRING WEEKLY SLOT' in prompt
    assert 'Mondays at 3:30pm' in prompt
    assert '`description`' in prompt
    # It must NOT invent the later occurrences — that is the architecture work,
    # deliberately not done here.
    assert 'Do NOT invent extra' in prompt


def test_flag_on_does_not_add_a_rule_slot(monkeypatch):
    """The rewrite REPLACES rule 4 rather than sitting beside it: the old
    narrowing guidance survives as a sub-bullet, so the model never reads two
    rules on the same subject (the B2 contradiction lesson)."""
    _set_season_flag(monkeypatch, 'on')
    prompt = _capture_parser_prompt()
    assert _RULE_4_RECURRENCE_BASE not in prompt
    assert 'ONE event for the next upcoming occurrence' in prompt
    assert prompt.count("A PROGRAM'S START DATE IS AN EVENT") == 1


def test_season_rule_excludes_retail_starts(monkeypatch):
    """Over-capture guard, prompt side: a retailer's 'sale starts Friday' is
    explicitly NOT a program start, so the rule cannot widen the promo class."""
    _set_season_flag(monkeypatch, 'on')
    prompt = _capture_parser_prompt()
    assert 'NOT a program start' in prompt
    assert 'sale starts' in prompt
    assert 'enrollment opens Monday' in prompt


def test_season_rule_never_overrides_no_fabrication(monkeypatch):
    _set_season_flag(monkeypatch, 'on')
    prompt = _capture_parser_prompt()
    assert 'NEVER overrides rule 1' in prompt
    assert 'do not guess one from the sign-up' in prompt


def test_season_off_path_byte_identical(monkeypatch):
    _set_season_flag(monkeypatch, None)
    off_unset = _capture_parser_prompt()
    _set_season_flag(monkeypatch, '0')
    off_zero = _capture_parser_prompt()
    _set_season_flag(monkeypatch, 'garbage')
    off_garbage = _capture_parser_prompt()
    assert off_unset == off_zero == off_garbage


# ===========================================================================
# Part B — acceptance against the CANONICAL scorer the audit itself runs
# ===========================================================================
#
# The founder's failing corpus email, reduced to its demanded facts. Scoring
# through september_class_audit.score_email_class means these tests move with
# the measurement, not with a private re-implementation of it.

_DEMANDS = {
    'signup_deadline': '2025-09-05',
    'season_start_date': '2025-09-13',
    'recurring_slot': 'Saturdays at 9:00am',
}


def _extracted(events=None, actions=None):
    return {'events': events or [], 'action_items': actions or [],
            'schedule_changes': [], 'items_to_bring': [],
            'kid_profile_signals': []}


def test_measured_failure_is_pinned_deadline_only_is_not_full():
    """What the corpus run actually recorded: the deadline came through, the
    season start did not. This must NOT read as a pass."""
    res = score_email_class(
        'activity_signup', _DEMANDS,
        _extracted(actions=[{'task': 'Pay the fall session balance',
                             'deadline': '2025-09-05'}]),
        captured=True)
    assert res['verdict'] == 'EXTRACTED_PARTIAL'
    assert res['detail']['extracted']['start'] is False
    assert res['detail']['extracted']['slot'] is False


def test_acceptance_start_event_plus_slot_scores_full():
    """The shape rule 4a asks the model for: the deadline action, a start EVENT
    on the stated date, and the weekly slot carried into its description."""
    res = score_email_class(
        'activity_signup', _DEMANDS,
        _extracted(
            events=[{'title': 'Tennis Innovators fall session starts',
                     'date': '2025-09-13',
                     'description': 'Meets every Saturday at 9:00am.'}],
            actions=[{'task': 'Pay the fall session balance',
                      'deadline': '2025-09-05',
                      'related_event_title':
                          'Tennis Innovators fall session starts'}]),
        captured=True)
    assert res['verdict'] == 'EXTRACTED_FULL'
    assert res['detail']['extracted'] == {
        'deadline': True, 'start': True, 'slot': True}


def test_start_event_alone_without_the_slot_is_not_full():
    """The slot is a separate demanded fact. Extracting the start without it
    is progress, not a pass — this keeps the scorecard honest about GAP 4a."""
    res = score_email_class(
        'activity_signup', _DEMANDS,
        _extracted(
            events=[{'title': 'Tennis Innovators fall session starts',
                     'date': '2025-09-13', 'description': ''}],
            actions=[{'task': 'Pay the fall session balance',
                      'deadline': '2025-09-05'}]),
        captured=True)
    assert res['verdict'] == 'EXTRACTED_PARTIAL'
    assert res['detail']['extracted']['start'] is True
    assert res['detail']['extracted']['slot'] is False


def test_start_event_on_the_wrong_date_does_not_count():
    """No gaming the metric with an event that exists but is mis-dated —
    a WRONG date is the one failure worse than a miss (M7/M8)."""
    res = score_email_class(
        'activity_signup', _DEMANDS,
        _extracted(
            events=[{'title': 'Tennis Innovators fall session starts',
                     'date': '2025-09-20',
                     'description': 'Meets every Saturday at 9:00am.'}],
            actions=[{'task': 'Pay the fall session balance',
                      'deadline': '2025-09-05'}]),
        captured=True)
    assert res['detail']['extracted']['start'] is False
    assert res['verdict'] == 'EXTRACTED_PARTIAL'


# ===========================================================================
# Part C — the dropped confirmation: scanner waterfall (YOUTH_SPORT_CLASSIFIER_FIX)
# ===========================================================================

_CTX_EMPTY = {
    'school_compressed_forms': [], 'trust_floor_forms': [],
    'safe_kid_name_pattern': None, 'common_kid_name_pattern': None,
    'school_strings_raw': [], 'activities': [],
}


def _scanner_no_learned_state():
    """A scanner whose DB has NO learned senders and NO blocklist — the exact
    state sim_september._seed_shadow_db leaves the class audit in, so Tier 0 /
    Tier 1 / Tier 5 are structurally inert and any drop must come from a
    content tier or from the AI."""
    gmail = MagicMock()
    gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail)
        s.client = MagicMock()
    s.user_id = 'u-audit'
    db = MagicMock()
    db.list_learned_senders.return_value = []
    db.get_blocked_senders.return_value = []
    db.get_blocked_domains.return_value = []
    db.get_user_children.return_value = []
    s.db = db
    return s


_TENNIS_CONFIRMATION = {
    'id': 'tennis-1',
    'sender': 'Tennis Innovators <programs@tennisinnovators.com>',
    'subject': "You're all set",
    'snippet': 'Your fall session is confirmed. See you on the court.',
    'labelIds': [],
}


def test_tennis_confirmation_is_not_dropped_by_any_keyword_tier():
    """REGRESSION for receipt 2, at the layer the trace localized the drop to.
    With the audit's empty learned state, the confirmation must reach the AI
    (needs_classification) rather than being dropped by the waterfall. If a
    future tier starts eating this shape pre-AI, this fails loudly."""
    s = _scanner_no_learned_state()
    with patch.object(SmartScanner, '_load_user_context',
                      return_value=_CTX_EMPTY):
        auto, needs = s._keyword_pre_filter([dict(_TENNIS_CONFIRMATION)])
    assert [e['id'] for e in needs] == ['tennis-1']
    assert auto == []
    # And nothing recorded it as dropped.
    verdict = s._capture_verdicts.get('tennis-1')
    assert verdict is None or verdict[0] != 'dropped'


def _capture_classifier_prompt():
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            raise RuntimeError('stop after prompt capture')

    gmail = MagicMock()
    gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail)
    s.client = types.SimpleNamespace(messages=_FakeMessages())
    s._classify_emails([dict(_TENNIS_CONFIRMATION)])
    return captured['prompt']


def _set_youth_flag(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('YOUTH_SPORT_CLASSIFIER_FIX', raising=False)
    else:
        monkeypatch.setenv('YOUTH_SPORT_CLASSIFIER_FIX', value)


def test_youth_flag_env_semantics(monkeypatch):
    _set_youth_flag(monkeypatch, None)
    assert ss._youth_sport_classifier_fix_enabled() is False
    for off in ('', '0', 'false', 'no', 'off', 'garbage'):
        _set_youth_flag(monkeypatch, off)
        assert ss._youth_sport_classifier_fix_enabled() is False, off
    for on in ('1', 'true', 'yes', 'on'):
        _set_youth_flag(monkeypatch, on)
        assert ss._youth_sport_classifier_fix_enabled() is True, on


def test_classifier_prompt_flag_off_is_the_historical_text(monkeypatch):
    _set_youth_flag(monkeypatch, None)
    prompt = _capture_classifier_prompt()
    assert ss._ADULT_SPORTS_EXCLUSION_BASE in prompt
    assert ss._YOUTH_SPORT_INCLUDE_LINE.strip() not in prompt
    # The asymmetry this fix targets, pinned as it exists today: tennis is
    # named ONLY on the not-kid-related side.
    assert "the parent's own tennis" in prompt
    assert 'youth versions of sports adults play' not in prompt


def test_classifier_prompt_flag_on_restores_symmetry(monkeypatch):
    _set_youth_flag(monkeypatch, 'on')
    prompt = _capture_classifier_prompt()
    assert ss._YOUTH_SPORT_INCLUDE_LINE.strip() in prompt
    assert ss._ADULT_SPORTS_EXCLUSION_NARROWED in prompt
    assert ss._ADULT_SPORTS_EXCLUSION_BASE not in prompt
    # The adult exclusion now needs an adult signal, and ambiguity defers to
    # the standing in-doubt-include instruction (never a silent drop).
    assert 'PARENT is the player' in prompt
    assert 'INCLUDE it' in prompt
    assert 'When in doubt, INCLUDE the email' in prompt


def test_classifier_prompt_off_path_byte_identical(monkeypatch):
    _set_youth_flag(monkeypatch, None)
    off_unset = _capture_classifier_prompt()
    _set_youth_flag(monkeypatch, '0')
    off_zero = _capture_classifier_prompt()
    _set_youth_flag(monkeypatch, 'garbage')
    off_garbage = _capture_classifier_prompt()
    assert off_unset == off_zero == off_garbage


def test_youth_fix_is_not_an_allowlist(monkeypatch):
    """B-13 / 945 lesson: no domain list, no bare-keyword auto-include. The
    fix is two prompt lines. The anchor domain is named only in the flag's
    explanatory docstring, never in any membership constant, and a bare
    'tennis' subject still only reaches the AI rather than bypassing it."""
    from sender_utils import ACTIVITY_PLATFORM_DOMAINS
    for container in (SmartScanner.EXCLUDE_SENDER_DOMAINS,
                      SmartScanner.AUTO_INCLUDE_KEYWORDS,
                      ACTIVITY_PLATFORM_DOMAINS):
        joined = ' '.join(str(x).lower() for x in container)
        assert 'tennisinnovators' not in joined
    # No new AUTO_INCLUDE keyword for the bare sport name.
    assert 'tennis' not in [str(k).strip().lower()
                            for k in SmartScanner.AUTO_INCLUDE_KEYWORDS]
    # The prompt's RULES never name the anchor domain either (the email body
    # below "EMAILS TO CLASSIFY:" obviously does — that's the input).
    _set_youth_flag(monkeypatch, 'on')
    rules = _capture_classifier_prompt().split('EMAILS TO CLASSIFY:')[0]
    assert 'tennisinnovators' not in rules.lower()


# ===========================================================================
# Part D — over-capture guards (both flags ON)
# ===========================================================================

_MARKETING_BLAST = {
    'id': 'promo-1',
    'sender': 'Chuck E Cheese <marketing@chuckecheese.com>',
    'subject': '50% off sitewide - this weekend only',
    'snippet': 'Shop now and save. Sale ends Sunday.',
    'labelIds': ['CATEGORY_PROMOTIONS'],
}

_GEAR_PROMO = {
    'id': 'gear-1',
    'sender': 'Dicks Sporting Goods <promo@dcsg.com>',
    'subject': 'Tennis racket clearance starts Friday - 40% off',
    'snippet': 'Shop now. Sale ends Sunday.',
    'labelIds': ['CATEGORY_PROMOTIONS'],
}


def test_marketing_blast_is_still_not_auto_included_with_flags_on(monkeypatch):
    """A pure marketing blast must not gain capture from either fix: it is
    never keyword auto-included, so it can only reach the digest by the AI
    affirmatively saying it is kid-related."""
    _set_youth_flag(monkeypatch, 'on')
    _set_season_flag(monkeypatch, 'on')
    s = _scanner_no_learned_state()
    with patch.object(SmartScanner, '_load_user_context',
                      return_value=_CTX_EMPTY):
        auto, needs = s._keyword_pre_filter(
            [dict(_MARKETING_BLAST), dict(_GEAR_PROMO)])
    assert auto == []
    assert {e['id'] for e in needs} == {'promo-1', 'gear-1'}


def test_marketing_verdicts_are_byte_identical_across_the_youth_flag(monkeypatch):
    """The one invariant this change owes the promo class: flipping the
    classifier flag must not move a marketing email's pre-AI verdict at all.
    Includes the kid-baiting shape ('birthday party' in a promo snippet) that
    Tier 4 already over-captures today — pinned as UNCHANGED, not fixed here."""
    bait = dict(_MARKETING_BLAST, id='promo-2',
                subject='50% off all party packages - this weekend only',
                snippet='Book a birthday party and save. Sale ends Sunday.')
    batch = [dict(_MARKETING_BLAST), dict(_GEAR_PROMO), bait]

    def _run():
        s = _scanner_no_learned_state()
        with patch.object(SmartScanner, '_load_user_context',
                          return_value=_CTX_EMPTY):
            auto, needs = s._keyword_pre_filter([dict(e) for e in batch])
        return sorted(auto), sorted(e['id'] for e in needs), \
            dict(s._capture_verdicts)

    _set_youth_flag(monkeypatch, None)
    before = _run()
    _set_youth_flag(monkeypatch, 'on')
    after = _run()
    assert after == before


def test_classifier_still_excludes_retail_marketing_with_the_flag_on(monkeypatch):
    """The narrowed adult-sports line must not have loosened the retail
    exclusion beside it."""
    _set_youth_flag(monkeypatch, 'on')
    prompt = _capture_classifier_prompt()
    assert ("Shopping/retail marketing (unless clearly school supplies or "
            "kids' items)") in prompt


def test_a_sportswear_promo_is_not_a_program_start(monkeypatch):
    """The season rule's carve-out, checked against a real retail shape: a
    tennis-gear sale must not read as a program start."""
    _set_season_flag(monkeypatch, 'on')
    prompt = _capture_parser_prompt()
    assert "is about when THE CHILD'S PROGRAM ITSELF begins" in prompt
    # And the standing promo skip block is untouched by the rewrite.
    assert 'PROMOTIONAL / MARKETING EMAILS even if they contain dates' in prompt
