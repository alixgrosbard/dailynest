"""Durable dismiss ("dismiss the recurring thing"): a re-worded weekly re-send
of a dismissed item stays dismissed, matched by its verb/date-stripped topic
core. Real cases from Alix's 2026-05-30 data."""
import uuid

from canonical_assembly import matches_dismissed_topic, _topic_core


def test_reworded_survey_matches_dismissed():
    # dismissed "Complete P+T Social Venues and Recommendations Survey";
    # reappears "Submit P+T Social Venues recommendations in survey" -> same core
    dismissed = ['Complete P+T Social Venues and Recommendations Survey']
    assert matches_dismissed_topic(
        'Submit P+T Social Venues recommendations in survey', dismissed)


def test_deadline_year_drift_still_matches():
    # the year/date drifts across weekly re-sends; stripped from the core
    dismissed = ['Submit Student Transportation Form for 2026-27']
    assert matches_dismissed_topic(
        'Submit Student Transportation Form for 2026-2027', dismissed)


def test_pizza_lunch_does_not_match_pizza_party():
    # the discriminator noun differs -> different core -> NOT suppressed
    assert not matches_dismissed_topic('Pizza Party', ['Pizza Lunch'])


def test_distinct_topic_not_suppressed():
    dismissed = ['Complete P+T Social Venues and Recommendations Survey']
    assert not matches_dismissed_topic('Submit Student Transportation Form', dismissed)


def test_one_word_core_never_blanket_suppresses():
    # a 1-token core ('Assembly') must not suppress every 'Assembly'
    assert not matches_dismissed_topic('Closing Assembly today', ['Assembly'])
    assert not matches_dismissed_topic('Assembly', ['Assembly'])


def test_topic_core_strips_verb_and_year():
    assert _topic_core('Complete P+T Survey for 2026-27') == _topic_core(
        'Submit P+T Survey')


def test_get_dismissed_titles_pulls_both_tables(temp_db):
    uid = temp_db.create_user('dt@x.com', 'g-dt', 'DT')
    eid = str(uuid.uuid4())
    iid = str(uuid.uuid4())
    temp_db.add_pending_event(eid, 'Transportation Deadline (2026-27)',
                              '2026-06-05', user_id=uid, child_name='Family')
    temp_db.add_action_item(item_id=iid, task='Complete P+T Survey',
                            user_id=uid, deadline='2026-06-05',
                            source_email_id='e-dt')
    temp_db.dismiss_event(uid, eid)
    temp_db.dismiss_action_item(uid, iid)
    titles = temp_db.get_dismissed_titles(uid)
    assert 'Transportation Deadline (2026-27)' in titles
    assert 'Complete P+T Survey' in titles
