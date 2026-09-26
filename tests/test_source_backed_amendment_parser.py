import pytest


AMENDMENT = (
    'Harbor Girls Soccer has an amended kick off time of 5pm - not 7pm. '
    'The game is on 9/18.'
)

BOUND_HARBOR_CONTEXT = {
    'acronym': 'HHS',
    'organization_name': 'Harbor',
    'opponent_tokens': ['bayside', 'tigers'],
}


@pytest.mark.parametrize('body', [
    'Harbor Girls Soccer might have an amended kick off time of 5pm - not 7pm. '
    'The game is on 9/18.',
    'Has Harbor Girls Soccer changed kick off time to 5pm - not 7pm? '
    'The game is on 9/18.',
])
def test_explicit_old_to_new_rejects_unconfirmed_amendment_sentences(body):
    """Removing the sentence-level certainty guard would admit speculation."""
    from source_backed_amendments import explicit_old_to_new

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_ignores_html_quoted_old_amendment():
    """Removing HTML quote stripping would revive an obsolete message tail."""
    from source_backed_amendments import explicit_old_to_new

    body = (
        'Please disregard the message below.<blockquote>'
        'Harbor Girls Soccer has an amended kick off time of 5pm - not 7pm. '
        'The game is on 9/18.</blockquote>'
    )

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_ignores_nested_html_quoted_amendment():
    """Stopping at an inner quote close would revive the outer quoted reply."""
    from source_backed_amendments import explicit_old_to_new

    body = (
        '<p>Ignore old reply.</p><blockquote>old <blockquote>older text'
        '</blockquote> Harbor Girls Soccer has an amended kick off time of '
        '5pm - not 7pm on 9/18.</blockquote>'
    )

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_rejects_reply_tail_when_quote_guard_is_enabled(monkeypatch):
    """A reply-strip feature flag must not turn quoted evidence into a correction."""
    from source_backed_amendments import explicit_old_to_new

    monkeypatch.setenv('QUOTE_STRIP_DATE_GUARD', '1')
    body = (
        'Please ignore the old message below.\n'
        'On Tuesday, September 16, 2026, someone wrote:\n'
        'Harbor Girls Soccer has an amended kick off time of 5pm - not 7pm. '
        'The game is on 9/18.'
    )

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_keeps_later_unrelated_conditional_prose():
    """A whole-body tentative-word scan would discard a confirmed update."""
    from source_backed_amendments import explicit_old_to_new

    body = AMENDMENT + ' GHS Girls would love a big crowd.'

    assert explicit_old_to_new(body) == ('19:00', '17:00', body)


@pytest.mark.parametrize('body', [
    ('Riverdale varsity soccer game has not amended kickoff to 5pm - instead '
     'of 6pm on 9/22.'),
    ('If Riverdale varsity soccer game changed kickoff to 5pm - instead of 6pm '
     'on 9/22, we will tell you.'),
    ('Whether Riverdale varsity soccer game changed kickoff to 5pm - instead '
     'of 6pm on 9/22 remains unknown.'),
])
def test_explicit_old_to_new_rejects_negated_or_conditional_amendment(body):
    from source_backed_amendments import amendment_identity_matches, explicit_old_to_new

    assert explicit_old_to_new(body) is None
    assert not amendment_identity_matches(
        'Riverdale varsity soccer game', body, '2026-09-22', '17:00')


@pytest.mark.parametrize('body, expected', [
    ('The game is September 18, 2026.', True),
    ('The game is September 18, 2025.', False),
    ('The game is September 18, 1999.', False),
    ('The game is 9/18/2026.', True),
    ('The game is 9/18/25.', False),
    ('The game is 2026-09-18.', True),
    ('The game is September 18, 2026 and 9/19.', False),
])
def test_names_day_respects_explicit_years_and_rejects_conflicting_dates(body, expected):
    """Dropping an explicit year or extra date would bind an amendment to the wrong day."""
    from source_backed_amendments import names_day

    assert names_day(body, '2026-09-18') is expected


def test_identity_must_be_in_the_amendment_proposition_not_another_sentence():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Springfield varsity football game remains at 6 PM. '
        'Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. '
        'Tuesday September 22.'
    )
    assert amendment_identity_matches(
        'Riverdale varsity soccer game', body, '2026-09-22', '17:00')
    assert not amendment_identity_matches(
        'Springfield varsity football game', body, '2026-09-22', '17:00')


@pytest.mark.parametrize('body', [
    ('Springfield varsity football game remains at 6 PM / Riverdale varsity '
     'soccer game amended kickoff to 5 PM - instead of 6 PM on September 22.'),
    ('Unlike Springfield varsity football game Riverdale varsity soccer game '
     'amended kickoff to 5 PM - instead of 6 PM on September 22.'),
    ('Springfield varsity football game (Riverdale varsity soccer game) '
     'amended kickoff to 5 PM - instead of 6 PM on September 22.'),
    ('Springfield varsity football game: Riverdale varsity soccer game '
     'amended kickoff to 5 PM - instead of 6 PM on September 22.'),
])
def test_ambiguous_pre_amendment_subject_cannot_retime_named_target(body):
    from source_backed_amendments import amendment_identity_matches

    assert not amendment_identity_matches(
        'Springfield varsity football game', body, '2026-09-22', '17:00')


@pytest.mark.parametrize('companion', [
    'Pregame dinner for',
    'Transport for',
    'Check-in for',
])
def test_companion_subject_cannot_retime_its_named_event(companion):
    from source_backed_amendments import amendment_identity_matches

    body = (companion + ' Springfield varsity football game amended start to '
            '5pm - instead of 6pm on September 22.')
    assert not amendment_identity_matches(
        'Springfield varsity football game', body, '2026-09-22', '17:00')


@pytest.mark.parametrize('body', [
    ('Springfield varsity football game remains at 6 PM; Riverdale varsity '
     'soccer game amended kickoff to 5pm - instead of 6pm. Tuesday September 22.'),
    ('Springfield varsity football game remains at 6 PM, but Riverdale varsity '
     'soccer game amended kickoff to 5pm - instead of 6pm. Tuesday September 22.'),
    ('Springfield varsity football game remains at 6 PM and Riverdale varsity '
     'soccer game amended kickoff to 5pm - instead of 6pm. Tuesday September 22.'),
    ('Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm, '
     'Springfield varsity football game remains at 6 PM. Tuesday September 22.'),
    ('<p>Springfield varsity football game remains at 6 PM</p>'
     '<p>Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm '
     'on September 22.</p>'),
])
def test_identity_clause_boundaries_reject_competing_event(body):
    from source_backed_amendments import amendment_identity_matches

    assert not amendment_identity_matches(
        'Springfield varsity football game', body, '2026-09-22', '17:00')


def test_acronym_bridge_requires_current_statement_with_new_clock_and_day():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Bayside '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Varsity Soccer Team vs Bayside Tigers plays at 5pm on 9/18.'
    )
    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')
    assert amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00',
        BOUND_HARBOR_CONTEXT)
    old_clock_only = body.replace('plays at 5pm', 'was scheduled for 7pm')
    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', old_clock_only,
        '2026-09-18', '17:00', BOUND_HARBOR_CONTEXT)


def test_acronym_bridge_requires_ordered_non_acronym_title_prefix():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Bayside '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Boys Soccer Youth Appreciation Night vs Bayside plays at 5pm on 9/18.'
    )
    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')


def test_acronym_bridge_cannot_borrow_later_team_words_after_its_acronym():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Bayside '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Boys Soccer cheers on GHS Girls Soccer Team vs Bayside at 5pm on 9/18.'
    )
    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')


@pytest.mark.parametrize('body', [
    ('HHS Athletics: Harbor Girls Varsity Soccer Youth Appreciation Night vs '
     'Bayside amended kickoff to 5pm - instead of 7pm. '
     'HHS Girls Soccer Team vs Bayside at 5pm on 9/18.'),
    ('RHS Girls Varsity Soccer Youth Appreciation Night vs Bayside amended '
     'kickoff to 5pm - instead of 7pm. '
     'HHS Girls Soccer Team vs Bayside at 5pm on 9/18.'),
])
def test_acronym_bridge_rejects_acronym_in_or_competing_with_amendment_subject(body):
    from source_backed_amendments import amendment_identity_matches

    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')


def test_acronym_bridge_keeps_immediately_linked_activity_context():
    from source_backed_amendments import amendment_identity_context

    body = (
        'Youth Soccer Families - due to weather tomorrows Harbor Girls Varsity '
        'Soccer Youth Appreciation '
        'Night vs Bayside game has an amended kickoff time of 5pm - not 7pm. '
        'Support HHS Girls Varsity Soccer Team vs FCIAC powerhouse Bayside Tigers '
        'at 5pm on 9/18. Activities start at 4:30pm.'
    )
    context = amendment_identity_context(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00',
        BOUND_HARBOR_CONTEXT)
    assert 'Activities start at 4:30pm.' in context


@pytest.mark.parametrize('body', [
    ('Harbor Girls Varsity Soccer Youth Appreciation Night vs Bayside amended '
     'kickoff to 5pm - instead of 7pm. '
     'HHS Girls Varsity Soccer Team vs Bayside United plays at 5pm on 9/18. '
     'RHS Girls Soccer vs Bayside United plays at 5pm on 9/18.'),
    ('Harbor Girls Varsity Soccer Youth Appreciation Night amended '
     'kickoff to 5pm - instead of 7pm. '
     'HHS Girls Soccer Fall Showcase plays at 5pm on 9/18.'),
])
def test_acronym_bridge_rejects_competing_same_occurrence_contexts(body):
    from source_backed_amendments import amendment_identity_matches

    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')


def test_acronym_bridge_requires_full_amendment_opponent_identity():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs North Bayside '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Varsity Soccer Team vs South Bayside plays at 5pm on 9/18.'
    )
    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')


def test_bound_opponent_cannot_drop_a_leading_geographic_word():
    from source_backed_amendments import amendment_identity_matches

    context = {**BOUND_HARBOR_CONTEXT,
               'opponent_tokens': ['south', 'bayside', 'tigers']}
    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Bayside '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Varsity Soccer Team vs Bayside Tigers plays at 5pm on 9/18.'
    )

    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body,
        '2026-09-18', '17:00', context)


def test_bound_opponent_identity_preserves_word_order():
    from source_backed_amendments import amendment_identity_matches

    context = {**BOUND_HARBOR_CONTEXT,
               'opponent_tokens': ['north', 'bayside']}
    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Bayside North '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Varsity Soccer Team vs North Bayside plays at 5pm on 9/18.'
    )

    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body,
        '2026-09-18', '17:00', context)


def test_short_opponent_requires_one_unambiguous_full_current_bridge():
    from source_backed_amendments import amendment_identity_matches

    context = {**BOUND_HARBOR_CONTEXT,
               'opponent_tokens': ['ridgefield', 'tigers']}
    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Ridgefield '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Varsity Soccer Team vs Ridgefield Tigers plays at 5pm on 9/18. '
        'HHS Girls Varsity Soccer Team vs Ridgefield Rams plays at 5pm on 9/18.'
    )

    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body,
        '2026-09-18', '17:00', context)


def test_short_opponent_without_a_full_current_bridge_is_not_an_alias():
    from source_backed_amendments import amendment_identity_matches

    context = {**BOUND_HARBOR_CONTEXT,
               'opponent_tokens': ['ridgefield', 'tigers']}
    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Ridgefield '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Varsity Soccer Team vs Ridgefield plays at 5pm on 9/18.'
    )

    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body,
        '2026-09-18', '17:00', context)


def test_short_opponent_is_proved_by_exact_full_current_target_bridge():
    from source_backed_amendments import amendment_identity_matches

    context = {**BOUND_HARBOR_CONTEXT,
               'opponent_tokens': ['ridgefield', 'tigers']}
    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs Ridgefield '
        'amended kickoff to 5pm - instead of 7pm. '
        'Support HHS Girls Varsity Soccer Team vs FCIAC powerhouse Ridgefield '
        'Tigers at 5pm on 9/18.'
    )

    assert amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body,
        '2026-09-18', '17:00', context)


def test_acronym_bridge_cannot_borrow_new_clock_from_sibling_clause():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs North Bayside '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Soccer Team vs North Bayside plays at 7pm on 9/18, but RHS '
        'Girls Soccer Team vs North Bayside plays at 5pm on 9/18.'
    )
    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')


def test_unrelated_event_sentence_cannot_carry_activity_detail():
    from source_backed_amendments import amendment_identity_context

    body = (
        'Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm '
        'on 9/22. Springfield players meet outside. Activities start at 4:30pm.'
    )
    context = amendment_identity_context(
        'Riverdale varsity soccer game', body, '2026-09-22', '17:00')
    assert 'Activities start at 4:30pm.' not in context


def test_acronym_bridge_rejects_competing_clause_in_its_own_sentence():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Harbor Girls Varsity Soccer Youth Appreciation Night vs North Bayside '
        'amended kickoff to 5pm - instead of 7pm. '
        'HHS Girls Soccer Team vs North Bayside plays at 5pm on 9/18, but RHS '
        'Girls Soccer Team vs North Bayside plays at 5pm on 9/18.'
    )
    assert not amendment_identity_matches(
        'HHS Girls Soccer Youth Appreciation Night', body, '2026-09-18', '17:00')


def test_named_other_event_cannot_prefix_companion_activity_sentence():
    from source_backed_amendments import amendment_identity_context

    body = (
        'Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm '
        'on 9/22. Springfield activities start at 4:30pm.'
    )
    context = amendment_identity_context(
        'Riverdale varsity soccer game', body, '2026-09-22', '17:00')
    assert 'Springfield activities start at 4:30pm.' not in context


def test_direct_amendment_cannot_borrow_date_from_another_named_event():
    from source_backed_amendments import amendment_identity_matches

    body = (
        'Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. '
        'Springfield football game is on 9/22.'
    )
    assert not amendment_identity_matches(
        'Riverdale varsity soccer game', body, '2026-09-22', '17:00')


@pytest.mark.parametrize('continuation', [
    'Springfield concert is on 9/22.',
    'Springfield game is on 9/22.',
    'See everyone at Springfield football game at 5pm on 9/22.',
])
def test_direct_amendment_rejects_arbitrary_following_date_prose(continuation):
    from source_backed_amendments import amendment_identity_matches

    body = ('Riverdale varsity soccer game amended kickoff to 5pm - instead '
            'of 6pm. ' + continuation)
    assert not amendment_identity_matches(
        'Riverdale varsity soccer game', body, '2026-09-22', '17:00')


@pytest.mark.parametrize('body', [
    ('Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. '
     'Tuesday September 22.'),
    ('Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. '
     'See everyone at 5pm at Harbor Field on 9/22.'),
])
def test_direct_amendment_keeps_its_own_immediate_day_context(body):
    from source_backed_amendments import amendment_identity_matches

    assert amendment_identity_matches(
        'Riverdale varsity soccer game', body, '2026-09-22', '17:00')
