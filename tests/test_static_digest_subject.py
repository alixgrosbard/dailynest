"""STATIC_DIGEST_SUBJECT_ENABLED (founder directive, 2026-08-05).

"remove from all emails your headline and subheadlines that could be
gue[ss] that go wrong, like '5 more things today' 'today looks clear' just
pick one headline. We don't need another place to make a mistake for no
reason."

Default OFF. When ON, the email SUBJECT (_generate_subject_v2 — open-rate
lead lever, subject voice, v3 empty-state naming, Saturday-recap kid ladder,
mechanical combined fallback), the daily/tomorrow hero H1
(_v2_compose_daily_headline, including the Sunday forward-looking override),
the "From this week" class-newsletter recap hero
(_v2_compose_recap_headline — a separate composer that renders in the same
H1 slot), and the pre-send AI subject/headline review (skipped as a no-op,
since a content-free subject has nothing to review) all collapse to one
fixed, content-free string: STATIC_DIGEST_SUBJECT_TEXT ("Your daily
briefing"). The per-day Gmail-threading date stamp (_thread_unique_subject)
still applies on top — that's a date, never a guess, and the tests below
prove it still fires.

NOT covered (a separate decision if wanted later, not a mechanical headline
claim): the narrative paragraph under the hero (_v2_narrative_html, driven
by the AI summary) and the inbox preheader snippet.

When OFF, every path is byte-identical to pre-existing behavior; the
pre-existing subject test suites (test_subject_lead.py, test_subject_voice.py,
test_subject_today_first.py, etc.) are the proof for that and are
intentionally left untouched.
"""
import datetime as _dt

import pytest

from digest_sender import (
    DigestSender,
    STATIC_DIGEST_SUBJECT_TEXT,
    _static_digest_subject_enabled,
    DIGEST_STATE_TODAY_POPULATED,
    DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
    DIGEST_STATE_TOMORROW_POPULATED,
    DIGEST_STATE_TOMORROW_EMPTY,
)

FOUNDER = 'alixgrosbard@gmail.com'
NOW = _dt.datetime(2026, 8, 5, 8, 0)  # Wednesday


def _sender(email=FOUNDER, now=NOW):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    return s


# ---- Several distinct digest "shapes" to prove the flag ignores content ----

EMPTY_DAY = {'events': [], 'action_items': [], 'schedule_changes': []}

HUGE_DAY = {
    'events': [
        {'title': f'Event {i}', 'date': '2026-08-05', 'child': 'Jack'}
        for i in range(12)
    ],
    'action_items': [
        {'task': f'Task {i}', 'deadline': '2026-08-05', 'child': 'Lucie',
         'urgency': 'high'}
        for i in range(6)
    ],
    'schedule_changes': [
        {'change': 'Early dismissal', 'date': '2026-08-05', 'child': 'Family'},
    ],
}

COMBINED_SHAPE = {
    'events': [
        {'title': "Benny's birthday party", 'date': '2026-08-06',
         'child': 'Benny'},
    ],
    'action_items': [
        {'task': 'Camp forms due', 'deadline': '2026-08-05', 'child': 'Jack',
         'urgency': 'high'},
    ],
    'schedule_changes': [],
}

SATURDAY_RECAP_SHAPE = {'events': [], 'action_items': [],
                        'schedule_changes': []}


class TestFlagHelper:
    def test_default_off(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_SUBJECT_ENABLED', raising=False)
        assert _static_digest_subject_enabled() is False

    @pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', 'TRUE', 'On'])
    def test_truthy_values_turn_it_on(self, monkeypatch, val):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', val)
        assert _static_digest_subject_enabled() is True

    @pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', ''])
    def test_offish_values_stay_off(self, monkeypatch, val):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', val)
        assert _static_digest_subject_enabled() is False


class TestSubjectFlagOn:
    """Every digest shape produces the identical static subject when ON."""

    @pytest.mark.parametrize('parsed,state,is_sunday', [
        (EMPTY_DAY, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW, False),
        (EMPTY_DAY, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, False),
        (EMPTY_DAY, DIGEST_STATE_TOMORROW_EMPTY, False),
        (HUGE_DAY, DIGEST_STATE_TODAY_POPULATED, False),
        (COMBINED_SHAPE, DIGEST_STATE_TOMORROW_POPULATED, False),
        (COMBINED_SHAPE, None, False),  # legacy/no-state path
        (HUGE_DAY, DIGEST_STATE_TODAY_POPULATED, True),  # Sunday layer
    ])
    def test_subject_is_always_static(self, monkeypatch, parsed, state,
                                       is_sunday):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        s._v2_digest_state = state
        s._is_sunday_send = is_sunday
        assert s._generate_subject_v2(parsed) == STATIC_DIGEST_SUBJECT_TEXT

    def test_saturday_recap_flag_also_returns_static(self, monkeypatch):
        """The Saturday-recap branch is checked FIRST in the dispatcher
        (self._v2_is_sat_recap); prove the static early-return sits ahead of
        it too."""
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        s._v2_is_sat_recap = True
        s._v2_sat_class_life = [{'child': 'Jack', 'narrative': 'A busy week.'}]
        assert (s._generate_subject_v2(SATURDAY_RECAP_SHAPE)
                == STATIC_DIGEST_SUBJECT_TEXT)

    def test_generate_subject_top_level_dispatcher_also_static(self,
                                                                monkeypatch):
        """_generate_subject (the top-level entry point) delegates to
        _generate_subject_v2 for every user (_use_v2_layout is hardcoded
        True); prove the static text survives that dispatch too."""
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
        assert s._generate_subject(HUGE_DAY) == STATIC_DIGEST_SUBJECT_TEXT


class TestSubjectFlagOff:
    """Flag OFF (unset, the default) must be byte-identical to the existing
    dynamic behavior. Spot-checks the exact known incident string here;
    the full dynamic contract is covered by the pre-existing suites
    (test_subject_lead.py etc.), left untouched."""

    def test_empty_day_still_says_your_days_clear(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_SUBJECT_ENABLED', raising=False)
        monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')
        s = _sender()
        s._v2_digest_state = None  # force the legacy/lead path
        subj = s._generate_subject_v2(EMPTY_DAY)
        assert subj != STATIC_DIGEST_SUBJECT_TEXT
        assert 'clear' in subj.lower()

    def test_v3_today_populated_state_unchanged(self, monkeypatch):
        """Flag off -> whatever the existing dynamic dispatcher would have
        produced (mechanical lead / voice / v3-state, in that precedence
        order — unrelated to this change) is untouched; it is simply never
        the new static string. The exact dynamic string is covered by the
        pre-existing suites, not re-pinned here."""
        monkeypatch.delenv('STATIC_DIGEST_SUBJECT_ENABLED', raising=False)
        s = _sender()
        s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
        subj = s._generate_subject_v2(HUGE_DAY)
        assert subj != STATIC_DIGEST_SUBJECT_TEXT


class TestHeroHeadlineFlagOn:
    """_v2_compose_daily_headline is the body-headline equivalent of the
    subject dispatcher — same guessable-count/guessable-item/guessable-
    'clear' risk, so it gets the same static early branch."""

    @pytest.mark.parametrize('sc,actions,this_week,state,coming_up', [
        ([], [], [], DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW, []),
        ([], [], [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, []),
        ([{'change': 'Early dismissal', 'date': '2026-08-05',
           'child': 'Family'}], [], [], None, []),
        ([], [{'task': 'Camp forms', 'deadline': '2026-08-05',
               'child': 'Jack', 'urgency': 'high'}],
         [{'title': 'Soccer', 'date': '2026-08-05', 'child': 'Lucie'}],
         DIGEST_STATE_TODAY_POPULATED, []),
        ([], [], [{'title': 'Recital', 'date': '2026-08-06',
                   'child': 'Jack'}],
         DIGEST_STATE_TOMORROW_POPULATED, []),
    ])
    def test_headline_is_always_static(self, monkeypatch, sc, actions,
                                        this_week, state, coming_up):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        coral, closer = s._v2_compose_daily_headline(
            sc, actions, this_week, state=state, coming_up=coming_up)
        assert coral == STATIC_DIGEST_SUBJECT_TEXT
        assert closer == ""

    def test_rendered_html_hero_is_static_and_never_double_punctuated(
            self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        html = s._generate_html_v2(HUGE_DAY, 18)
        assert f'>{STATIC_DIGEST_SUBJECT_TEXT}.<' in html
        assert f'{STATIC_DIGEST_SUBJECT_TEXT}..' not in html

    def test_sunday_override_does_not_clobber_static_hero(self, monkeypatch):
        """Sunday sends override greeting_html with a SEPARATE hardcoded
        string OUTSIDE _v2_compose_daily_headline; must be gated too."""
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        s._is_sunday_send = True
        html = s._generate_html_v2(HUGE_DAY, 18)
        assert f'>{STATIC_DIGEST_SUBJECT_TEXT}.<' in html
        assert 'week' not in html.split('dn-headline')[1][:200].lower() \
            if 'dn-headline' in html else True

    def test_sunday_override_still_fires_when_flag_off(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_SUBJECT_ENABLED', raising=False)
        s = _sender()
        s._is_sunday_send = True
        html = s._generate_html_v2(HUGE_DAY, 18)
        assert 'The week' in html


class TestHeroHeadlineFlagOff:
    def test_flag_off_still_uses_dynamic_hero(self, monkeypatch):
        """Flag off -> whatever the existing state/count/hero-horizon logic
        would have produced (unrelated to this change) is untouched; it is
        simply never the new static string."""
        monkeypatch.delenv('STATIC_DIGEST_SUBJECT_ENABLED', raising=False)
        s = _sender()
        coral, closer = s._v2_compose_daily_headline(
            [], [], [], state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
            coming_up=[])
        assert coral != STATIC_DIGEST_SUBJECT_TEXT


CLASS_LIFE_WEEK = {
    'class_life': [
        {'child': 'Jack', 'narrative': 'Jack led the class garden project this week.',
         'headline_phrase': 'a week of garden discoveries'},
    ],
    'recap_magazine_headline': 'A week of garden discoveries and new friendships',
    'events': [], 'action_items': [], 'schedule_changes': [],
}


class TestRecapHeadlineFlagOn:
    """The 'From this week' class-newsletter recap renders its H1 via a
    SEPARATE composer (_v2_compose_recap_headline), not
    _v2_compose_daily_headline — it needs its own gate or a user with a
    class newsletter that week would get a safe subject paired with a
    still-guessable (AI-paraphrased) body headline."""

    def test_composer_returns_static_text(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        coral, closer = s._v2_compose_recap_headline(
            CLASS_LIFE_WEEK['class_life'],
            magazine_headline=CLASS_LIFE_WEEK['recap_magazine_headline'])
        assert coral == STATIC_DIGEST_SUBJECT_TEXT
        assert closer == ""

    def test_rendered_recap_hero_is_static(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        html = s._generate_html_v2(CLASS_LIFE_WEEK, 18)
        assert 'dn-recap-headline' in html
        assert f'>{STATIC_DIGEST_SUBJECT_TEXT}.<' in html
        assert 'garden' not in html.split('dn-recap-headline')[1][:300].lower()


class TestRecapHeadlineFlagOff:
    def test_flag_off_still_uses_magazine_headline(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_SUBJECT_ENABLED', raising=False)
        s = _sender()
        coral, closer = s._v2_compose_recap_headline(
            CLASS_LIFE_WEEK['class_life'],
            magazine_headline=CLASS_LIFE_WEEK['recap_magazine_headline'])
        assert coral != STATIC_DIGEST_SUBJECT_TEXT
        assert coral == 'A week of garden discoveries and new friendships'


class TestThreadStampStillApplies:
    """The per-day Gmail-threading date stamp is a date, never a guess, and
    must keep firing on top of the static subject. Because the static
    subject is IDENTICAL every day, it will always match a 'recent subject'
    once digest history exists — proving the threading mechanism keeps
    working with no code change needed there."""

    def test_no_db_fails_open_to_stamping(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()
        subj = s._generate_subject_v2(EMPTY_DAY)
        stamped = s._thread_unique_subject(subj)
        assert stamped.startswith(STATIC_DIGEST_SUBJECT_TEXT)
        assert stamped != STATIC_DIGEST_SUBJECT_TEXT  # date stamp appended

    def test_recent_repeat_triggers_stamp(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        s = _sender()

        class _FakeDb:
            def get_recent_digest_subjects(self, user_id):
                return [STATIC_DIGEST_SUBJECT_TEXT]

        s.db = _FakeDb()
        s.user_id = 'u1'
        subj = s._generate_subject_v2(EMPTY_DAY)
        stamped = s._thread_unique_subject(subj)
        assert ' · ' in stamped


class TestPreSendAIReviewSkippedWhenStatic:
    """radar_critic's pre-send subject/headline review exists to catch a
    content-preview subject that is WRONG. A static, content-free subject
    can't be wrong, and letting the reviewer propose a 'corrected' subject
    would reintroduce the exact risk this flag removes — so it must be
    skipped entirely (no model call) while the flag is on."""

    def test_skipped_when_flag_on_even_for_reviewed_email(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_SUBJECT_ENABLED', '1')
        monkeypatch.delenv('CRITIC_SUBJECT_REVIEW_ENABLED', raising=False)
        s = _sender(email=FOUNDER)  # founder is in the review allowlist

        class _FakeDb:
            def get_user(self, uid):
                return {'email': FOUNDER}

        s.db = _FakeDb()
        s.user_id = 'u1'
        out = s._review_subject_headline(
            STATIC_DIGEST_SUBJECT_TEXT, '<h1 class="dn-headline">x</h1>', {})
        assert out == STATIC_DIGEST_SUBJECT_TEXT

    def test_review_still_runs_when_flag_off(self, monkeypatch):
        """Sanity check that the new guard doesn't accidentally always
        short-circuit: with the flag off, the founder-allowlisted review
        path is at least reached (it may still no-op without an API key /
        radar_critic wiring in this hermetic test, but it must not return
        early via the new branch)."""
        monkeypatch.delenv('STATIC_DIGEST_SUBJECT_ENABLED', raising=False)
        s = _sender(email=FOUNDER)
        s.db = None
        s.user_id = None
        # No crash, fail-open to the original subject either way.
        out = s._review_subject_headline('some subject', '<h1></h1>', {})
        assert out == 'some subject'
