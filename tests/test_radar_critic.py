"""Tests for radar_critic — the upstream per-item AI critic.

TDD: written before the implementation. The critic is a second AI pass that
judges each extracted "thing" (radar_extract shape) BEFORE it's resolved into
the radar store. It AUGMENTS the deterministic family_filters guards, never
replaces them, and is conservative: only acts on DROP/DEMOTE at confidence
>= 0.8, KEEPs everything on low confidence or on critic failure (fail-open).
"""

import radar_critic


TODAY = '2026-06-13'

ROSTER = [
    {'name': 'Julian', 'school': 'SchoolDoc Academy', 'grade': '3'},
    {'name': 'Tess', 'school': 'SchoolDoc Academy', 'grade': '1'},
]


# --- thing builders -----------------------------------------------------------

def _thing(title, kind='dated', date=None, span=None, **extra):
    t = {
        'title': title,
        'kind': kind,
        'date': date,
        'time': None,
        'end_date': None,
        'kids': extra.pop('kids', []),
        'audience': extra.pop('audience', 'kid'),
        'org': extra.pop('org', None),
        'location': None,
        'details': extra.pop('details', []),
        'rsvp': extra.pop('rsvp', None),
        'span': span,
    }
    t.update(extra)
    return t


def _meta(body='', sender='', subject='', date=TODAY):
    return {'id': 'em1', 'sender': sender, 'subject': subject,
            'date': date, 'body': body}


# --- fake llm -----------------------------------------------------------------

def _fake_llm(verdicts):
    """Returns an llm_call that emits the given {id: (verdict, conf, reason)}
    map as the critic's JSON response, ignoring the prompt."""
    import json

    def _call(prompt):
        out = {'verdicts': [
            {'id': i, 'verdict': v, 'confidence': c, 'reason': r}
            for i, (v, c, r) in verdicts.items()]}
        return json.dumps(out)
    return _call


def _crash_llm(prompt):
    raise RuntimeError('boom')


# --- the 14-ToS-clause fixture (jpkafenbaum SchoolDoc) ------------------------

_TOS_TITLES = [
    'Send written notice to opt out of the arbitration agreement',
    'Abide by all copyright notices and trademark rules',
    'Review the terms of service before continuing',
    'Read the privacy policy carefully',
    'Do not violate the terms and conditions of use',
    'Acknowledge the User Submissions clause',
    'Note your Company User ID for support',
    'Comply with all trademark rules in the platform',
    'Contact legal@docnetwork.org with disputes',
    'Contact privacy@docnetwork.org for data requests',
    'Consult with your wireless carrier to determine what rates and charges apply',
    'Contact support@docnetwork.org immediately if you deleted your account',
    'You agree to the Terms on your behalf and provide accurate account '
    'registration information',
    'Third-party websites are governed by their own policies; the Services '
    'are provided as-is',
]


def _tos_things():
    return [_thing(t, kind='deadline', date=TODAY,
                   span='today', kids=['Julian']) for t in _TOS_TITLES]


# =============================================================================


class TestDeterministicFloor:
    """The family_filters guards always run, even with llm_call=None, and a
    thing they flag is dropped WITHOUT spending an AI verdict."""

    def test_tos_clauses_dropped_by_floor_no_llm(self):
        things = _tos_things()
        out = radar_critic.review_things(
            things, _meta(sender='noreply@docnetwork.org',
                          subject='Complete your profile'),
            ROSTER, llm_call=None)
        # All 14 ToS clauses are legal boilerplate -> deterministic drop.
        assert len(out['kept']) == 0
        assert len(out['rejected']) == 14
        for r in out['rejected']:
            assert out['reasons'][id(r)].startswith('legal_boilerplate')

    def test_festival_dropped_by_floor_no_llm(self):
        festival = _thing(
            'Camp Flog Gnaw Carnival Day 2',
            details=[{'text': 'Advance sale passes and VIP hotel package',
                      'span': None}],
            kids=['Julian'])
        out = radar_critic.review_things(
            [festival],
            _meta(sender='Camp Flog Gnaw <info@camp.com>',
                  subject='Lineup announced — passes on sale'),
            ROSTER, llm_call=None)
        assert len(out['kept']) == 0
        assert len(out['rejected']) == 1
        assert 'festival' in out['reasons'][id(out['rejected'][0])]

    def test_real_item_survives_floor_with_no_llm(self):
        party = _thing("Owen's birthday party", date='2026-06-20', span='June 20',
                       kids=['Tess'])
        out = radar_critic.review_things(
            [party], _meta(), ROSTER, llm_call=None)
        assert len(out['kept']) == 1
        assert out['kept'][0]['title'] == "Owen's birthday party"
        assert len(out['rejected']) == 0

    def test_floor_does_not_spend_ai_verdict(self):
        """A deterministic-dropped thing is not sent to the LLM (cost saver):
        the LLM keeps everything, but the ToS clause is still dropped."""
        calls = []

        def _spy_llm(prompt):
            calls.append(prompt)
            return '{"verdicts": []}'  # LLM keeps everything (no DROP verdicts)

        things = _tos_things() + [
            _thing("Owen's party", date='2026-06-20', span='June 20',
                   kids=['Tess'])]
        out = radar_critic.review_things(
            things, _meta(), ROSTER, llm_call=_spy_llm)
        # 14 dropped by floor; the real party survives.
        assert len(out['rejected']) == 14
        assert len(out['kept']) == 1
        # The prompt the LLM saw must NOT contain the ToS titles (they were
        # dropped before the AI pass).
        assert calls, "LLM should have been called for the survivor"
        assert 'arbitration' not in calls[0].lower()


class TestAICritic:
    """The AI verdicts on the deterministic survivors."""

    def test_ai_drops_at_high_confidence(self):
        adult = _thing('Parent wine-down social', date='2026-06-20',
                       span='June 20', audience='adult')
        out = radar_critic.review_things(
            [adult], _meta(), ROSTER,
            llm_call=_fake_llm({'t0': ('DROP', 0.95, 'adult social, no kid')}))
        assert len(out['rejected']) == 1
        assert out['reasons'][id(out['rejected'][0])] == 'critic_drop:adult social, no kid'

    def test_low_confidence_drop_is_kept(self):
        """Conservative: a DROP below the 0.8 floor is KEPT (the strict gate +
        deterministic guards are the backstop)."""
        borderline = _thing('Community sing-along', date='2026-06-20',
                            span='June 20')
        out = radar_critic.review_things(
            [borderline], _meta(), ROSTER,
            llm_call=_fake_llm({'t0': ('DROP', 0.5, 'maybe adult')}))
        assert len(out['kept']) == 1
        assert len(out['rejected']) == 0

    def test_keep_verdict_keeps(self):
        camp = _thing('First day of Camp Ramaquois', date='2026-06-23',
                      span='June 23', kids=['Julian'])
        out = radar_critic.review_things(
            [camp], _meta(), ROSTER,
            llm_call=_fake_llm({'t0': ('KEEP', 0.99, 'real camp event')}))
        assert len(out['kept']) == 1
        assert len(out['rejected']) == 0

    def test_unknown_verdict_keeps(self):
        """A garbled verdict string is treated conservatively as KEEP."""
        thing = _thing('School picture day', date='2026-06-18', span='June 18',
                       kids=['Tess'])
        out = radar_critic.review_things(
            [thing], _meta(), ROSTER,
            llm_call=_fake_llm({'t0': ('???', 0.99, 'nonsense')}))
        assert len(out['kept']) == 1


class TestDuplicateVetoGuard:
    """A duplicate-reasoned DROP is only honored when another item in the same
    batch shares a distinctive title token. Distinct theme days are NOT
    duplicates of each other and must survive (the Ramapo parent-guide bug)."""

    def test_distinct_theme_days_not_dropped_as_duplicates(self):
        things = [
            _thing('Wacky Day', date='2026-07-01', span='July 1', kids=['Julian']),
            _thing('Week 5: Superhero Day', date='2026-07-08', span='July 8',
                   kids=['Julian']),
            _thing('Week 6: Camouflage Day', date='2026-07-15', span='July 15',
                   kids=['Julian']),
            _thing('Red White & Blue Day', date='2026-07-04', span='July 4',
                   kids=['Julian']),
        ]
        # The AI lumps the latter three as duplicates at high confidence.
        out = radar_critic.review_things(
            things, _meta(body='theme day calendar'), ROSTER,
            llm_call=_fake_llm({
                't0': ('KEEP', 0.95, 'real theme day'),
                't1': ('DROP', 0.95, 'duplicate of another item'),
                't2': ('DROP', 0.95, 'duplicate theme day'),
                't3': ('DROP', 0.95, 'dup of week format'),
            }))
        # No distinctive token is shared across these days -> all kept.
        assert len(out['rejected']) == 0
        kept_titles = {t['title'] for t in out['kept']}
        assert kept_titles == {
            'Wacky Day', 'Week 5: Superhero Day', 'Week 6: Camouflage Day',
            'Red White & Blue Day'}

    def test_genuine_green_out_duplicate_is_dropped(self):
        things = [
            _thing('Ramapo Green Out (Theme Day Week 8)', date='2026-07-29',
                   span='July 29', kids=['Julian']),
            _thing('Ramapo Country Day Camp Theme Day — Ramapo Green Out',
                   date='2026-07-29', span='July 29', kids=['Julian']),
        ]
        out = radar_critic.review_things(
            things, _meta(body='green out day'), ROSTER,
            llm_call=_fake_llm({
                't0': ('KEEP', 0.95, 'real'),
                't1': ('DROP', 0.95, 'duplicate of Green Out'),
            }))
        # Shared distinctive token "green"/"out" -> the drop is honored.
        assert len(out['rejected']) == 1
        assert 'Green Out' in out['rejected'][0]['title']

    def test_genuine_magic_show_duplicate_is_dropped(self):
        things = [
            _thing('Magic Show (Week 5)', date='2026-07-08', span='July 8',
                   kids=['Tess']),
            _thing('Ramapo Camp — Magic Show', date='2026-07-08', span='July 8',
                   kids=['Tess']),
        ]
        out = radar_critic.review_things(
            things, _meta(body='magic show'), ROSTER,
            llm_call=_fake_llm({
                't0': ('KEEP', 0.95, 'real'),
                't1': ('DROP', 0.95, 'duplicate magic show'),
            }))
        assert len(out['rejected']) == 1
        assert 'Magic Show' in out['rejected'][0]['title']

    def test_non_duplicate_drop_unaffected_by_guard(self):
        """The guard only touches duplicate-reasoned drops. A normal adult-event
        drop still drops even with no sibling sharing a token."""
        adult = _thing('Parent wine-down social', date='2026-07-02',
                       span='July 2', audience='adult')
        out = radar_critic.review_things(
            [adult], _meta(), ROSTER,
            llm_call=_fake_llm({'t0': ('DROP', 0.95, 'adult social, no kid')}))
        assert len(out['rejected']) == 1


class TestReceiptDemote:
    """DEMOTE_DATELESS and failed receipt cross-check null the date, never
    drop the thing."""

    def test_demote_verdict_nulls_date(self):
        # The date IS in the span, but the critic judges it ungrounded.
        thing = _thing('Field trip', kind='dated', date='2026-06-20',
                       span='sometime next week', kids=['Julian'])
        out = radar_critic.review_things(
            [thing], _meta(body='sometime next week'), ROSTER,
            llm_call=_fake_llm({'t0': ('DEMOTE_DATELESS', 0.9,
                                       'date not actually stated')}))
        assert len(out['kept']) == 1
        kept = out['kept'][0]
        assert kept['date'] is None
        assert kept['kind'] == 'dateless'
        assert out['reasons'][id(kept)].startswith('critic_demote')

    def test_keep_with_good_receipt_stays_dated(self):
        thing = _thing('Field Day', kind='dated', date='2026-06-20',
                       span='June 20', kids=['Julian'])
        out = radar_critic.review_things(
            [thing], _meta(body='Field Day is on June 20'), ROSTER,
            llm_call=_fake_llm({'t0': ('KEEP', 0.95, 'grounded')}))
        kept = out['kept'][0]
        assert kept['date'] == '2026-06-20'
        assert kept['kind'] == 'dated'

    def test_failed_receipt_demotes_even_on_keep(self):
        """A KEEP whose date span does not resolve to the claimed date in the
        source is demoted dateless (receipt cross-check). Never invent."""
        thing = _thing('Recital', kind='dated', date='2026-12-25',
                       span='in the new year', kids=['Tess'])
        out = radar_critic.review_things(
            [thing], _meta(body='the recital is in the new year'), ROSTER,
            llm_call=_fake_llm({'t0': ('KEEP', 0.95, 'real recital')}))
        kept = out['kept'][0]
        assert kept['date'] is None
        assert kept['kind'] == 'dateless'

    def test_low_confidence_demote_keeps_date(self):
        """A DEMOTE below the confidence floor leaves a well-grounded date
        alone (conservative)."""
        thing = _thing('Field Day', kind='dated', date='2026-06-20',
                       span='June 20', kids=['Julian'])
        out = radar_critic.review_things(
            [thing], _meta(body='Field Day is on June 20'), ROSTER,
            llm_call=_fake_llm({'t0': ('DEMOTE_DATELESS', 0.4, 'unsure')}))
        kept = out['kept'][0]
        assert kept['date'] == '2026-06-20'


class TestNoLLM:
    """llm_call=None -> only the deterministic floor applies; nothing else is
    dropped or demoted."""

    def test_none_llm_keeps_real_items(self):
        things = [
            _thing("Owen's party", date='2026-06-20', span='June 20',
                   kids=['Tess']),
            _thing('Parent gala', date='2026-06-21', span='June 21',
                   audience='adult'),
        ]
        out = radar_critic.review_things(things, _meta(), ROSTER, llm_call=None)
        assert len(out['kept']) == 2
        assert len(out['rejected']) == 0


class TestFailOpen:
    """A critic crash KEEPs everything — never block extraction on the critic."""

    def test_crash_keeps_all(self):
        things = [
            _thing("Owen's party", date='2026-06-20', span='June 20',
                   kids=['Tess']),
            _thing('Parent gala', date='2026-06-21', span='June 21',
                   audience='adult'),
        ]
        out = radar_critic.review_things(
            things, _meta(), ROSTER, llm_call=_crash_llm)
        assert len(out['kept']) == 2
        assert len(out['rejected']) == 0
        assert out.get('errors', 0) >= 1

    def test_garbage_response_keeps_all(self):
        things = [_thing("Owen's party", date='2026-06-20', span='June 20',
                         kids=['Tess'])]
        out = radar_critic.review_things(
            things, _meta(), ROSTER, llm_call=lambda p: 'not json at all')
        assert len(out['kept']) == 1
        assert len(out['rejected']) == 0


class TestPromptContent:
    """The prompt carries the DROP / DEMOTE_DATELESS / KEEP rubric."""

    def test_rubric_present(self):
        prompt = radar_critic.build_critic_prompt(
            [_thing("Owen's party", date='2026-06-20', span='June 20',
                    kids=['Tess'])],
            _meta(sender='a@b.com', subject='Party'), ROSTER)
        assert 'KEEP' in prompt
        assert 'DROP' in prompt
        assert 'DEMOTE_DATELESS' in prompt
        # Plain-language rubric anchors.
        low = prompt.lower()
        assert 'legal' in low or 'terms' in low
        assert 'marketing' in low or 'ad' in low or 'promo' in low
        assert 'duplicate' in low
        assert 'confidence' in low

    def test_prompt_uses_ids_not_titles_in_output_contract(self):
        prompt = radar_critic.build_critic_prompt(
            [_thing("Owen's party", date='2026-06-20', kids=['Tess'])],
            _meta(), ROSTER)
        # The thing's title appears (as input) and an id handle is present.
        assert 't0' in prompt


class TestResolveThingsWiring:
    """End-to-end through resolve_things: critic-rejected things land in the
    store as DISMISSED (recoverable), survivors resolve to active items."""

    FOUNDER = 'parent@example.com'

    def _user(self, temp_db):
        return temp_db.create_user(self.FOUNDER, 'g-critic-1', 'Parent')

    def test_rejected_thing_stored_dismissed(self, temp_db):
        from radar_resolver import resolve_things
        uid = self._user(temp_db)
        doc = {'id': 'em-c1', 'subject': 'Profile', 'date': None,
               'body': 'Send written notice to opt out of the arbitration '
                       'agreement. Owen birthday party June 20.'}
        things = [
            _thing('Send written notice to opt out of the arbitration '
                   'agreement', kind='deadline', date='2026-06-20',
                   span='June 20', kids=['Julian']),
            _thing("Owen's birthday party", kind='dated', date='2026-06-20',
                   span='June 20', kids=['Tess']),
        ]
        # No critic LLM injected; deterministic floor drops the ToS clause.
        summary = resolve_things(temp_db, uid, self.FOUNDER, [(doc, things)],
                                 '2026-06-13', critic_llm_call=None)
        active = temp_db.get_radar_items_for_user(uid, status='active')
        dismissed = temp_db.get_radar_items_for_user(uid, status='dismissed')
        active_titles = [i['title'] for i in active]
        assert "Owen's birthday party" in active_titles
        assert any('arbitration' in (i['title'] or '') for i in dismissed)
        # The dismissed row carries an auditable critic/floor reason.
        ds = [i for i in dismissed if 'arbitration' in (i['title'] or '')][0]
        assert (ds.get('status_reason') or '').startswith(
            ('legal_boilerplate', 'critic_drop'))
        assert summary['critic_dropped'] >= 1

    def test_ai_drop_stored_dismissed(self, temp_db):
        from radar_resolver import resolve_things
        uid = self._user(temp_db)
        doc = {'id': 'em-c2', 'subject': 'Gala', 'date': None,
               'body': 'Annual parent gala June 21.'}
        things = [_thing('Annual parent gala', kind='dated', date='2026-06-21',
                         span='June 21', audience='adult')]
        crit = _fake_llm({'t0': ('DROP', 0.95, 'adult gala no kid')})
        resolve_things(temp_db, uid, self.FOUNDER, [(doc, things)],
                       '2026-06-13', critic_llm_call=crit)
        dismissed = temp_db.get_radar_items_for_user(uid, status='dismissed')
        assert any('gala' in (i['title'] or '').lower() for i in dismissed)
        ds = [i for i in dismissed if 'gala' in (i['title'] or '').lower()][0]
        assert (ds.get('status_reason') or '').startswith('critic_drop')


class TestReportCounts:
    """The summary helper reports dropped/demoted/kept/errors."""

    def test_counts(self):
        things = _tos_things() + [
            _thing('Field trip', kind='dated', date='2026-06-20',
                   span='June 20', kids=['Julian']),
            _thing('Parent gala', kind='dated', date='2026-06-21',
                   span='June 21', audience='adult'),
        ]
        out = radar_critic.review_things(
            things, _meta(body='Field trip June 20. Gala June 21.'), ROSTER,
            llm_call=_fake_llm({
                't0': ('KEEP', 0.95, 'real'),
                't1': ('DROP', 0.95, 'adult gala'),
            }))
        c = radar_critic.summarize(out)
        assert c['critic_dropped'] == 15   # 14 floor + 1 AI drop
        assert c['critic_kept'] == 1
        assert c['critic_errors'] == 0
