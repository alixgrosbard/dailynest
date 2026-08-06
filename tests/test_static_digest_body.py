"""STATIC_DIGEST_BODY_ENABLED (founder directive, 2026-08-05; scope narrowed
2026-08-06).

Original ask: "remove from all emails your headline and subheadlines that
could be gue[ss] that go wrong, like '5 more things today' 'today looks
clear' just pick one headline. We don't need another place to make a
mistake for no reason."

Founder decision 2026-08-06: the SUBJECT LINE STAYS DYNAMIC AS-IS. This flag
only covers the BODY. When ON:
  - the daily/tomorrow hero H1 (_v2_compose_daily_headline, including the
    Sunday forward-looking override)
  - the "From this week" class-newsletter recap hero
    (_v2_compose_recap_headline -- a separate composer that renders in the
    same H1 slot)
all collapse to one fixed, content-free string: STATIC_DIGEST_HEADLINE_TEXT
("Your daily briefing"). The warm narrative paragraph under the hero
(_v2_narrative_html, driven by the AI summary -- the single most
guess-prone body surface) is dropped entirely rather than replaced.

The subject line and its pre-send AI review (_review_subject_headline) are
NOT gated -- subject stays fully dynamic. Only the HEADLINE half of that
review is neutralized when this flag is on, since a fixed headline can't be
"wrong" and a flagged-but-static headline could only ever produce alert
noise with no possible fix behind it.

NOT covered (a separate decision if wanted later): the inbox preheader
snippet, which behaves like a second subject line in the mail client's list
view rather than body content.

When OFF, every path is byte-identical to pre-existing behavior; the
pre-existing subject test suites (test_subject_lead.py, test_subject_voice.py,
test_subject_today_first.py, etc.) are the proof for that and are
intentionally left untouched.
"""
import datetime as _dt

import pytest

from digest_sender import (
    DigestSender,
    STATIC_DIGEST_HEADLINE_TEXT,
    _static_digest_body_enabled,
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


class TestFlagHelper:
    def test_default_off(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        assert _static_digest_body_enabled() is False

    @pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', 'TRUE', 'On'])
    def test_truthy_values_turn_it_on(self, monkeypatch, val):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', val)
        assert _static_digest_body_enabled() is True

    @pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', ''])
    def test_offish_values_stay_off(self, monkeypatch, val):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', val)
        assert _static_digest_body_enabled() is False


class TestSubjectStaysDynamic:
    """Founder decision 2026-08-06: this flag must NEVER touch the subject
    line, in either state. Proves the flag is a no-op for
    _generate_subject_v2 / _generate_subject regardless of ON or OFF."""

    @pytest.mark.parametrize('flag_val', ['1', None])
    @pytest.mark.parametrize('parsed,state', [
        (EMPTY_DAY, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW),
        (HUGE_DAY, DIGEST_STATE_TODAY_POPULATED),
        (COMBINED_SHAPE, DIGEST_STATE_TOMORROW_POPULATED),
    ])
    def test_subject_never_becomes_static(self, monkeypatch, flag_val,
                                           parsed, state):
        if flag_val is None:
            monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        else:
            monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', flag_val)
        s = _sender()
        s._v2_digest_state = state
        assert s._generate_subject_v2(parsed) != STATIC_DIGEST_HEADLINE_TEXT

    def test_top_level_dispatcher_also_stays_dynamic(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
        assert s._generate_subject(HUGE_DAY) != STATIC_DIGEST_HEADLINE_TEXT

    def test_empty_day_still_says_your_days_clear_with_flag_on(self,
                                                                monkeypatch):
        """Spot-check the exact known incident string still ships in the
        subject -- proving this flag genuinely never reaches it, on OR off.
        The full dynamic contract lives in the pre-existing subject suites."""
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')
        s = _sender()
        s._v2_digest_state = None  # force the legacy/lead path
        subj = s._generate_subject_v2(EMPTY_DAY)
        assert subj != STATIC_DIGEST_HEADLINE_TEXT
        assert 'clear' in subj.lower()


class TestHeroHeadlineFlagOn:
    """_v2_compose_daily_headline is the body-headline equivalent of the
    old subject dispatcher — same guessable-count/guessable-item/guessable-
    'clear' risk, so it gets the static early branch (subject does not)."""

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
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        coral, closer = s._v2_compose_daily_headline(
            sc, actions, this_week, state=state, coming_up=coming_up)
        assert coral == STATIC_DIGEST_HEADLINE_TEXT
        assert closer == ""

    def test_rendered_html_hero_is_static_and_never_double_punctuated(
            self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        html = s._generate_html_v2(HUGE_DAY, 18)
        assert f'>{STATIC_DIGEST_HEADLINE_TEXT}.<' in html
        assert f'{STATIC_DIGEST_HEADLINE_TEXT}..' not in html

    def test_sunday_override_does_not_clobber_static_hero(self, monkeypatch):
        """Sunday sends override greeting_html with a SEPARATE hardcoded
        string OUTSIDE _v2_compose_daily_headline; must be gated too."""
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        s._is_sunday_send = True
        html = s._generate_html_v2(HUGE_DAY, 18)
        assert f'>{STATIC_DIGEST_HEADLINE_TEXT}.<' in html
        assert 'week' not in html.split('dn-headline')[1][:200].lower() \
            if 'dn-headline' in html else True

    def test_sunday_override_still_fires_when_flag_off(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        s = _sender()
        s._is_sunday_send = True
        html = s._generate_html_v2(HUGE_DAY, 18)
        assert 'The week' in html


class TestHeroHeadlineFlagOff:
    def test_flag_off_still_uses_dynamic_hero(self, monkeypatch):
        """Flag off -> whatever the existing state/count/hero-horizon logic
        would have produced (unrelated to this change) is untouched; it is
        simply never the new static string."""
        monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        s = _sender()
        coral, closer = s._v2_compose_daily_headline(
            [], [], [], state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
            coming_up=[])
        assert coral != STATIC_DIGEST_HEADLINE_TEXT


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
    class newsletter that week would get a still-guessable (AI-paraphrased)
    body headline even with the daily hero and subject otherwise settled."""

    def test_composer_returns_static_text(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        coral, closer = s._v2_compose_recap_headline(
            CLASS_LIFE_WEEK['class_life'],
            magazine_headline=CLASS_LIFE_WEEK['recap_magazine_headline'])
        assert coral == STATIC_DIGEST_HEADLINE_TEXT
        assert closer == ""

    def test_rendered_recap_hero_is_static(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        html = s._generate_html_v2(CLASS_LIFE_WEEK, 18)
        assert 'dn-recap-headline' in html
        assert f'>{STATIC_DIGEST_HEADLINE_TEXT}.<' in html
        assert 'garden' not in html.split('dn-recap-headline')[1][:300].lower()


class TestRecapHeadlineFlagOff:
    def test_flag_off_still_uses_magazine_headline(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        s = _sender()
        coral, closer = s._v2_compose_recap_headline(
            CLASS_LIFE_WEEK['class_life'],
            magazine_headline=CLASS_LIFE_WEEK['recap_magazine_headline'])
        assert coral != STATIC_DIGEST_HEADLINE_TEXT
        assert coral == 'A week of garden discoveries and new friendships'


class TestNarrativeFlagOn:
    """_v2_narrative_html is the single most guess-prone body surface (ships
    freeform AI text, already carries 3 guardrails from prior incidents).
    Dropped entirely rather than replaced with a fixed sentence -- a static
    line repeated under a static headline every day would read strange."""

    def test_narrative_is_empty_on_populated_day(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        parsed = dict(HUGE_DAY)
        parsed['summary'] = 'Jack has a big day with 12 things going on.'
        html = s._v2_narrative_html(
            parsed, parsed['schedule_changes'], parsed['action_items'],
            parsed['events'], [], state=DIGEST_STATE_TODAY_POPULATED)
        assert html == ''

    def test_narrative_is_empty_on_quiet_day(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        html = s._v2_narrative_html(
            EMPTY_DAY, [], [], [], [],
            state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
        assert html == ''

    def test_rendered_digest_has_no_narrative_paragraph(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        s = _sender()
        parsed = dict(HUGE_DAY)
        parsed['summary'] = 'Jack has a big day with 12 things going on.'
        html = s._generate_html_v2(parsed, 18)
        assert 'big day' not in html.lower()
        assert '12 things' not in html.lower()


class TestNarrativeFlagOff:
    def test_flag_off_still_uses_ai_summary(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        s = _sender()
        parsed = dict(HUGE_DAY)
        parsed['summary'] = 'A wildly specific and identifiable sentence here.'
        html = s._v2_narrative_html(
            parsed, parsed['schedule_changes'], parsed['action_items'],
            parsed['events'], [], state=DIGEST_STATE_TODAY_POPULATED)
        assert html != ''


class TestReviewSubjectHeadline:
    """The pre-send AI critic (_review_subject_headline) still runs and can
    still correct the SUBJECT when this flag is on -- subject stays fully
    reviewed. Only the HEADLINE half of its verdict is neutralized, since a
    fixed headline can't be wrong and headline correction is never
    auto-applied anyway (a flagged-but-static headline could only ever
    produce alert noise with no possible fix behind it)."""

    def _wire_review(self, monkeypatch, result):
        import radar_critic
        monkeypatch.setattr(radar_critic, 'subject_review_enabled',
                             lambda email: True)
        monkeypatch.setattr(radar_critic, 'build_subject_review_llm_call',
                             lambda: (lambda prompt: '{}'))
        monkeypatch.setattr(radar_critic, 'review_subject_headline',
                             lambda *a, **k: dict(result))

    def _sender_with_db(self):
        s = _sender(email=FOUNDER)

        class _FakeDb:
            def get_user(self, uid):
                return {'email': FOUNDER}

        s.db = _FakeDb()
        s.user_id = 'u1'
        return s

    def test_subject_still_corrected_when_flag_on(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        self._wire_review(monkeypatch, {
            'subject_ok': False, 'headline_ok': True, 'issues': ['wrong item'],
            'suggested_subject': 'Corrected subject', 'suggested_headline': None,
        })
        s = self._sender_with_db()
        out = s._review_subject_headline(
            'Original subject', f'<h1 class="dn-headline">{STATIC_DIGEST_HEADLINE_TEXT}.</h1>', {})
        assert out == 'Corrected subject'

    def test_headline_flag_never_triggers_alert_when_flag_on(self, monkeypatch):
        monkeypatch.setenv('STATIC_DIGEST_BODY_ENABLED', '1')
        self._wire_review(monkeypatch, {
            'subject_ok': True, 'headline_ok': False,
            'issues': ['headline does not match content'],
            'suggested_subject': None,
            'suggested_headline': 'A more specific headline',
        })
        s = self._sender_with_db()
        alerts = []
        import notifications
        monkeypatch.setattr(notifications, 'send_alert_email',
                             lambda *a, **k: alerts.append(a))
        out = s._review_subject_headline(
            'Original subject', f'<h1 class="dn-headline">{STATIC_DIGEST_HEADLINE_TEXT}.</h1>', {})
        assert out == 'Original subject'
        assert alerts == []

    def test_headline_flag_still_alerts_when_flag_off(self, monkeypatch):
        monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        self._wire_review(monkeypatch, {
            'subject_ok': True, 'headline_ok': False,
            'issues': ['headline does not match content'],
            'suggested_subject': None,
            'suggested_headline': 'A more specific headline',
        })
        s = self._sender_with_db()
        alerts = []
        import notifications
        monkeypatch.setattr(notifications, 'send_alert_email',
                             lambda *a, **k: alerts.append(a))
        out = s._review_subject_headline(
            'Original subject', '<h1 class="dn-headline">5 on the calendar today.</h1>', {})
        assert out == 'Original subject'
        assert len(alerts) == 1

    def test_review_still_runs_when_flag_off(self, monkeypatch):
        """Sanity check: with the flag off (the pre-existing default),
        the review path is at least reached and fails open with no db."""
        monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)
        s = _sender(email=FOUNDER)
        s.db = None
        s.user_id = None
        out = s._review_subject_headline('some subject', '<h1></h1>', {})
        assert out == 'some subject'
