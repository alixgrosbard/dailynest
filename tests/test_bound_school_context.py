import pytest


TARGET_TITLE = 'HHS Girls Soccer: Youth Appreciation Night'
TARGET_DAY = '2026-09-18'
OLD_CLOCK = '19:00'
SOURCE_ID = 'harbor-original-123'
MAILBOX = 'mailbox-user-1'
AMENDMENT_TIMESTAMP = '2026-09-13T12:00:00+00:00'


def original_source():
    return {
        'gmail_id': SOURCE_ID,
        'source_mailbox_user_id': MAILBOX,
        'date': 'Sat, 12 Sep 2026 20:00:00 +0000',
        'subject': (
            'HHS Girls Soccer - Youth Appreciation Night - '
            'Friday September 18th'),
        'body': (
            'Look out for Harbor Girls High School players at the entrance.\n\n'
            'The Harbor Cardinals will host Bayside Tigers at 7pm at Harbor '
            'Stadium on Friday September 18th for their annual Youth '
            'Appreciation Night event.'),
    }


def derive(source=None, **overrides):
    from bound_school_context import derive_bound_school_context

    arguments = {
        'target_title': TARGET_TITLE,
        'target_day': TARGET_DAY,
        'old_clock': OLD_CLOCK,
        'original_source': original_source() if source is None else source,
        'expected_source_id': SOURCE_ID,
        'expected_mailbox': MAILBOX,
        'amendment_timestamp': AMENDMENT_TIMESTAMP,
    }
    arguments.update(overrides)
    return derive_bound_school_context(**arguments)


def test_derives_alias_only_from_the_bound_original_occurrence():
    """Removing any source-envelope or occurrence check must break this proof."""
    assert derive() == {
        'acronym': 'HHS',
        'organization_name': 'Harbor',
        'canonical_school_name': 'Harbor High School',
        'expanded_title': 'Harbor Girls Soccer: Youth Appreciation Night',
        'source_email_id': SOURCE_ID,
        'source_mailbox_user_id': MAILBOX,
        'source_timestamp': '2026-09-12T20:00:00+00:00',
        'old_value': '2026-09-18 19:00:00',
        'target_title': TARGET_TITLE,
        'opponent_tokens': ['bayside', 'tigers'],
    }


@pytest.mark.parametrize('source_id', [None, '', 'different-message'])
def test_rejects_missing_or_wrong_original_message_id(source_id):
    source = original_source()
    if source_id is None:
        source.pop('gmail_id')
    else:
        source['gmail_id'] = source_id

    assert derive(source) is None


def test_rejects_source_from_a_different_authorized_mailbox():
    source = original_source()
    source['source_mailbox_user_id'] = 'partner-mailbox-user'
    source['user_id'] = MAILBOX

    assert derive(source) is None


@pytest.mark.parametrize('flag, value', [
    ('truncated', True),
    ('body_truncated', True),
    ('body_truncated', 1),
])
def test_rejects_partial_original_source_bodies(flag, value):
    source = original_source()
    source[flag] = value

    assert derive(source) is None


@pytest.mark.parametrize('date', [
    'Sun, 13 Sep 2026 12:00:00 +0000',
    'Sun, 13 Sep 2026 13:00:00 +0000',
    '',
])
def test_original_source_must_have_a_timestamp_strictly_before_amendment(date):
    source = original_source()
    source['date'] = date

    assert derive(source) is None


def test_rejects_a_same_named_annual_event_outside_the_occurrence_window():
    source = original_source()
    source['date'] = 'Fri, 12 Sep 2025 20:00:00 +0000'

    assert derive(source) is None


def test_rejects_source_timestamp_after_the_original_occurrence():
    source = original_source()
    source['date'] = 'Fri, 18 Sep 2026 20:00:00 +0000'

    assert derive(
        source, amendment_timestamp='2026-09-19T12:00:00+00:00') is None


@pytest.mark.parametrize(
    'replacement',
    [
        ('September 18th', 'September 19th'),
        ('7pm', '6pm'),
        ('Youth Appreciation Night', 'Senior Recognition Night'),
    ],
)
def test_rejects_a_different_original_occurrence(replacement):
    source = original_source()
    old, new = replacement
    source['subject'] = source['subject'].replace(old, new)
    source['body'] = source['body'].replace(old, new)

    assert derive(source) is None


def test_rejects_conflicting_day_between_subject_and_event_paragraph():
    source = original_source()
    source['body'] = source['body'].replace(
        'September 18th', 'September 19th')

    assert derive(source) is None


def test_rejects_school_name_in_an_unrelated_paragraph():
    source = original_source()
    source['body'] = (
        'Harbor Girls High School publishes a weekly community bulletin.\n\n'
        'Registration information is available on the district website.\n\n'
        'The Harbor Cardinals will host Bayside Tigers at 7pm on Friday '
        'September 18th for their annual Youth Appreciation Night event.')

    assert derive(source) is None


def test_rejects_school_name_found_only_in_quoted_mail():
    source = original_source()
    source['body'] = (
        'The Harbor Cardinals will host Bayside Tigers at 7pm on Friday '
        'September 18th for their annual Youth Appreciation Night event.\n\n'
        'On Tue, Sep 1, 2026, Coach wrote:\n'
        '> Look out for Harbor Girls High School players at the entrance.')

    assert derive(source) is None


def test_rejects_multiple_named_schools_near_the_event():
    source = original_source()
    source['body'] = source['body'].replace(
        'Harbor Girls High School players',
        'Harbor Girls High School and Bayside Girls High School players')

    assert derive(source) is None


@pytest.mark.parametrize(
    'target_title, school_name',
    [
        ('HHS Girls Soccer: Youth Appreciation Night',
         'Harbor Boys High School'),
        ('HHS Girls Soccer: Youth Appreciation Night',
         'Bayside Girls High School'),
        ('ZZS Girls Soccer: Youth Appreciation Night',
         'Harbor Girls High School'),
    ],
)
def test_rejects_wrong_gender_or_organization_acronym(target_title, school_name):
    source = original_source()
    source['subject'] = source['subject'].replace('HHS', target_title.split()[0])
    source['body'] = source['body'].replace(
        'Harbor Girls High School', school_name)

    assert derive(source, target_title=target_title) is None


def test_does_not_use_an_unproven_school_alias():
    source = original_source()
    source['subject'] = source['subject'].replace('HHS', 'SHS')
    source['body'] = source['body'].replace(
        'Harbor Girls High School', 'Seaview Academy')

    assert derive(
        source, target_title='SHS Girls Soccer: Youth Appreciation Night') is None


def test_alias_derivation_is_generic_and_not_a_hardcoded_school_table():
    source = original_source()
    source['subject'] = source['subject'].replace('HHS', 'CHHS')
    source['body'] = source['body'].replace(
        'Harbor Girls High School', 'Cedar Harbor Girls High School')
    source['body'] = source['body'].replace('Harbor Cardinals', 'Cedar Cardinals')

    context = derive(
        source, target_title='CHHS Girls Soccer: Youth Appreciation Night')

    assert context['organization_name'] == 'Cedar Harbor'
    assert context['canonical_school_name'] == 'Cedar Harbor High School'
    assert context['expanded_title'] == (
        'Cedar Harbor Girls Soccer: Youth Appreciation Night')


def test_original_subject_must_name_every_target_token_in_order():
    source = original_source()
    source['subject'] = (
        'HHS Girls Soccer - Senior Night - Friday September 18th')

    assert derive(source) is None


def test_original_subject_may_insert_only_generic_team_words():
    source = original_source()
    source['subject'] = (
        'HHS Girls Varsity Soccer Team - The Youth Appreciation Night Game - '
        'Friday September 18th')

    context = derive(source)

    assert context['expanded_title'] == (
        'Harbor Girls Soccer: Youth Appreciation Night')


def test_school_name_may_omit_the_matching_gender_descriptor():
    source = original_source()
    source['body'] = source['body'].replace(
        'Harbor Girls High School', 'Harbor High School')

    context = derive(source)

    assert context['canonical_school_name'] == 'Harbor High School'


def test_preserves_directional_opponent_words_for_the_caller():
    source = original_source()
    source['body'] = source['body'].replace(
        'Bayside Tigers', 'South Bayside Tigers')

    context = derive(source)

    assert context['opponent_tokens'] == ['south', 'bayside', 'tigers']


def test_rejects_multiple_opponent_contexts_in_the_original_event_paragraph():
    source = original_source()
    source['body'] = source['body'].replace(
        'Bayside Tigers at 7pm',
        'Bayside Tigers at 7pm and play Northport Lions at 7pm')

    assert derive(source) is None


@pytest.mark.parametrize('verb', ['might host', 'will not host'])
def test_rejects_uncertain_or_negated_old_clock_clause(verb):
    source = original_source()
    source['body'] = source['body'].replace('will host', verb)

    assert derive(source) is None


def test_unrelated_later_invitation_does_not_negate_the_factual_old_clock():
    source = original_source()
    source['body'] += ' Families would love a big crowd.'

    assert derive(source)['old_value'] == '2026-09-18 19:00:00'


def test_only_matching_gender_word_is_removed_from_school_name():
    source = original_source()
    source['subject'] = source['subject'].replace('HHS', 'GHHS')
    source['body'] = source['body'].replace(
        'Harbor Girls High School', 'Girls Harbor Girls High School')
    source['body'] = source['body'].replace('Harbor Cardinals', 'Girls Cardinals')

    context = derive(
        source, target_title='GHHS Girls Soccer: Youth Appreciation Night')

    assert context['organization_name'] == 'Girls Harbor'
    assert context['canonical_school_name'] == 'Girls Harbor High School'
