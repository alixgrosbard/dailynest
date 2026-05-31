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


def test_verb_drift_same_core_matches():
    # verb is the only drift -> same core -> matches (the survey case generalized)
    assert matches_dismissed_topic('Submit Field Trip Permission Slip',
                                   ['Complete Field Trip Permission Slip'])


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


def test_topic_core_strips_leading_verb_only():
    assert _topic_core('Complete P+T Survey') == _topic_core('Submit P+T Survey')
    # a mid-title verb is content, NOT stripped
    assert _topic_core('Book Review Club') != _topic_core('Book Club')


# --- regression guards: a SERIES differing only by a number must NOT collapse
#     (over-suppression review 2026-05-30) ---

def test_camp_week_series_not_collapsed():
    assert not matches_dismissed_topic(
        'Complete Camp Week 2 Registration',
        ['Complete Camp Week 1 Registration'])


def test_conference_slot_series_not_collapsed():
    assert not matches_dismissed_topic(
        'Parent Conference Slot 2', ['Parent Conference Slot 1'])


def test_grade_field_trip_not_collapsed():
    # 'grade' is stripped by normalize, but the grade NUMBER must keep them apart
    assert not matches_dismissed_topic('Grade 5 Field Trip', ['Grade 3 Field Trip'])


def test_uniform_size_not_collapsed():
    assert not matches_dismissed_topic('Order Uniform Size 10',
                                       ['Order Uniform Size 6'])


def test_sign_up_vs_sign_in_not_collapsed():
    assert not matches_dismissed_topic('Field Day Sign Up', ['Field Day Sign In'])


# --- widened leading-verb set (2026-05-30): the parser drifts to alternate
#     command verbs on weekly re-sends; these must still match the same
#     dismissed thing, WITHOUT widening over-suppression ---

def test_reworded_survey_respond_verb_matches():
    assert matches_dismissed_topic(
        'Respond to P+T Social Venues and Recommendations Survey',
        ['Complete P+T Social Venues and Recommendations Survey'])


def test_reworded_survey_take_verb_matches():
    assert matches_dismissed_topic(
        'Take the P+T Social Venues and Recommendations Survey',
        ['Complete P+T Social Venues and Recommendations Survey'])


def test_give_verb_drift_matches_same_thing():
    # "Provide photos for the teacher gift" vs "Share photos for teacher gift"
    assert matches_dismissed_topic(
        'Share photos for teacher gift card',
        ['Provide photos for teacher gift card'])


# --- over-suppression guards for the widened verbs: a SHORT dismissed core must
#     not hide a genuinely LONGER distinct ask (equality, never subset) ---

def test_field_trip_short_dismiss_does_not_hide_permission_slip():
    assert not matches_dismissed_topic('Submit Field Trip Permission Slip',
                                       ['Field Trip'])


def test_book_fair_short_dismiss_does_not_hide_volunteer_signup():
    assert not matches_dismissed_topic('Book Fair Volunteer Signup',
                                       ['Book Fair'])


def test_picture_day_short_dismiss_does_not_hide_order_form():
    assert not matches_dismissed_topic('Picture Day Order Form',
                                       ['Picture Day'])


def test_take_home_folder_does_not_collapse_distinct_takes():
    # 'take' is now a leading verb, but two distinct asks stay split
    assert not matches_dismissed_topic('Take home reading log',
                                       ['Take home art project'])


def test_widened_verbs_keep_series_split():
    # number discriminator still wins even with a new leading verb
    assert not matches_dismissed_topic('Take Camp Week 2 Survey',
                                       ['Complete Camp Week 1 Survey'])


def test_check_out_vs_check_in_still_split():
    # directional particle protection preserved — 'out' was NOT added to the
    # stop set, so 'check out' and 'check in' must not collapse
    assert not matches_dismissed_topic('Check out library books',
                                       ['Check in library books'])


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
