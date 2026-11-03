"""To-dos that say the wrong thing (issue #651).

A later email from the same family confirms an ask, changes a price, or
the writer drops a condition. These cases are the shapes from the Oct 15
letters, with the names and schools changed. Nothing is shared across
accounts.
"""
import copy

import pytest

import todo_currency as tc
import oneshot_digest


SAM = [{'name': 'Sam'}, {'name': 'Mia'}]


def _email(gid, subject, body, day, **extra):
    row = {
        'gmail_id': gid,
        'subject': subject,
        'body': body,
        'date': f'{day}T09:00:00+00:00',
        'sender': 'school@example.org',
    }
    row.update(extra)
    return row


def _todo(task, **extra):
    row = {'task': task, 'child': 'Sam', 'description': ''}
    row.update(extra)
    return row


def _tasks(parsed):
    return [row.get('task') or '' for row in parsed.get('action_items') or []]


# --- the four cases from the issue -----------------------------------------

def test_a_later_confirmation_removes_the_register_to_do():
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session.', '2026-10-10',
               thread_id='th-wake'),
        _email('yes', 'Re: Wake Forest session',
               'Registration confirmed for Sam.', '2026-10-13',
               thread_id='th-wake'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session', source_email_num=1)]}
    assert tc.grade(parsed, emails, SAM)[0]['kind'] == 'already_done'
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == []


def test_a_reused_newsletter_does_not_close_the_registration():
    """The same subject, even on one thread, is not the activity."""
    emails = [
        _email('ask', 'Weekly newsletter',
               'Please register for the Wake Forest session.',
               '2026-10-10', thread_id='th-news'),
        _email('yes', 'Weekly newsletter',
               'Registration confirmed for Sam.',
               '2026-10-13', thread_id='th-news'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session', source_email_id='ask',
        _state_item_id='wake-saved')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == ['Register for the Wake Forest session']

    calls = []

    class Db:
        def get_action_item(self, item_id):
            return {'user_id': 'family-b', 'item_id': item_id}

        def mark_action_done(self, item_id):
            calls.append(item_id)

        def get_open_action_items(self, user_id):
            return [{'item_id': 'wake-saved',
                     'task': 'Register for the Wake Forest session',
                     'child_name': 'Sam'}]

        def update_action_item_task(self, user_id, item_id, task):
            return False

    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == []
    assert calls == []


def test_the_childs_own_name_is_not_another_activity():
    """Emma on her own row is not a different topic. Swim still is."""
    ask = _email(
        'ask', 'Wake Forest session',
        'Please register for the Wake Forest session.',
        '2026-10-10', thread_id='th-wake')
    kids = [{'name': 'Emma'}, {'name': 'Sam'}]
    task = 'Register for the Wake Forest session'
    parsed = {'action_items': [_todo(
        task, child='Emma', source_email_id='ask')]}
    confirmed = _email(
        'yes', 'Re: Wake Forest session',
        'Registration confirmed for Emma.',
        '2026-10-13', thread_id='th-wake')
    assert _tasks(tc.apply(parsed, [ask, confirmed], kids)) == []

    other = _email(
        'swim', 'Re: Wake Forest session',
        'Registration confirmed for Emma for the swim team.',
        '2026-10-13', thread_id='th-wake')
    assert _tasks(tc.apply(parsed, [ask, other], kids)) == [task]


def test_a_long_child_name_on_the_confirmation_still_closes_her_row():
    """Charlotte is not in the ask. Her name is still not a new activity."""
    ask = _email(
        'ask', 'Wake Forest session',
        'Please register for the Wake Forest session.',
        '2026-10-10', thread_id='th-wake')
    kids = [{'name': 'Charlotte'}, {'name': 'Lucie'}]
    task = 'Register for the Wake Forest session'
    parsed = {'action_items': [_todo(
        task, child='Charlotte', source_email_id='ask')]}
    confirmed = _email(
        'yes', 'Re: Wake Forest session',
        'Registration confirmed for Charlotte.',
        '2026-10-13', thread_id='th-wake')
    assert _tasks(tc.apply(parsed, [ask, confirmed], kids)) == []

    sibling = _email(
        'sib', 'Re: Wake Forest session',
        'Registration confirmed for Lucie.',
        '2026-10-13', thread_id='th-wake')
    assert _tasks(tc.apply(parsed, [ask, sibling], kids)) == [task]

    activity = _email(
        'sport', 'Re: Wake Forest session',
        'Registration confirmed for Charlotte for the swim team.',
        '2026-10-13', thread_id='th-wake')
    assert _tasks(tc.apply(parsed, [ask, activity], kids)) == [task]


def test_a_school_newsletter_does_not_close_the_concert():
    """The school name is not the concert. The subject has to say concert."""
    kids = [{'name': 'Charlotte'}]
    task = 'Register for the Wake Forest concert'
    newsletter = [
        _email('ask', 'Wake Forest newsletter',
               'Please register for the Wake Forest concert.',
               '2026-10-10', thread_id='th-news'),
        _email('yes', 'Re: Wake Forest newsletter',
               'Registration confirmed for Charlotte.',
               '2026-10-13', thread_id='th-news'),
    ]
    parsed = {'action_items': [_todo(
        task, child='Charlotte', source_email_id='ask')]}
    assert _tasks(tc.apply(parsed, newsletter, kids)) == [task]

    concert = [
        _email('ask2', 'Wake Forest concert',
               'Please register for the Wake Forest concert.',
               '2026-10-10', thread_id='th-concert'),
        _email('yes2', 'Re: Wake Forest concert',
               'Registration confirmed for Charlotte.',
               '2026-10-13', thread_id='th-concert'),
    ]
    parsed = {'action_items': [_todo(
        task, child='Charlotte', source_email_id='ask2')]}
    assert _tasks(tc.apply(parsed, concert, kids)) == []


def test_the_childs_name_does_not_have_to_be_in_the_subject():
    """Charlotte in the task is not the activity. The concert still is."""
    kids = [{'name': 'Charlotte'}, {'name': 'Lucie'}]
    task = 'Register Charlotte for the Wake Forest concert'
    concert = [
        _email('ask', 'Wake Forest concert',
               'Please register Charlotte for the Wake Forest concert.',
               '2026-10-10', thread_id='th-concert'),
        _email('yes', 'Re: Wake Forest concert',
               'Registration confirmed for Charlotte.',
               '2026-10-13', thread_id='th-concert'),
    ]
    parsed = {'action_items': [_todo(
        task, child='Charlotte', source_email_id='ask')]}
    assert _tasks(tc.apply(parsed, concert, kids)) == []

    newsletter = [
        _email('news', 'Wake Forest newsletter',
               'Please register Charlotte for the Wake Forest concert.',
               '2026-10-10', thread_id='th-news'),
        _email('no', 'Re: Wake Forest newsletter',
               'Registration confirmed for Charlotte.',
               '2026-10-13', thread_id='th-news'),
    ]
    parsed = {'action_items': [_todo(
        task, child='Charlotte', source_email_id='news')]}
    assert _tasks(tc.apply(parsed, newsletter, kids)) == [task]


def test_a_confirmation_in_another_passage_does_not_close_the_registration():
    """The confirmation itself has to name the activity."""
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session.',
               '2026-10-10', thread_id='th-wake'),
        _email('yes', 'Swim team',
               'Swim team practice is at 4. '
               'Registration confirmed for Sam. '
               'Wake Forest session registration is still open.',
               '2026-10-13', thread_id='th-swim'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session', source_email_id='ask',
        _state_item_id='wake-saved')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == ['Register for the Wake Forest session']

    calls = []

    class Db:
        def get_action_item(self, item_id):
            return {'user_id': 'family-b', 'item_id': item_id}

        def mark_action_done(self, item_id):
            calls.append(item_id)

        def get_open_action_items(self, user_id):
            return [{'item_id': 'wake-saved',
                     'task': 'Register for the Wake Forest session',
                     'child_name': 'Sam'}]

        def update_action_item_task(self, user_id, item_id, task):
            return False

    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == []
    assert calls == []


def test_a_confirmation_does_not_close_an_unrelated_registration():
    """Naming the child is not proof the confirmation is about this activity."""
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session.', '2026-10-10'),
        _email('yes', 'Swim team',
               'Registration confirmed for Sam for the swim team.',
               '2026-10-13'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session', source_email_id='ask')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == ['Register for the Wake Forest session']


def test_a_later_price_replaces_the_older_one():
    emails = [
        _email('old', 'Fall concert tickets',
               'Fall concert tickets are $12 for adults and $5 for students.',
               '2026-10-10', thread_id='th-tix'),
        _email('new', 'Re: Fall concert tickets',
               'Fall concert tickets are now $15 for adults and $7 for students.',
               '2026-10-14', thread_id='th-tix'),
    ]
    parsed = {'action_items': [_todo(
        'Buy Fall concert tickets, $12 for adults and $5 for students',
        source_email_num=1)]}
    assert any(item['kind'] == 'stale_detail'
               for item in tc.grade(parsed, emails, SAM))
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0]
    assert '$15' in task and '$7' in task
    assert '$12' not in task and '$5' not in task
    assert '$15 for adults' in task
    assert '$7 for students' in task


def test_an_unrelated_email_with_the_same_price_does_not_change_it():
    emails = [
        _email('concert', 'Fall concert tickets',
               'Fall concert tickets are $12 for adults and $5 for students.',
               '2026-10-10'),
        _email('trip', 'Field trip',
               'The field trip is $12 for adults and $20 for students.',
               '2026-10-14'),
    ]
    task = 'Buy Fall concert tickets, $12 for adults and $5 for students'
    parsed = {'action_items': [_todo(task, source_email_id='concert')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == [task]


def test_a_field_trip_does_not_replace_the_concert_price():
    """Wake Forest is the school. The concert and the field trip are different."""
    emails = [
        _email('old', 'Wake Forest concert',
               'Buy Wake Forest concert tickets, $12 for adults.',
               '2026-10-10'),
        _email('trip', 'Wake Forest field trip',
               'Wake Forest field trip is $20 for adults.',
               '2026-10-14'),
    ]
    task = 'Buy Wake Forest concert tickets, $12 for adults.'
    parsed = {'action_items': [_todo(task, source_email_id='old')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == [task]
    assert '$20' not in _tasks(fixed)[0]


def test_a_rehearsal_mention_does_not_take_the_neighboring_price():
    """A mention of the concert does not import the next sentence's price."""
    emails = [
        _email('old', 'Wake Forest concert',
               'Wake Forest concert tickets are $12 for adults and $5 for students.',
               '2026-10-10'),
        _email('news', 'Weekly newsletter',
               'Wake Forest concert rehearsal is Thursday. '
               'The field trip is $20 for adults and $8 for students.',
               '2026-10-14'),
    ]
    task = 'Buy Wake Forest concert tickets, $12 for adults and $5 for students'
    parsed = {'action_items': [_todo(task, source_email_id='old')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == [task]


def test_a_shared_newsletter_subject_does_not_replace_prices():
    emails = [
        _email('concert', 'Weekly newsletter',
               'Fall concert tickets are $12 for adults and $5 for students.',
               '2026-10-10', thread_id='th-news'),
        _email('trip', 'Weekly newsletter',
               'The field trip is $20 for adults and $8 for students.',
               '2026-10-14', thread_id='th-news'),
    ]
    task = 'Buy Fall concert tickets, $12 for adults and $5 for students'
    parsed = {'action_items': [_todo(task, source_email_id='concert')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == [task]


def test_labeled_prices_stay_with_their_group():
    emails = [
        _email('old', 'Fall concert tickets',
               'Adults: $12; students: $5.', '2026-10-10'),
        _email('new', 'Fall concert tickets',
               'Adults: $15; students: $7.', '2026-10-14'),
    ]
    parsed = {'action_items': [_todo(
        'Buy Fall concert tickets. Adults: $12; students: $5.',
        source_email_id='old')]}
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0]
    assert 'Adults: $15' in task
    assert 'students: $7' in task
    assert 'Adults: $7' not in task
    assert 'students: $15' not in task
    assert '$12' not in task and '$5' not in task


def test_prices_follow_the_named_group_not_the_order():
    emails = [
        _email('old', 'Fall concert tickets',
               'Fall concert tickets are $12 for adults and $5 for students.',
               '2026-10-10', thread_id='th-tix'),
        _email('new', 'Re: Fall concert tickets',
               'Updated prices: $7 for students and $15 for adults.',
               '2026-10-14', thread_id='th-tix'),
    ]
    parsed = {'action_items': [_todo(
        'Buy Fall concert tickets, $12 for adults and $5 for students',
        source_email_num=1)]}
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0]
    assert '$15 for adults' in task
    assert '$7 for students' in task
    assert '$7 for adults' not in task
    assert '$15 for students' not in task


def test_bring_and_an_unpaid_fee_keep_the_row():
    """A finished registration does not delete the fee or the slip."""
    ask = _email(
        'ask', 'Wake Forest session',
        'Please register for the Wake Forest session, then pay $20 '
        'and bring the signed permission slip.',
        '2026-10-10', thread_id='th-wake')
    yes = _email(
        'yes', 'Re: Wake Forest session',
        'Registration confirmed for Sam.',
        '2026-10-13', thread_id='th-wake')
    task = ('Register for the Wake Forest session, then pay $20 '
            'and bring the signed permission slip')
    parsed = {'action_items': [_todo(
        task, source_email_id='ask', _state_item_id='slip')]}
    fixed = tc.apply(parsed, [ask, yes], SAM)
    kept = _tasks(fixed)[0].lower()
    assert 'pay' in kept and '$20' in kept
    assert 'bring' in kept and 'permission' in kept
    assert 'register' not in kept

    calls = []

    class Db:
        def get_action_item(self, item_id):
            if item_id == 'slip':
                return {'user_id': 'family-b', 'item_id': item_id}
            return None

        def mark_action_done(self, item_id):
            calls.append(('done', item_id))

        def update_action_item_task(self, user_id, item_id, task):
            calls.append(('task', task))
            return True

        def get_open_action_items(self, user_id):
            return []

    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == []
    assert calls == [('task',
                      'pay $20 and bring the signed permission slip')]

    paid = _email(
        'paid', 'Re: Wake Forest session',
        'Your payment has been received.',
        '2026-10-14', thread_id='th-wake')
    still = tc.apply(parsed, [ask, yes, paid], SAM)
    left = _tasks(still)[0].lower()
    assert 'bring' in left and 'permission' in left
    assert 'pay' not in left and '$20' not in left
    assert still.get('_currency_closed') == []


def test_a_registration_does_not_finish_the_call():
    """A confirmation closes register. Call, contact, email, and sign stay."""
    for extra in ('call the office', 'contact the office',
                  'email the teacher', 'sign the form',
                  'pick up the form'):
        task = f'Register for the Wake Forest session, then {extra}'
        emails = [
            _email('ask', 'Wake Forest session',
                   f'Please {task[0].lower()}{task[1:]}',
                   '2026-10-10', thread_id='th-wake'),
            _email('yes', 'Re: Wake Forest session',
                   'Registration confirmed for Sam.',
                   '2026-10-13', thread_id='th-wake'),
        ]
        parsed = {'action_items': [_todo(
            task, source_email_id='ask', _state_item_id='step')]}
        fixed = tc.apply(parsed, emails, SAM)
        kept = _tasks(fixed)[0].lower()
        assert extra in kept
        assert 'register' not in kept
        assert fixed.get('_currency_closed') == []

        calls = []

        class Db:
            def get_action_item(self, item_id):
                if item_id == 'step':
                    return {'user_id': 'family-b', 'item_id': item_id}
                return None

            def mark_action_done(self, item_id):
                calls.append(('done', item_id))

            def update_action_item_task(self, user_id, item_id, new_task):
                calls.append(('task', new_task))
                return True

            def get_open_action_items(self, user_id):
                return []

        result = tc.commit_stored(Db(), 'family-b', fixed)
        assert result['closed'] == []
        assert calls == [('task', extra)]


def test_then_pay_stays_when_only_the_registration_is_confirmed():
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session, then pay $20.',
               '2026-10-10', thread_id='th-wake'),
        _email('yes', 'Re: Wake Forest session',
               'Registration confirmed for Sam.',
               '2026-10-13', thread_id='th-wake'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session, then pay $20',
        source_email_id='ask', _state_item_id='both')]}
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0].lower()
    assert 'pay' in task and '$20' in task
    assert 'register' not in task
    assert 'wake forest' not in task

    calls = []

    class Db:
        def get_action_item(self, item_id):
            if item_id == 'both':
                return {'user_id': 'family-b', 'item_id': item_id}
            return None

        def mark_action_done(self, item_id):
            calls.append(('done', item_id))

        def update_action_item_task(self, user_id, item_id, task):
            calls.append(('task', task))
            return True

        def get_open_action_items(self, user_id):
            return []

    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == []
    assert calls == [('task', 'pay $20')]


def test_the_row_closes_only_when_every_step_is_confirmed():
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session, then pay $20.',
               '2026-10-10', thread_id='th-wake'),
        _email('yes', 'Re: Wake Forest session',
               'Registration confirmed for Sam.',
               '2026-10-13', thread_id='th-wake'),
        _email('paid', 'Re: Wake Forest session',
               'Your payment has been received.',
               '2026-10-14', thread_id='th-wake'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session, then pay $20',
        source_email_id='ask')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == []


def test_confirming_one_step_keeps_the_unfinished_step():
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session and pay $20.',
               '2026-10-10', thread_id='th-wake'),
        _email('yes', 'Re: Wake Forest session',
               'Registration confirmed for Sam.',
               '2026-10-13', thread_id='th-wake'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session and pay $20',
        source_email_id='ask', _state_item_id='both')]}
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0].lower()
    assert 'pay' in task and '$20' in task
    assert 'register' not in task
    assert 'wake forest' not in task

    calls = []

    class Db:
        def get_action_item(self, item_id):
            if item_id == 'both':
                return {'user_id': 'family-b', 'item_id': item_id}
            return None

        def mark_action_done(self, item_id):
            calls.append(('done', item_id))

        def update_action_item_task(self, user_id, item_id, task):
            calls.append(('task', user_id, item_id, task))
            return True

        def get_open_action_items(self, user_id):
            return []

    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == []
    assert calls == [('task', 'family-b', 'both', 'pay $20')]
    assert not any(call[0] == 'done' for call in calls)


def test_an_optional_call_does_not_become_a_required_to_do():
    emails = [_email(
        'note', 'Notice from the office',
        'Please call the office if you would like to discuss the notice.',
        '2026-10-12')]
    parsed = {'action_items': [_todo(
        'Call the school', source_email_num=1, source_quote=(
            'call the office if you would like to discuss'))]}
    assert tc.grade(parsed, emails, SAM)[0]['kind'] == 'optional_ask'
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == []


def test_an_optional_ask_that_keeps_its_condition_stays_marked_optional():
    emails = [_email(
        'note', 'Notice from the office',
        'Please call the office if you would like to discuss the notice.',
        '2026-10-12')]
    parsed = {'action_items': [_todo(
        'Call the office if you would like to discuss the notice',
        source_email_num=1)]}
    fixed = tc.apply(parsed, emails, SAM)
    assert fixed['action_items'][0]['optional'] is True
    assert 'if you would like' in fixed['action_items'][0]['task']


def test_only_if_on_a_real_ask_keeps_the_condition():
    emails = [_email(
        'jacket', 'Field day',
        'Bring a jacket only if it is raining.', '2026-10-12')]
    parsed = {'action_items': [_todo(
        'Bring a jacket', source_email_num=1)]}
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0].lower()
    assert 'only if' in task
    assert 'raining' in task
    assert fixed['action_items'][0]['optional'] is True


def test_pink_stays_in_the_to_do():
    emails = [_email(
        'pink', 'Pink Out',
        'Pink Out: wear a pink top.', '2026-10-12')]
    parsed = {'action_items': [_todo('Wear any top', source_email_num=1)]}
    assert any(item['kind'] == 'requirement_dropped'
               for item in tc.grade(parsed, emails, SAM))
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0].lower()
    assert 'pink' in task
    assert 'any' not in task


def test_a_must_requirement_stays_word_for_word():
    sentence = 'Non-resident children must be accompanied by a resident.'
    emails = [_email('rule', 'Pool guest rule', sentence, '2026-10-12')]
    parsed = {'action_items': [_todo(
        'Outside guests need a resident host',
        source_quote=sentence, source_email_num=1)]}
    fixed = tc.apply(parsed, emails, SAM)
    task = _tasks(fixed)[0]
    assert task == sentence
    assert 'host' not in task.lower()


# --- do not close or rewrite a real to-do ----------------------------------

def test_wear_is_not_closed_by_a_confirmation():
    emails = [
        _email('pink', 'Pink Out', 'Pink Out: wear a pink top.', '2026-10-10'),
        _email('yes', 'Confirmed', 'Registration confirmed for Sam.',
               '2026-10-13'),
    ]
    parsed = {'action_items': [_todo('Wear a pink top', source_email_num=1)]}
    fixed = tc.apply(parsed, emails, SAM)
    assert 'pink' in _tasks(fixed)[0].lower()


def test_a_different_childs_confirmation_does_not_close_it():
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session.', '2026-10-10',
               thread_id='th-wake'),
        _email('yes', 'Re: Wake Forest session',
               'Registration confirmed for Mia.', '2026-10-13',
               thread_id='th-wake'),
    ]
    parsed = {'action_items': [_todo(
        'Register for the Wake Forest session', child='Sam',
        source_email_num=1)]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == ['Register for the Wake Forest session']


def test_two_registrations_are_not_both_closed_by_a_bare_confirmation():
    emails = [
        _email('wake', 'Wake Forest session',
               'Please register for the Wake Forest session.', '2026-10-10'),
        _email('swim', 'Swim team',
               'Please register Sam for the swim team.', '2026-10-11'),
        _email('yes', 'Confirmed',
               'Registration confirmed for Sam.', '2026-10-13'),
    ]
    parsed = {'action_items': [
        _todo('Register for the Wake Forest session', source_email_id='wake'),
        _todo('Register Sam for the swim team', source_email_id='swim'),
    ]}
    fixed = tc.apply(parsed, emails, SAM)
    assert len(_tasks(fixed)) == 2


def test_a_named_confirmation_closes_only_that_registration():
    emails = [
        _email('wake', 'Wake Forest session',
               'Please register for the Wake Forest session.', '2026-10-10'),
        _email('swim', 'Swim team',
               'Please register Sam for the swim team.', '2026-10-11'),
        _email('yes', 'Wake Forest session',
               'Registration confirmed for Sam for the Wake Forest session.',
               '2026-10-13'),
    ]
    parsed = {'action_items': [
        _todo('Register for the Wake Forest session', source_email_id='wake'),
        _todo('Register Sam for the swim team', source_email_id='swim'),
    ]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == ['Register Sam for the swim team']


def test_a_festival_signup_deadline_is_not_a_registration():
    """A bare registration receipt is a different ask from 'sign up by Friday'."""
    emails = [
        _email('fest', 'Fall Festival',
               'Please sign up for the Fall Festival by Friday, October 30.',
               '2026-10-14'),
        _email('yes', 'You are confirmed',
               'Registration confirmed for Sam.', '2026-10-15'),
        _email('done', 'Re: Fall Festival',
               'Thanks for signing up for the Fall Festival.', '2026-10-16',
               thread_id='th-fest'),
    ]
    still_open = {'action_items': [_todo(
        'Sign up for the Fall Festival by October 30',
        source_email_id='fest')]}
    fixed = tc.apply(still_open, emails[:2], SAM)
    assert _tasks(fixed) == ['Sign up for the Fall Festival by October 30']
    closed = tc.apply(still_open, emails, SAM)
    assert _tasks(closed) == []


def test_if_you_have_not_already_stays_a_real_to_do():
    emails = [_email(
        'photos', 'Picture day',
        'Please register for photo orders if you have not already.',
        '2026-10-12')]
    task = 'Register for photo orders if you have not already'
    parsed = {'action_items': [_todo(task, source_email_num=1)]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == [task]
    assert 'optional' not in fixed['action_items'][0]


# --- #649 planted to-dos must still be found --------------------------------

def _planted_letter():
    emails = [
        _email('fest', 'Fall Festival',
               'Fall Festival on Saturday, November 7, 10:00 AM to 2:00 PM. '
               'Please sign up by Friday, October 30.', '2026-10-14'),
        _email('pics', 'Picture Day',
               'Picture Day is October 20 at 10:30. Order online by Oct 19. '
               'Retakes are November 10.', '2026-10-14'),
        _email('slip', 'Field trip',
               'Return the permission slip and $12 by October 16.',
               '2026-10-14'),
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session.', '2026-10-10',
               thread_id='th-wake'),
        _email('yes', 'Re: Wake Forest session',
               'Registration confirmed for Sam.', '2026-10-13',
               thread_id='th-wake'),
        _email('note', 'Notice from the office',
               'Please call the office if you would like to discuss.',
               '2026-10-12'),
    ]
    parsed = {'action_items': [
        _todo('Sign up for the Fall Festival by October 30',
              source_email_id='fest'),
        _todo('Order Picture Day photos by Oct 19', source_email_id='pics'),
        _todo('Return the permission slip and $12', source_email_id='slip'),
        _todo('Register for the Wake Forest session', source_email_id='ask'),
        _todo('Call the school', source_email_id='note', source_quote=(
            'call the office if you would like to discuss')),
    ]}
    return parsed, emails


def test_replay_drops_wrong_to_dos_and_keeps_planted_ones():
    parsed, emails = _planted_letter()
    report = tc.replay([{'parsed': parsed, 'emails': emails, 'children': SAM}])
    assert report['before'] > report['after']
    assert report['after'] == 0
    tasks = ' '.join(_tasks(report['letters'][0])).lower()
    assert 'fall festival' in tasks
    assert 'oct 19' in tasks
    assert '$12' in tasks
    assert 'wake forest' not in tasks
    assert 'call the school' not in tasks


def test_apply_does_not_change_the_letter_it_was_given():
    parsed, emails = _planted_letter()
    snapshot = copy.deepcopy(parsed)
    tc.apply(parsed, emails, SAM)
    assert parsed == snapshot


# --- one account never leaks into another -----------------------------------

def test_another_accounts_confirmation_does_not_close_this_to_do():
    emails = [
        _email('a-ask', 'Swim', 'Please register for swim.', '2026-10-10',
               source_mailbox_user_id='acct-a'),
        _email('a-yes', 'Re: Swim', 'Registration confirmed for Sam.',
               '2026-10-13', source_mailbox_user_id='acct-a',
               thread_id='th-a'),
        _email('b-ask', 'Swim', 'Please register for swim.', '2026-10-10',
               source_mailbox_user_id='acct-b', thread_id='th-b'),
    ]
    parsed = {'action_items': [_todo(
        'Register for swim', source_email_id='b-ask',
        source_mailbox_user_id='acct-b')]}
    fixed = tc.apply(parsed, emails, SAM)
    assert _tasks(fixed) == ['Register for swim']
    assert 'Wake Forest' not in str(fixed)


def test_running_one_family_then_another_does_not_carry_words_across():
    first = tc.apply(
        {'action_items': [_todo('Register for the Wake Forest session',
                                source_email_id='ask')]},
        [_email('ask', 'Wake Forest session',
                'Please register for the Wake Forest session.', '2026-10-10',
                thread_id='th-wake'),
         _email('yes', 'Re: Wake Forest session',
                'Registration confirmed for Sam.', '2026-10-13',
                thread_id='th-wake')],
        SAM)
    assert _tasks(first) == []
    second = tc.apply(
        {'action_items': [_todo('Sign up for the Fall Festival by October 30',
                                source_email_id='fest')]},
        [_email('fest', 'Fall Festival',
                'Please sign up by Friday, October 30.', '2026-10-14')],
        SAM)
    assert 'Wake Forest' not in str(second)
    assert 'Fall Festival' in _tasks(second)[0]


def test_a_saved_close_never_marks_another_accounts_to_do_done():
    calls = []

    class Db:
        def get_action_item(self, item_id):
            if item_id == 'mine':
                return {'user_id': 'family-b', 'item_id': item_id}
            if item_id == 'theirs':
                return {'user_id': 'family-a', 'item_id': item_id}
            return None

        def mark_action_done(self, item_id):
            calls.append(('done', item_id))

        def update_action_item_task(self, user_id, item_id, task):
            calls.append(('task', user_id, item_id, task))
            return True

    result = tc.commit_stored(Db(), 'family-b', {
        '_currency_closed': ['mine', 'theirs'],
        'action_items': [{
            'item_id': 'priced',
            'task': 'Buy tickets, $15 for adults and $7 for students',
            '_currency_task_updated': True,
        }],
    })
    assert result['closed'] == ['mine']
    assert calls == [('done', 'mine')]


def test_the_saved_copy_is_closed_for_this_account_only():
    """The writer puts the saved id on the row, not in item_id."""
    calls = []

    class Db:
        def get_action_item(self, item_id):
            owners = {
                'wake-saved': 'family-b',
                'swim-saved': 'family-b',
                'other-family': 'family-a',
            }
            owner = owners.get(item_id)
            return {'user_id': owner, 'item_id': item_id} if owner else None

        def mark_action_done(self, item_id):
            calls.append(item_id)

        def get_open_action_items(self, user_id):
            assert user_id == 'family-b'
            return [
                {'item_id': 'wake-saved', 'user_id': 'family-b',
                 'task': 'Register for the Wake Forest session',
                 'child_name': 'Sam'},
                {'item_id': 'swim-saved', 'user_id': 'family-b',
                 'task': 'Register Sam for the swim team',
                 'child_name': 'Sam'},
                {'item_id': 'other-family', 'user_id': 'family-a',
                 'task': 'Register for the Wake Forest session',
                 'child_name': 'Sam'},
            ]

        def update_action_item_task(self, user_id, item_id, task):
            return False

    parsed, emails = _planted_letter()
    parsed['action_items'][3]['_state_item_id'] = 'wake-saved'
    fixed = tc.apply(parsed, emails, SAM)
    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == ['wake-saved']
    assert calls == ['wake-saved']
    assert 'wake forest' not in ' '.join(_tasks(fixed)).lower()


def test_one_saved_ask_with_the_same_words_is_closed():
    calls = []

    class Db:
        def get_action_item(self, item_id):
            if item_id == 'wake-saved':
                return {'user_id': 'family-b', 'item_id': item_id}
            return None

        def mark_action_done(self, item_id):
            calls.append(item_id)

        def get_open_action_items(self, user_id):
            assert user_id == 'family-b'
            return [
                {'item_id': 'wake-saved',
                 'task': 'Register for the Wake Forest session',
                 'child_name': 'Sam'},
                {'item_id': 'swim-saved',
                 'task': 'Register Sam for the swim team',
                 'child_name': 'Sam'},
            ]

    parsed, emails = _planted_letter()
    fixed = tc.apply(parsed, emails, SAM)
    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == ['wake-saved']
    assert calls == ['wake-saved']


def test_a_saved_to_do_that_names_something_else_stays_open():
    calls = []

    class Db:
        def get_action_item(self, item_id):
            return {'user_id': 'family-b', 'item_id': item_id}

        def mark_action_done(self, item_id):
            calls.append(item_id)

        def get_open_action_items(self, user_id):
            return [{
                'item_id': 'both',
                'task': 'Register for the Wake Forest session and the spring concert',
                'child_name': 'Sam',
            }]

    parsed, emails = _planted_letter()
    fixed = tc.apply(parsed, emails, SAM)
    result = tc.commit_stored(Db(), 'family-b', fixed)
    assert result['closed'] == []
    assert calls == []


def test_a_saved_price_rewrite_stays_on_this_account():
    calls = []

    class Db:
        def get_action_item(self, item_id):
            return {'user_id': 'family-b', 'item_id': item_id}

        def mark_action_done(self, item_id):
            calls.append(('done', item_id))

        def update_action_item_task(self, user_id, item_id, task):
            calls.append((user_id, item_id, task))
            return True

    tc.commit_stored(Db(), 'family-b', {'action_items': [{
        'item_id': 'priced',
        'task': 'Buy tickets, $15 for adults and $7 for students',
        '_currency_task_updated': True,
    }]})
    assert calls == [(
        'family-b', 'priced',
        'Buy tickets, $15 for adults and $7 for students')]


def test_a_saved_wording_fix_uses_the_id_the_writer_copied():
    calls = []

    class Db:
        def get_action_item(self, item_id):
            if item_id == 'pink-saved':
                return {'user_id': 'family-b', 'item_id': item_id}
            return None

        def update_action_item_task(self, user_id, item_id, task):
            calls.append((user_id, item_id, task))
            return True

    emails = [_email('pink', 'Pink Out', 'Pink Out: wear a pink top.',
                      '2026-10-12')]
    parsed = {'action_items': [_todo(
        'Wear any top', source_email_num=1, _state_item_id='pink-saved')]}
    fixed = tc.apply(parsed, emails, SAM)
    tc.commit_stored(Db(), 'family-b', fixed)
    assert calls == [('family-b', 'pink-saved', 'Pink Out: wear a pink top.')]
    assert 'pink' in calls[0][2].lower()


# --- the letter path and the writer's rule ----------------------------------

def test_the_writer_is_told_to_keep_conditions_and_close_done_asks():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, SAM, [], '2026-10-15')
    assert 'closes an earlier to-do' in prompt
    assert 'if you would like' in prompt
    assert 'word for word' in prompt
    rubric = oneshot_digest._CHECK_RUBRIC
    assert 'optional_ask' in rubric
    assert 'if you would like' in rubric
    assert oneshot_digest.CHECK_ACTIONS['optional_ask'] == 'report'
    assert oneshot_digest.CHECK_ACTIONS['already_done'] == 'report'
    assert oneshot_digest.CHECK_ACTIONS['dropped_requirement'] == 'report'


def test_finalize_uses_this_familys_emails_to_drop_a_finished_to_do():
    emails = [
        _email('ask', 'Wake Forest session',
               'Please register for the Wake Forest session.', '2026-10-10',
               thread_id='th-wake'),
        _email('yes', 'Re: Wake Forest session',
               'Registration confirmed for Sam.', '2026-10-13',
               thread_id='th-wake'),
    ]
    parsed = {
        'events': [],
        'action_items': [_todo(
            'Register for the Wake Forest session', source_email_id='ask',
            layer='must_know')],
    }
    out = oneshot_digest.finalize_one_brain_letter(
        parsed, SAM, today_iso='2026-10-15',
        judge_ctx={'emails': emails})
    assert _tasks(out) == []


def test_finalize_without_emails_leaves_the_to_do_alone():
    parsed = {
        'events': [],
        'action_items': [_todo('Register for the Wake Forest session')],
    }
    out = oneshot_digest.finalize_one_brain_letter(
        parsed, SAM, today_iso='2026-10-15')
    assert _tasks(out) == ['Register for the Wake Forest session']


# --- saved sources are not positions in tomorrow's inbox -------------------

@pytest.mark.parametrize('hint', [
    {},
    {'source_email_num': 1},
    {'source_subject': 'Your Sunday evening order receipt'},
    {'source_quote': 'Pay details: order complete.'},
])
def test_missing_saved_source_never_borrows_receipt_markup(hint):
    task = _todo(
        'Pay on site for the inspection',
        description='Full payment is due on site.',
        deadline='2026-10-20', child='Family',
        source_email_id='original-inspection-email',
        _state_item_id='saved-inspection-task', **hint)
    parsed = {'action_items': [task]}
    receipt = _email(
        'unrelated-receipt', 'Your Sunday evening order receipt',
        '<html><head><style>.payment {color: black; background: white;}'
        '</style></head><body>Pay details: order complete.</body></html>',
        '2026-10-19')
    before = copy.deepcopy(parsed)
    fixed = tc.apply(parsed, [receipt], SAM)
    assert fixed['action_items'] == [task]
    assert fixed['_currency_closed'] == []
    assert tc.grade(fixed, [receipt], SAM) == []
    assert parsed == before


def test_no_resolved_source_does_not_restore_words_from_overlap():
    task = _todo('Bring a shirt')
    other = _email('other', 'Other activity', 'Bring a black shirt.',
                   '2026-10-19')
    assert tc.apply({'action_items': [task]}, [other], SAM)['action_items'] == [task]


def test_stable_source_wins_over_stale_number_and_restores_real_requirement():
    emails = [
        _email('other', 'Other activity', 'Wear a black top.', '2026-10-19'),
        _email('pink', 'Pink Out', 'Pink Out: wear a pink top.', '2026-10-18'),
    ]
    task = _todo('Wear any top', source_email_id='pink',
                 source_email_num=1, _state_item_id='pink-saved')
    fixed = tc.apply({'action_items': [task]}, emails, SAM)
    assert _tasks(fixed) == ['Pink Out: wear a pink top.']
    assert fixed['action_items'][0]['source_email_id'] == 'pink'
    assert fixed['action_items'][0]['_currency_task_updated'] is True


@pytest.mark.parametrize('hint', [
    {'source_subject': 'Pink Out'},
    {'source_quote': 'wear a pink top'},
])
def test_unidentified_draft_can_still_use_its_source_hint(hint):
    email = _email('pink', 'Pink Out', 'Pink Out: wear a pink top.',
                   '2026-10-18')
    task = _todo('Wear any top', **hint)
    assert _tasks(tc.apply({'action_items': [task]}, [email], SAM)) == [
        'Pink Out: wear a pink top.']


def test_missing_source_in_own_mailbox_does_not_read_matching_other_mailbox_id():
    task = _todo('Wear any top', source_email_id='pink',
                 source_email_num=1, source_mailbox_user_id='own')
    emails = [
        _email('other', 'Other activity', 'Wear a black top.', '2026-10-19',
               mailbox_user_id='own'),
        _email('pink', 'Pink Out', 'Wear a pink top.', '2026-10-19',
               mailbox_user_id='other-family'),
    ]
    assert tc.apply({'action_items': [task]}, emails, SAM)['action_items'] == [task]


def test_bound_original_still_accepts_a_later_specific_confirmation():
    task = _todo('Register for the Wake Forest session',
                 source_email_id='original',
                 source_email_num=1, _state_item_id='wake-saved')
    original = _email(
        'original', 'Wake Forest session',
        'Please register for the Wake Forest session.',
        '2026-10-18')
    receipt = _email(
        'later-receipt', 'Wake Forest session',
        'Registration confirmed for Sam for the Wake Forest session.',
        '2026-10-19')
    fixed = tc.apply({'action_items': [task]}, [original, receipt], SAM)
    assert fixed['action_items'] == []
    assert fixed['_currency_closed'] == ['wake-saved']


def test_strict_wording_binding_does_not_change_receipt_occurrence_matching():
    """The bounded wording fix must not newly close a different class."""
    task = _todo(
        'Register for Sam pottery class', child='Sam',
        deadline='2026-10-20', related_event_date='2026-10-27',
        source_email_id='missing-original', source_email_num=1,
        _state_item_id='saved-pottery')
    receipt = _email(
        'old-receipt', 'Pottery class',
        'Registration confirmed for Sam pottery class on October 20.',
        '2026-10-19')
    fixed = tc.apply({'action_items': [task]}, [receipt], SAM)
    assert fixed['action_items'] == [task]
    assert fixed['_currency_closed'] == []


def test_missing_source_does_not_persist_an_unrelated_task_rewrite():
    task = _todo('Pay on site for the inspection',
                 source_email_id='original-not-in-window',
                 _state_item_id='saved-task')
    other = _email('other', 'Payment details', 'Pay using the white envelope.',
                   '2026-10-19')
    fixed = tc.apply({'action_items': [task]}, [other], SAM)

    class NoWrites:
        def get_open_action_items(self, _user_id):
            return []

        def get_action_item(self, _item_id):
            pytest.fail('Unchanged task must not enter the write path')

    assert tc.commit_stored(NoWrites(), 'own-family', fixed) == {
        'closed': [], 'rewritten': []}


def test_unfinished_task_survives_next_day_in_html_links_and_controls(tmp_path):
    """No-send, real-store/render check, with no writer or receipt API call."""
    from datetime import datetime
    from urllib.parse import parse_qs, urlparse

    from bs4 import BeautifulSoup
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / 'source-bound-task.db'))
    uid = db.create_user('source-bound@example.com', 'source-bound-google')
    source_id = '1a123456789abcde'
    task = _todo(
        'Pay on site for the inspection', child='Family',
        description='Full payment is due on site.', deadline='2026-10-20',
        gmail_id=source_id, source_email_id=source_id,
        source_subject='Inspection instructions')
    data = oneshot_digest.persist_one_brain_letter(
        db, uid, {'action_items': [task]}, 'https://example.test')
    original_id = data['action_items'][0]['_action_id']
    original_source = data['action_items'][0]['source_email_id']
    receipt = _email(
        '1a23456789abcdef', 'Your Sunday evening order receipt',
        '<html><head><style>.payment {color: black; background: white;}'
        '</style></head><body>Pay details: order complete.</body></html>',
        '2026-10-19')

    for day, inbox in [('2026-10-18', []), ('2026-10-19', [receipt])]:
        data = tc.apply(data, inbox, [])
        assert tc.commit_stored(db, uid, data) == {'closed': [], 'rewritten': []}
        data['_one_brain_two_layer'] = True
        sender = DigestSender(None, 'https://example.test', db, user_id=uid)
        sender._v2_local_now_cache = datetime.fromisoformat(f'{day}T07:00:00-04:00')
        sender._cached_user_email = 'source-bound@example.com'
        html = sender._generate_html_v2_one_brain(data, len(inbox))
        soup = BeautifulSoup(html, 'html.parser')
        text = soup.get_text(' ', strip=True)
        assert 'Pay on site for the inspection' in text
        assert 'Full payment is due on site.' in text
        assert 'order complete' not in text and '.payment' not in text
        links = {a.get_text(' ', strip=True): a['href']
                 for a in soup.select('a[href]')}
        calendar = parse_qs(urlparse(links['+Calendar']).query)
        assert calendar['text'] == ['Pay on site for the inspection']
        assert calendar['dates'] == ['20261020/20261021']
        assert source_id in links['See email']
        assert original_id in links['Did it \u2713']
        assert original_id in links['Hide']
        assert data['action_items'][0]['_action_id'] == original_id
        assert data['action_items'][0]['source_email_id'] == original_source
    assert db.get_action_item(original_id)['task'] == 'Pay on site for the inspection'
