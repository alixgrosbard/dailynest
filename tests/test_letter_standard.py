"""The Letter Standard: one page of rules, one check per rule.

Every fixture is the exact row markup the one-brain renderer emits
(digest_sender._v2_one_brain_row), carrying rows that really shipped.
"""

from datetime import date, datetime

import letter_standard as ls


def _row(title, day='', time='', kid='', kind='event', nested=False,
         compact=False, detail='', source=True, rid='x'):
    attrs = ' data-dn-briefing-id="%s:%s"' % (kind, rid)
    if nested:
        attrs += ' data-dn-context-action="1"'
    if compact:
        attrs += ' data-dn-compact="1"'
    shown = ('To do: ' + title) if nested else title
    clock = ('<span class="dn-row-time"> &middot; %s</span>' % time) if time else ''
    date_div = ('<div class="dn-row-date">%s</div>' % day) if day else ''
    pill = ('<td class="dn-kid-cell"><span class="dn-kid" style="x">%s</span></td>'
            % kid) if kid else ''
    det = ('<div class="dn-row-detail">%s</div>' % detail) if detail else ''
    link = ('<a href="https://dailynest.io/email/item/%s/%s" class="dn-quiet-link">'
            'See email</a> · ' % (kind, rid)) if source else ''
    links = ('<div class="dn-row-links">%s<a href="https://dailynest.io/%s/%s/'
             'dismiss" class="dn-quiet-link">Hide</a></div>' % (link, kind, rid))
    return ('<table class="dn-row" data-dn-one-brain-row="1"%s><!--dn-row-->'
            '<tr><td class="dn-row-cell">%s<table class="dn-title-row"><tr>'
            '<td class="dn-title-cell"><div class="dn-row-title">%s%s</div></td>'
            '%s</tr></table>%s%s</td></tr></table>'
            % (attrs, date_div, shown, clock, pill, det, links))


def _section(name):
    return ('<!--dn-eyebrow--><div class="dn-section-heading" style="x">%s</div>'
            % name)


def _letter(*parts, dateline='SATURDAY · SEPTEMBER 26', preheader='',
            highlights=()):
    hl = ''
    if highlights:
        hl = ('<!--dn-day-highlights--><div class="dn-section-heading" '
              'style="x">Before you head out</div>' + ''.join(
                  '<div style="padding:10px 0;"><table class="dn-title-row"><tr>'
                  '<td class="dn-title-cell"><div class="dn-row-title">%s</div>'
                  '</td></tr></table></div>' % h for h in highlights))
    return ('<html><body><div style="display:none;max-height:0;overflow:hidden;'
            'opacity:0;">%s</div><div style="letter-spacing:2.4px">%s</div>'
            '<h1 class="dn-headline">Your daily briefing.</h1>%s%s</body></html>'
            % (preheader, dateline, hl, ''.join(parts)))


SENT = datetime(2026, 9, 26, 11, 1)
KIDS = [{'name': 'Jack', 'school': 'Ethical Culture Fieldston School'},
        {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School'}]


def _rules(result):
    return sorted({f['rule'] for f in result['findings']})


class TestReadingTheLetter:
    def test_it_reads_the_day_the_kind_and_the_pill(self):
        letter = ls.parse(_letter(
            _section('Today'),
            _row('ECFS Homecoming', 'Sat, Sep 26', '11:30 AM', kid='Jack'),
            _row('RSVP for Homecoming', 'Due Sat, Sep 26', kind='action',
                 nested=True)), sent_at=SENT)
        assert letter['letter_day'] == date(2026, 9, 26)
        a, b = letter['rows']
        assert (a['title'], a['date'], a['time'], a['kids']) == (
            'ECFS Homecoming', '2026-09-26', '11:30 AM', ['Jack'])
        assert a['section'] == 'Today' and a['kind'] == 'event'
        assert b['kind'] == 'action' and b['nested'] and b['parent'] == 0
        assert b['title'] == 'RSVP for Homecoming'

    def test_a_january_row_in_a_december_letter_is_next_year(self):
        letter = ls.parse(_letter(_row('Winter concert', 'Tue, Jan 5'),
                                  dateline='MONDAY · DECEMBER 28'),
                          sent_at=datetime(2026, 12, 28, 12))
        assert letter['rows'][0]['date'] == '2027-01-05'

    def test_a_clean_letter_passes(self):
        result = ls.grade(_letter(
            _section('Today'),
            _row('ECFS Homecoming', 'Sat, Sep 26', '11:30 AM', kid='Jack')),
            'DailyNest: ECFS Homecoming · Sep 26', KIDS, sent_at=SENT)
        assert result['passes'] and result['score'] == 100, result['findings']

    def test_an_unreadable_letter_is_never_clean(self):
        result = ls.grade('<html></html>', 'DailyNest', KIDS, sent_at=SENT)
        assert not result['passes']
        assert _rules(result) == ['not_empty']


class TestOneRowPerFact:
    def test_the_same_fact_twice_fails(self):
        result = ls.grade(_letter(
            _section('Later'),
            _row('GYFL Flag Football: season start', 'Sat, Oct 3', rid='a'),
            _row('GYFL Flag Football season starts', 'Sat, Oct 3', rid='b')),
            '', KIDS, sent_at=SENT)
        assert 'one_fact_one_row' in _rules(result)
        assert not result['passes']

    def test_two_kids_forms_are_two_facts(self):
        result = ls.grade(_letter(
            _section('Later'),
            _row('Health form', 'Mon, Sep 28', kid='Jack', kind='action', rid='a'),
            _row('Health form', 'Mon, Sep 28', kid='Lucie', kind='action', rid='b')),
            '', KIDS, sent_at=SENT)
        assert 'one_fact_one_row' not in _rules(result)

    def test_a_live_event_beside_its_cancellation_fails(self):
        # Alix and Meg Vlasto, Sept 26 (Resend HTML).
        result = ls.grade(_letter(
            _section('Today'),
            _row('ECFS Homecoming', 'Sat, Sep 26', '11:30 AM', rid='a'),
            _row('Ethical Culture Fieldston School: Homecoming canceled',
                 'Sat, Sep 26', rid='b')),
            '', KIDS, sent_at=SENT)
        assert 'canceled_replaces_live' in _rules(result)

    def test_a_cancellation_with_no_day_fails(self):
        # Alix, Sept 27: "ECFS: Homecoming canceled" under Date to confirm.
        result = ls.grade(_letter(
            _section('Date to confirm'), _row('ECFS: Homecoming canceled')),
            '', KIDS, sent_at=SENT)
        assert 'canceled_has_its_day' in _rules(result)

    def test_a_todo_standing_beside_its_event_is_marked(self, monkeypatch):
        monkeypatch.setenv('TODO_LAYOUT_V2', '0')
        result = ls.grade(_letter(
            _section('Later'),
            _row('Green Chimneys field trip', 'Tue, Sep 29', rid='a'),
            _row('Complete Green Chimneys dismissal form', 'Mon, Sep 28',
                 kind='action', rid='b')),
            '', KIDS, sent_at=SENT)
        assert 'todo_under_its_event' in _rules(result)


class TestDates:
    def test_yesterdays_event_fails(self):
        result = ls.grade(_letter(
            _section('Earlier'), _row('Picture day', 'Fri, Sep 25')),
            '', KIDS, sent_at=SENT)
        assert 'nothing_past' in _rules(result)

    def test_a_multi_day_event_still_running_is_fine(self):
        result = ls.grade(_letter(
            _section('Earlier'), _row('Book fair', 'Thu, Sep 24 to Sep 28')),
            '', KIDS, sent_at=SENT)
        assert 'nothing_past' not in _rules(result)

    def test_a_todo_two_days_overdue_is_fine_five_is_not(self):
        ok = ls.grade(_letter(_section('Earlier'),
                              _row('Return form', 'Due Thu, Sep 24', kind='action')),
                      '', KIDS, sent_at=SENT)
        late = ls.grade(_letter(_section('Earlier'),
                                _row('Return form', 'Due Mon, Sep 21', kind='action')),
                        '', KIDS, sent_at=SENT)
        assert 'nothing_past' not in _rules(ok)
        assert 'nothing_past' in _rules(late)

    def test_a_row_under_the_wrong_day_fails(self):
        result = ls.grade(_letter(
            _section('Tomorrow'), _row('Soccer', 'Tue, Sep 29')),
            '', KIDS, sent_at=SENT)
        assert 'right_day_heading' in _rules(result)

    def test_a_break_still_running_belongs_under_today(self):
        # Allison Hamilton, delivered Oct 1: Fall Break Sep 28 to Oct 2.
        running = ls.grade(_letter(
            _section('Today'), _row('Fall Break - no school', 'Thu, Sep 24 to Sep 28')),
            '', KIDS, sent_at=SENT)
        over = ls.grade(_letter(
            _section('Today'), _row('Fall Break - no school', 'Mon, Sep 21 to Sep 25')),
            '', KIDS, sent_at=SENT)
        later = ls.grade(_letter(
            _section('Tomorrow'), _row('Fall Break - no school', 'Thu, Sep 24 to Sep 28')),
            '', KIDS, sent_at=SENT)
        assert 'right_day_heading' not in _rules(running)
        assert 'right_day_heading' in _rules(over)
        assert 'right_day_heading' not in _rules(later)

    def test_an_evening_letter_does_not_list_this_mornings_event(self):
        html = _letter(_section('Today'),
                       _row('Assembly', 'Sat, Sep 26', '9:00 AM'),
                       _row('Open house', 'Sat, Sep 26', '7:30 PM', rid='b'))
        morning = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=7)
        evening = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=19)
        assert 'already_happened' not in _rules(morning)
        details = [f['detail'] for f in evening['findings']
                   if f['rule'] == 'already_happened']
        assert len(details) == 1 and 'Assembly' in details[0]

    def test_a_noon_letter_does_not_list_this_mornings_event(self):
        # Founder 2026-10-05: "A noon or evening digest can't have items
        # from earlier in the day." Not only evening letters.
        html = _letter(_section('Today'),
                       _row('Drop-off coffee', 'Sat, Sep 26', '8:45 AM'),
                       _row('Picture day', 'Sat, Sep 26', rid='b'),
                       _row('Soccer', 'Sat, Sep 26', '1:00 PM', rid='c'),
                       _section('To do'),
                       _row('Pay the Dynamo installment', 'Sat, Sep 26',
                            kind='action', rid='d'))
        noon = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=12)
        gone = [f['detail'] for f in noon['findings']
                if f['rule'] == 'already_happened']
        assert len(gone) == 1 and 'Drop-off coffee' in gone[0]
        assert 'evening_is_about_tomorrow' not in _rules(noon)
        assert 'nothing_past' not in _rules(noon)
        assert not noon['passes']

    def test_a_seven_am_letter_landing_late_keeps_its_own_drop_off(self):
        html = _letter(_section('Today'),
                       _row('Drop-off', 'Sat, Sep 26', '7:00 AM'))
        late = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=7.4)
        assert 'already_happened' not in _rules(late)
        later = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=8.0)
        assert 'already_happened' in _rules(later)

    def test_an_evening_letter_still_drops_an_all_day_today_row(self):
        html = _letter(_section('Today'),
                       _row('Dress-down day', 'Sat, Sep 26'))
        evening = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=19)
        assert 'evening_is_about_tomorrow' in _rules(evening)
        noon = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=12)
        assert 'evening_is_about_tomorrow' not in _rules(noon)
        assert 'already_happened' not in _rules(noon)


class TestKidNames:
    def test_a_tag_that_is_not_a_registered_kid_fails(self):
        result = ls.grade(_letter(_section('Later'),
                                  _row('Soccer', 'Tue, Sep 29', kid='Eddie')),
                          '', KIDS, sent_at=SENT)
        assert 'kid_pill_is_registered' in _rules(result)

    def test_words_naming_one_kid_with_the_other_kids_tag_fail(self):
        result = ls.grade(_letter(_section('Later'),
                                  _row("Return Lucie's library book", 'Tue, Sep 29',
                                       kid='Jack', kind='action')),
                          '', KIDS, sent_at=SENT)
        assert 'kid_pill_matches_words' in _rules(result)

    def test_family_and_blank_are_fine(self):
        result = ls.grade(_letter(_section('Later'),
                                  _row('No school', 'Mon, Oct 12', kid='Family'),
                                  _row('Book fair', 'Tue, Sep 29', rid='b')),
                          '', KIDS, sent_at=SENT)
        assert not {'kid_pill_is_registered', 'kid_pill_matches_words'} & set(
            _rules(result))


class TestTheOpening:
    def test_a_subject_naming_a_ghost_fails(self):
        result = ls.grade(_letter(_section('Today'),
                                  _row('Soccer', 'Sat, Sep 26', '9:00 AM')),
                          'DailyNest: Harvest Festival · Sep 26', KIDS,
                          sent_at=SENT)
        assert 'subject_in_body' in _rules(result)

    def test_a_greeting_subject_is_fine(self):
        result = ls.grade(_letter(_section('Today'),
                                  _row('Soccer', 'Sat, Sep 26', '9:00 AM')),
                          'The week ahead, Alix. · Sep 27', KIDS, sent_at=SENT)
        assert 'subject_in_body' not in _rules(result)

    def test_never_says_the_day_is_clear(self):
        result = ls.grade(_letter(_section('Today'),
                                  _row('Soccer', 'Sat, Sep 26', '9:00 AM')),
                          "Your day's clear · Aug 29", KIDS, sent_at=SENT)
        assert 'never_says_clear' in _rules(result)

    def test_a_highlight_with_no_row_fails(self):
        result = ls.grade(_letter(_section('Today'),
                                  _row('Soccer', 'Sat, Sep 26', '9:00 AM'),
                                  highlights=('Homecoming canceled',)),
                          '', KIDS, sent_at=SENT)
        assert 'highlights_are_real' in _rules(result)

    def test_a_highlight_that_is_a_row_passes(self):
        result = ls.grade(_letter(_section('Today'),
                                  _row('Soccer', 'Sat, Sep 26', '9:00 AM'),
                                  highlights=('Soccer',)),
                          '', KIDS, sent_at=SENT)
        assert 'highlights_are_real' not in _rules(result)


class TestCraft:
    def test_a_standing_rule_is_not_a_task(self):
        result = ls.grade(_letter(_section('To do'),
                                  _row('Stop sending fidgets to school with Jack',
                                       kind='action')),
                          '', KIDS, sent_at=SENT)
        assert 'todo_is_a_task' in _rules(result)
        # Alix 2026-10-05: the AI reading the email decides; the pattern
        # check is a soft backstop, so it costs points but never fails
        # the letter on its own ("that rule sounds very unforgiving").
        assert result['passes']

    def test_a_row_with_no_source_is_marked(self):
        result = ls.grade(_letter(_section('Later'),
                                  _row('Soccer', 'Tue, Sep 29', source=False)),
                          '', KIDS, sent_at=SENT)
        assert 'has_source' in _rules(result)

    def test_too_big_for_gmail_fails(self):
        filler = '<!--' + 'x' * 80_000 + '-->'
        result = ls.grade(_letter(_section('Later'),
                                  _row('Soccer', 'Tue, Sep 29'), filler),
                          '', KIDS, sent_at=SENT)
        assert 'fits_in_gmail' in _rules(result)


class TestScore:
    def test_hard_costs_more_than_soft_and_is_capped_per_rule(self):
        f = [{'rule': 'nothing_past', 'hard': True}] * 5
        assert ls.score_findings(f) == 100 - 3 * ls.HARD_POINTS
        assert ls.score_findings([{'rule': 'has_source', 'hard': False}]) == 96

    def test_every_rule_in_the_doc_has_a_check(self):
        import pathlib
        doc = pathlib.Path(__file__).resolve().parent.parent / 'docs' / 'LETTER_STANDARD.md'
        text = doc.read_text()
        for rule in ls.RULES:
            assert '**%s**' % rule in text, rule


class TestChangeLeads:
    """Founder 2026-10-01 (Jen Himmel): a cancellation or schedule change is
    the subject and the first thing in the letter. 2026-10-05: "School/
    activity cancellation/closure or change should always be top item and
    subject."""

    def _html(self, change_first=True):
        change = _row('Horace Mann: no Thursday ASP', 'Thu, Oct 1', rid='c')
        form = _row('Health form due', 'Sat, Sep 26', kind='action', rid='f')
        klass = _row('Soccer', 'Sat, Sep 26', '4:00 PM', rid='s')
        if change_first:
            return _letter(_section('Schedule change'), change,
                           _section('Today'), klass, _section('To do'), form)
        return _letter(_section('Today'), klass, _section('Coming up'), change,
                       _section('To do'), form)

    def test_the_change_is_the_subject_and_the_first_row(self):
        ok = ls.grade(self._html(), 'DailyNest: Horace Mann: no Thursday ASP',
                      KIDS, sent_at=SENT, local_hour=7)
        assert 'change_leads' not in _rules(ok)

    def test_a_subject_that_leads_with_something_else_fails(self):
        result = ls.grade(self._html(), 'DailyNest: Health form due',
                          KIDS, sent_at=SENT, local_hour=7)
        found = [f for f in result['findings'] if f['rule'] == 'change_leads']
        assert found and found[0]['lead'] == 'Horace Mann: no Thursday ASP'
        assert not result['passes']

    def test_a_change_buried_under_today_fails(self):
        result = ls.grade(self._html(change_first=False),
                          'DailyNest: Horace Mann: no Thursday ASP',
                          KIDS, sent_at=SENT, local_hour=7)
        details = [f['detail'] for f in result['findings']
                   if f['rule'] == 'change_leads']
        assert details and 'Soccer' in details[0]

    def test_a_letter_with_no_change_is_untouched(self):
        html = _letter(_section('Today'),
                       _row('Soccer', 'Sat, Sep 26', '4:00 PM'))
        result = ls.grade(html, 'DailyNest: Soccer', KIDS, sent_at=SENT,
                          local_hour=7)
        assert 'change_leads' not in _rules(result)

    def test_repair_points_the_subject_at_the_change(self):
        new, subject, before, after, actions = ls.enforce(
            self._html(), 'DailyNest: Health form due · Sep 26', KIDS,
            sent_at=SENT, local_hour=7)
        assert 'change_leads' in {f['rule'] for f in before['findings']}
        assert subject.startswith('DailyNest: Horace Mann: no Thursday ASP')
        assert 'change_leads' not in {f['rule'] for f in after['findings']}


class TestRepair:
    def test_a_repeat_loses_its_thinner_copy_and_the_letter_passes(self):
        html = _letter(
            _section('Later'),
            _row('GYFL Flag Football: season start', 'Sat, Oct 3', rid='a',
                 detail='Bring cleats'),
            _row('GYFL Flag Football season starts', 'Sat, Oct 3', rid='b'))
        new, subject, before, after, actions = ls.enforce(html, '', KIDS,
                                                          sent_at=SENT)
        assert not before['passes'] and after['passes']
        rows = ls.parse(new, sent_at=SENT)['rows']
        assert [r['title'] for r in rows] == ['GYFL Flag Football: season start']
        assert actions and 'dropped' in actions[0]

    def test_the_live_original_goes_and_the_cancellation_stays(self):
        html = _letter(
            _section('Today'),
            _row('ECFS Homecoming', 'Sat, Sep 26', '11:30 AM', rid='a'),
            _row('Ethical Culture Fieldston School: Homecoming canceled',
                 'Sat, Sep 26', rid='b'))
        new, _s, _b, after, _a = ls.enforce(html, '', KIDS, sent_at=SENT)
        titles = [r['title'] for r in ls.parse(new, sent_at=SENT)['rows']]
        assert titles == ['Ethical Culture Fieldston School: Homecoming canceled']
        assert after['passes']

    def test_an_event_with_a_todo_under_it_is_never_dropped(self):
        html = _letter(
            _section('Earlier'),
            _row('Picture day', 'Fri, Sep 25', rid='a'),
            _row('Order picture package', 'Due Sat, Sep 26', kind='action',
                 nested=True, rid='b'),
            _section('Later'), _row('Soccer', 'Tue, Sep 29', rid='c'))
        new, _s, _b, _after, _a = ls.enforce(html, '', KIDS, sent_at=SENT)
        titles = [r['title'] for r in ls.parse(new, sent_at=SENT)['rows']]
        assert 'Picture day' in titles and 'Order picture package' in titles

    def test_an_emptied_section_loses_its_heading(self):
        html = _letter(_section('Earlier'), _row('Picture day', 'Fri, Sep 25'),
                       _section('Later'), _row('Soccer', 'Tue, Sep 29', rid='c'))
        new, _s, _b, after, _a = ls.enforce(html, '', KIDS, sent_at=SENT)
        assert 'Earlier' not in new and 'Later' in new
        assert after['passes']

    def test_the_last_row_is_never_dropped(self):
        html = _letter(_section('Earlier'), _row('Picture day', 'Fri, Sep 25'))
        new, _s, before, after, actions = ls.enforce(html, '', KIDS,
                                                     sent_at=SENT)
        assert new == html and after is None and not actions

    def test_a_wrong_kid_tag_is_blanked_never_swapped(self):
        html = _letter(_section('Later'),
                       _row("Return Lucie's library book", 'Tue, Sep 29',
                            kid='Jack', kind='action'))
        new, _s, _b, after, _a = ls.enforce(html, '', KIDS, sent_at=SENT)
        row = ls.parse(new, sent_at=SENT)['rows'][0]
        assert row['kids'] == [] and after['passes']

    def test_a_ghost_subject_is_pointed_at_a_real_row(self):
        html = _letter(_section('Today'), _row('Soccer', 'Sat, Sep 26', '9 AM'))
        _n, subject, _b, after, _a = ls.enforce(
            html, 'DailyNest: Harvest Festival · Sep 26', KIDS, sent_at=SENT)
        assert subject == 'DailyNest: Soccer · Sep 26'
        assert after['passes']

    def test_a_clean_letter_is_untouched(self):
        html = _letter(_section('Today'), _row('Soccer', 'Sat, Sep 26', '9 AM'))
        new, subject, before, after, actions = ls.enforce(
            html, 'DailyNest: Soccer · Sep 26', KIDS, sent_at=SENT)
        assert (new, subject, after, actions) == (
            html, 'DailyNest: Soccer · Sep 26', None, [])


class TestEveningHighlights:
    def test_an_evening_box_naming_this_mornings_class_is_fixed(self):
        # Karyn Marciniak, Sunday Sept 27, 7pm ET (Resend HTML).
        html = _letter(_section('Today'),
                       _row('Fourth Universalist: RE Lesson 1', 'Sun, Sep 27',
                            rid='a'),
                       _section('Tomorrow'),
                       _row('Soccer', 'Mon, Sep 28', rid='b'),
                       dateline='SUNDAY · SEPTEMBER 27',
                       highlights=('Fourth Universalist: RE Lesson 1',))
        sent = datetime(2026, 9, 27, 23, 1)
        new, _s, before, after, actions = ls.enforce(
            html, '', KIDS, sent_at=sent, local_hour=19)
        assert {'evening_is_about_tomorrow', 'highlights_are_real'} <= {
            f['rule'] for f in before['findings']}
        assert after['passes'], after['findings']
        assert 'Before you head out' not in new
        assert '>Today<' not in new
        assert [r['title'] for r in ls.parse(new, sent_at=sent)['rows']] == [
            'Soccer']


class TestRepairKeepsItsHands:
    def test_a_past_event_leaves_with_the_todos_that_were_for_it(self):
        html = _letter(_section('Today'),
                       _row('Imagine Swimming: Sam weekly lesson', 'Fri, Sep 25',
                            '5:00 PM', rid='a'),
                       '<div style="margin:0 0 0 18px;padding-left:10px;">' +
                       _row("Pack a towel for Sam's lesson", kind='action',
                            nested=True, rid='b') + '</div>',
                       _section('Tomorrow'), _row('Soccer', 'Sat, Sep 26', rid='c'),
                       dateline='FRIDAY · SEPTEMBER 25')
        sent = datetime(2026, 9, 25, 23, 1)
        new, _s, _b, after, _a = ls.enforce(html, '', KIDS, sent_at=sent,
                                            local_hour=19)
        assert [r['title'] for r in ls.parse(new, sent_at=sent)['rows']] == ['Soccer']
        assert 'towel' not in new and after['passes']

    def test_a_todo_due_after_its_past_event_keeps_the_event(self):
        html = _letter(_section('Today'),
                       _row('Picture day', 'Fri, Sep 25', '9:00 AM', rid='a'),
                       '<div style="margin:0 0 0 18px;padding-left:10px;">' +
                       _row('Order photo package', 'Due Fri, Oct 2', kind='action',
                            nested=True, rid='b') + '</div>',
                       _section('Tomorrow'), _row('Soccer', 'Sat, Sep 26', rid='c'),
                       dateline='FRIDAY · SEPTEMBER 25')
        sent = datetime(2026, 9, 25, 23, 1)
        new, *_ = ls.enforce(html, '', KIDS, sent_at=sent, local_hour=19)
        assert 'Order photo package' in new and 'Picture day' in new

    def test_the_preview_line_follows_a_dropped_row(self):
        html = _letter(_section('Earlier'), _row('Picture day', 'Fri, Sep 25'),
                       _section('Later'), _row('Soccer', 'Tue, Sep 29', rid='c'),
                       preheader='Picture day')
        new, _s, _b, after, _a = ls.enforce(html, '', KIDS, sent_at=SENT)
        assert ls.parse(new, sent_at=SENT)['preheader'] == 'Soccer'
        assert after['passes']

    def test_a_full_name_pill_is_the_registered_kid(self):
        kids = [{'name': 'Anna Blair'}, {'name': 'Will'}]
        result = ls.grade(_letter(_section('Later'),
                                  _row("Anna Blair's Golden Birthday", 'Tue, Sep 29',
                                       kid='Anna Blair')),
                          '', kids, sent_at=SENT)
        assert not {'kid_pill_is_registered', 'kid_pill_matches_words'} & {
            f['rule'] for f in result['findings']}


class TestTwinsAreRealTwins:
    def test_two_things_that_only_share_school_are_two_facts(self):
        # Marisa Rose, Sept 25: both at 4:00 PM on the same day.
        result = ls.grade(_letter(
            _section('Today'),
            _row('Flag Football at the high school', 'Fri, Sep 25', '4:00 PM', rid='a'),
            _row('Hebrew School', 'Fri, Sep 25', '4:00 PM', rid='b'),
            dateline='FRIDAY · SEPTEMBER 25'), '', KIDS,
            sent_at=datetime(2026, 9, 25, 11))
        assert 'one_fact_one_row' not in {f['rule'] for f in result['findings']}

    def test_a_week_and_a_day_inside_it_are_two_facts(self):
        result = ls.grade(_letter(
            _section('Later'),
            _row('Shelton Homecoming Week', 'Mon, Sep 28 to Oct 2', rid='a'),
            _row('Shelton: Homecoming Pep Rally', 'Mon, Sep 28', rid='b')),
            '', KIDS, sent_at=SENT)
        assert 'one_fact_one_row' not in {f['rule'] for f in result['findings']}

    def test_the_published_day_and_the_schools_email_are_one_fact(self):
        # Emily Arsenault, Sept 25-27.
        result = ls.grade(_letter(
            _section('Further out'),
            _row('Keewaydin: MEA break - no school', 'Thu, Oct 15', rid='a'),
            _row('MEA break (no school)', 'Thu, Oct 15', rid='b')),
            '', [{'name': 'August', 'school': 'Keewaydin'}], sent_at=SENT)
        assert 'one_fact_one_row' in {f['rule'] for f in result['findings']}


def test_a_different_number_is_a_different_thing():
    result = ls.grade(_letter(
        _section('Later'),
        _row('Yonkers Force: Game 1', 'Sat, Oct 3', '9:00 AM', rid='a'),
        _row('Yonkers Force: Game 6', 'Sat, Oct 3', '9:00 AM', rid='b')),
        '', KIDS, sent_at=SENT)
    assert 'one_fact_one_row' not in {f['rule'] for f in result['findings']}


class TestExtraWork:
    """Ashley Deitch's delivered letters, Sept 26-28: 18 to-dos, several of
    them rules that are true every day. The nightly check now counts both."""

    def test_the_bottom_list_layout_does_not_mark_a_todo_apart_from_its_event(self):
        result = ls.grade(_letter(
            _section('Later'),
            _row('Green Chimneys field trip', 'Tue, Sep 29', rid='a'),
            _section('To do'),
            _row('Complete Green Chimneys dismissal form', 'Mon, Sep 28',
                 kind='action', rid='b')),
            '', KIDS, sent_at=SENT)
        assert 'todo_under_its_event' not in _rules(result)

    def test_an_everyday_rule_in_to_do_is_marked(self):
        result = ls.grade(_letter(
            _section('To do'),
            _row('Send Cody to school in sneakers', kind='action', rid='a')),
            '', KIDS, sent_at=SENT)
        assert 'todo_is_a_task' in _rules(result)

    def test_a_dont_of_any_kind_is_not_a_task(self):
        # Alix 2026-10-05: the nature of the to-do, not the toy.
        for title in ('Do not send toys to school', 'No phones in class',
                      'Leave scooters at home on field trip day',
                      'Kids should not bring nuts to camp',
                      'Remind Lucie not to bring slime'):
            result = ls.grade(_letter(_section('To do'),
                                      _row(title, kind='action', rid='a')),
                              '', KIDS, sent_at=SENT)
            assert 'todo_is_a_task' in _rules(result), title
            assert result['passes'], title      # soft backstop

    def test_a_real_ask_wearing_a_negative_is_still_a_task(self):
        for title in ("Don't forget to pay the WSSL fee",
                      "Don't forget to return the library books Friday",
                      'Do not miss the permission form deadline'):
            result = ls.grade(_letter(_section('To do'),
                                      _row(title, kind='action', rid='a')),
                              '', KIDS, sent_at=SENT)
            assert 'todo_is_a_task' not in _rules(result), title

    def test_a_real_ask_is_not_an_everyday_rule(self):
        result = ls.grade(_letter(
            _section('To do'),
            _row('Sign the Room 301 field trip form', kind='action', rid='a')),
            '', KIDS, sent_at=SENT)
        assert 'todo_is_a_task' not in _rules(result)

    def test_more_than_five_to_dos_is_marked(self):
        rows = [_row('Pay for pizza lunch %d' % i, 'Due Mon, Oct %d' % (5 + i),
                     kind='action', rid='a%d' % i) for i in range(7)]
        result = ls.grade(_letter(_section('To do'), *rows), '', KIDS,
                          sent_at=SENT)
        assert 'short_todo_list' in _rules(result)

    def test_a_sixth_to_do_due_tomorrow_is_fine(self):
        rows = [_row('Pay for pizza lunch %d' % i, 'Due Sun, Sep 27',
                     kind='action', rid='a%d' % i) for i in range(7)]
        result = ls.grade(_letter(_section('To do'), *rows), '', KIDS,
                          sent_at=SENT)
        assert 'short_todo_list' not in _rules(result)


class TestOneReferenceClock:
    """Astra's review (2026-10-04), finding 2: the send-time check and the
    nightly grader judged "already happened" against two different clocks.
    Now both ask letter_standard.reference_hour: the family's own slot when
    the letter lands within two hours of it, else the landing hour, with
    fifteen minutes' grace."""

    def test_slots_are_read_off_the_stored_digest_time(self):
        assert ls.parse_slots('07:00') == [(7, 0)]
        assert ls.parse_slots('07:00,19:30') == [(7, 0), (19, 30)]
        assert ls.parse_slots('') == [(7, 0)] and ls.parse_slots(None) == [(7, 0)]
        assert ls.parse_slots('garbage,7:00') == [(7, 0)]

    def test_the_slot_is_the_clock_when_the_letter_lands_soon_after_it(self):
        assert ls.reference_hour(7.4, [(7, 0)]) == 7.0
        assert ls.reference_hour(8.9, [(7, 0)]) == 7.0           # within 2h
        assert ls.reference_hour(9.5, [(7, 0)]) == 9.5           # too late: landing hour
        assert ls.reference_hour(19.2, [(7, 0), (19, 0)]) == 19.0
        assert ls.reference_hour(12.0, []) == 12.0
        assert ls.reference_hour(None, [(7, 0)]) is None

    def test_a_seven_am_letter_landing_at_seven_forty_keeps_its_drop_off(self):
        html = _letter(_section('Today'),
                       _row('Drop-off', 'Sat, Sep 26', '7:00 AM'),
                       _row('Before-care', 'Sat, Sep 26', '6:30 AM', rid='b'))
        late = ls.grade(html, '', KIDS, sent_at=SENT, local_hour=7.67,
                        slots=[(7, 0)])
        gone = [f['detail'] for f in late['findings']
                if f['rule'] == 'already_happened']
        assert len(gone) == 1 and 'Before-care' in gone[0]
        # Without the slots the old 45-minute allowance still applies, so a
        # caller that cannot name them is never stricter than before.
        assert 'already_happened' not in _rules(
            ls.grade(_letter(_section('Today'),
                             _row('Drop-off', 'Sat, Sep 26', '7:00 AM')),
                     '', KIDS, sent_at=SENT, local_hour=7.4))

    def test_the_grader_and_the_send_check_agree_on_the_same_row(self):
        # The send-time check in digest_sender computes minutes off the
        # same helper; the two can only disagree if one stops calling it.
        import inspect
        import digest_sender
        src = inspect.getsource(digest_sender.DigestSender._one_brain_conform_to_standard)
        assert '_ls.reference_hour(' in src and '_ls.parse_slots(' in src
        ref = ls.reference_hour(7.67, [(7, 0)])
        minutes = int(round(ref * 60))
        assert minutes == 420
        assert ls.GRACE_WITH_SLOT_HOURS * 60 == 15
