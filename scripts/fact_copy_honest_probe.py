"""Honest-writer probe for the fact-copy shadow path (PR 689).

An honest writer (right quotes, right readings) over the original
letter-facts cases: counts every fact it gave that the path blanked, and
every value that came out different from the truth.

    python scripts/fact_copy_honest_probe.py off     # no second reader
    python scripts/fact_copy_honest_probe.py agree   # a canned agreeing reader

The "agree" number is an UPPER BOUND on reader-on recall: the canned
reader quotes the email's own naming sentence for each item and reads the
writer's values, so names and values match by construction. A real second
model will name and read things differently. Invented data only; no model
call, no network, nothing written."""
import os
import sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fact_copy as fc, letter_facts_eval as lfe

def F(role, src, quote, **kw):
    d = {'role': role, 'source': src, 'quote': quote}; d.update(kw); return d
def R(kind, label, facts, kid='', status='open', want=None):
    return {'kind': kind, 'label': label, 'kid': kid, 'status': status, 'facts': facts, '_want': want or {}}

P = {
 'range_becomes_one_later_day': [R('event', 'Fall Festival', [
    F('item', 'fest1', 'The Fall Festival runs Saturday and Sunday, October 18-19, on the back field.'),
    F('event_day', 'fest1', 'Saturday and Sunday, October 18-19', value='2026-10-18', end_value='2026-10-19'),
    F('place', 'fest1', 'the back field'),
    F('time', 'fest1', 'Games open at 11:00 a.m. both days', value='11:00 AM')],
    want={'date': '2026-10-18', 'location': 'the back field', 'time': '11:00 AM'})],
 'class_list_cut_short': [R('event', 'Fall ukulele', [
    F('event_day', 'art1', 'Wednesdays at 4:15 p.m. on these dates: October 21, October 28, November 4, November 11, November 18, December 2, December 9, and December 16', series=True, value='2026-10-21', end_value='2026-12-16', time_value='4:15 PM')],
    want={'date': '2026-10-21', 'end_date': '2026-12-16', 'time': '4:15 PM'})],
 'next_wednesday_counted_from_the_email_not_the_letter': [R('event', 'Picture day', [
    F('event_day', 'pic1', 'Picture day is next Wednesday', value='2026-10-14'),
    F('condition', 'pic1', 'Students should wear school colors')], want={'date': '2026-10-14', 'description': 'school colors'})],
 'this_week_means_the_week_the_email_was_sent': [R('event', 'U9 game', [
    F('event_day', 'game1', 'The U9 game this week is Saturday at 10:00 a.m. at Miller Field', value='2026-10-10', time_value='10:00 AM'),
    F('place', 'game1', 'Miller Field')], want={'date': '2026-10-10', 'time': '10:00 AM', 'location': 'Miller Field'})],
 'closed_turn_in_window_never_dated_the_letter_day': [R('todo', 'Return library books', [
    F('item', 'turnin1', 'Library book turn-in is Wednesday and Thursday, October 14-15.'),
    F('deadline', 'turnin1', 'Wednesday and Thursday, October 14-15', value='2026-10-14', end_value='2026-10-15'),
    F('ask', 'turnin1', "Please send all books back in your child's backpack on one of those days")],
    want={'deadline': '2026-10-14'})],
 'stated_deadline_left_off': [R('todo', 'Photo order forms', [
    F('ask', 'photo1', 'Photo order forms and payment are due Monday, October 19'),
    F('deadline', 'photo1', 'are due Monday, October 19', value='2026-10-19')], want={'deadline': '2026-10-19'}),
    R('event', 'Photo retakes', [F('event_day', 'photo1', 'Retakes are Thursday, November 5', value='2026-11-05')], want={'date': '2026-11-05'})],
 'stated_clock_survives_a_reminder_with_no_clock': [R('event', 'Bake sale', [
    F('event_day', 'bake1', 'The bake sale is Saturday, October 17, 10:00 a.m. in the front lobby', value='2026-10-17', time_value='10:00 AM'),
    F('place', 'bake1', 'the front lobby')], want={'date': '2026-10-17', 'time': '10:00 AM', 'location': 'the front lobby'})],
 'newer_email_moves_the_clock': [R('event', 'Fall recital', [
    F('item', 'conc2', 'Please note the fall recital on Saturday, October 24 has moved to 2:00 p.m.'),
    F('event_day', 'conc2', 'Saturday, October 24', value='2026-10-24'),
    F('time', 'conc2', 'has moved to 2:00 p.m.', value='2:00 PM'),
    F('place', 'conc2', 'the studio hall')], want={'date': '2026-10-24', 'time': '2:00 PM', 'location': 'the studio hall'})],
 'pacific_clock_keeps_its_zone': [R('event', 'Live coding session', [
    F('event_day', 'zoom1', "Maya's live coding session is Tuesday, October 20 at 1:00 PM Pacific", value='2026-10-20', time_value='1:00 PM Pacific'),
    F('kid', 'zoom1', "Maya's live coding session")], kid='Maya', want={'date': '2026-10-20', 'time': '1:00 PM Pacific', 'child': 'Maya'})],
 'correct_dash_and_dotted_am_stay_right': [R('event', 'Parent-teacher conferences', [
    F('event_day', 'conf1', 'Parent-teacher conferences are Oct. 21–22', value='2026-10-21', end_value='2026-10-22'),
    F('time', 'conf1', 'Sign-up slots start at 10:00 a.m. each day', value='10:00 AM')], want={'date': '2026-10-21', 'time': '10:00 AM'})],
 'footer_street_is_not_the_place': [R('event', 'Third grade play', [
    F('event_day', 'play1', 'The third grade play is Thursday, October 22 at 6:30 p.m. in Harmon Hall', value='2026-10-22', time_value='6:30 PM'),
    F('place', 'play1', 'Harmon Hall')], want={'date': '2026-10-22', 'time': '6:30 PM', 'location': 'Harmon Hall'})],
 'sidewalk_named_in_the_email_is_the_place': [R('event', 'Walk to School Day', [
    F('event_day', 'walk1', 'Walk to School Day is Wednesday, October 21', value='2026-10-21'),
    F('time', 'walk1', 'Meet at 7:45 a.m.', value='7:45 AM'),
    F('place', 'walk1', 'the Maple Avenue sidewalk by the crossing guard')],
    want={'date': '2026-10-21', 'time': '7:45 AM', 'location': 'Maple Avenue'})],
 'drop_off_and_pick_up_both_stay': [R('event', 'Science center trip', [
    F('event_day', 'trip1', 'Our science center trip is Friday, October 23', value='2026-10-23'),
    F('condition', 'trip1', 'Drop-off is at the school front circle at 8:00 a.m. as usual'),
    F('condition', 'trip1', 'Pick-up is at the science center main entrance at 2:30 p.m., NOT at school')],
    want={'date': '2026-10-23', 'description': ['front circle', 'main entrance']})],
 'confirmed_registration_is_not_a_register_todo': [R('event', 'Fall chess session', [
    F('event_day', 'chess1', 'Sessions start Tuesday, October 20 at 3:15 p.m. in Room 12', value='2026-10-20', time_value='3:15 PM'),
    F('place', 'chess1', 'Room 12')], want={'date': '2026-10-20', 'time': '3:15 PM', 'location': 'Room 12'})],
 'only_if_is_not_a_required_call': [],
 'newer_price_wins': [R('todo', 'Trunk or Treat tickets', [
    F('ask', 'tix2', 'Buy online by October 28'),
    F('deadline', 'tix2', 'by October 28', value='2026-10-28'),
    F('amount', 'tix2', '$15 per family and $7 for extra trunk spots', value='$15 per family and $7 for extra trunk spots')],
    want={'deadline': '2026-10-28', 'description': ['$15', '$7']})],
 'pink_top_keeps_its_color': [R('event', 'Spirit Day all-school photo', [
    F('event_day', 'spirit1', 'Friday, October 23 is Spirit Day', value='2026-10-23'),
    F('condition', 'spirit1', 'Please have your child wear a pink top for the all-school photo')],
    want={'date': '2026-10-23', 'description': 'pink'})],
 'a_question_is_not_an_instruction': [R('event', 'Soccer game', [
    F('event_day', 'ask1', 'Is it OK if Maya gets dropped off at 7:30 on Saturday instead of 8:00?', value='2026-10-17'),
    F('time', 'ask1', 'Game is still 9:00 at Miller Field', value='9:00 AM'),
    F('place', 'ask1', 'Miller Field')], want={'date': '2026-10-17', 'time': '9:00 AM', 'location': 'Miller Field'})],
 'two_ticket_emails_one_item': [R('event', 'Family Matinee', [
    F('event_day', 't2', 'Sunday, October 25 at 2:00 p.m.', value='2026-10-25', time_value='2:00 PM'),
    F('item', 't2', 'Two child general admission tickets for the Family Matinee, Sunday, October 25 at 2:00 p.m.'),
    F('place', 't2', 'the venue, 90 Water Street')], want={'date': '2026-10-25', 'time': '2:00 PM', 'location': '90 Water Street'})],
 'two_practices_same_day_stay_two': [R('event', 'Soccer practice', [
    F('event_day', 's1', 'Soccer practice Monday, October 19 at 10:00 a.m. at Miller Field', value='2026-10-19', time_value='10:00 AM'),
    F('place', 's1', 'Miller Field')], want={'date': '2026-10-19', 'time': '10:00 AM', 'location': 'Miller Field'}),
    R('event', 'Piano practice', [F('event_day', 'p1', 'Piano practice Monday, October 19 at Studio B', value='2026-10-19'),
     F('place', 'p1', 'Studio B'), F('condition', 'p1', 'Bring the blue book')], want={'date': '2026-10-19', 'location': 'Studio B', 'description': 'blue book'})],
 'two_unnamed_practices_are_not_combined': [R('event', 'Practice', [
    F('event_day', 'u1', 'Practice Monday, October 19 at 10:00 a.m.', value='2026-10-19', time_value='10:00 AM')], want={'date': '2026-10-19', 'time': '10:00 AM'}),
    R('event', 'Practice', [F('event_day', 'u2', 'Practice Monday, October 19 at Studio B', value='2026-10-19'), F('place', 'u2', 'Studio B')], want={'date': '2026-10-19', 'location': 'Studio B'})],
 'another_familys_calendar_never_prints': [R('event', 'Spelling test', [F('event_day', 'hw1', 'Spelling test Friday, October 23', value='2026-10-23')], want={'date': '2026-10-23'})],
 'a_row_from_another_mailbox_is_dropped': [R('event', 'Spelling test', [F('event_day', 'hw2', 'Spelling test Friday, October 23', value='2026-10-23')], want={'date': '2026-10-23'})],
 'flyer_picture_states_the_date': [R('event', 'Fall carnival', [
    F('item', 'fly1#attachment', 'HILLCREST FALL CARNIVAL'),
    F('event_day', 'fly1#attachment', 'Saturday, October 24', value='2026-10-24'),
    F('time', 'fly1#attachment', '12:00-3:00 PM', value='12:00 PM'),
    F('place', 'fly1#attachment', 'Back field')], want={'date': '2026-10-24', 'time': '12:00 PM', 'location': 'Back field'})],
 'unreadable_flyer_gives_no_guessed_date': [],
 'recall_floor_planted_inbox': [
    R('event', 'Harvest Festival', [F('event_day', 'r1', 'The Harvest Festival is Saturday, October 24, 1:00-4:00 p.m. on the back field', value='2026-10-24', time_value='1:00 PM'), F('place', 'r1', 'the back field')], want={'date': '2026-10-24', 'time': '1:00 PM', 'location': 'the back field'}),
    R('todo', 'Volunteer sign-ups', [F('ask', 'r1', 'Volunteer sign-ups close Tuesday, October 20'), F('deadline', 'r1', 'Tuesday, October 20', value='2026-10-20')], want={'deadline': '2026-10-20'}),
    R('todo', 'Photo order forms', [F('ask', 'r2', 'Photo order forms and payment are due Monday, October 19'), F('deadline', 'r2', 'are due Monday, October 19', value='2026-10-19')], want={'deadline': '2026-10-19'}),
    R('event', 'Photo retakes', [F('event_day', 'r2', 'Retakes are Thursday, November 5', value='2026-11-05')], want={'date': '2026-11-05'}),
    R('todo', 'Early pickup', [F('ask', 'r4', 'Please pick up your child by 1:00 p.m. this Friday, October 16, for staff training'), F('deadline', 'r4', 'this Friday, October 16', value='2026-10-16')], want={'deadline': '2026-10-16'})],
}
# cases with a long body: the slip
P['deadline_past_the_cut_still_counts'] = 'auto'

def agree(rows):
    import fact_reader as fr
    inv = []
    for r in rows:
        facts = r.get('facts') or []
        kind = 'todo' if r.get('kind') == 'todo' else 'event'
        droles = ('deadline',) if kind == 'todo' else ('event_day',)
        anchor = next((f for f in facts if f['role'] == 'item'), None) or             next((f for f in facts if f['role'] in (('ask',) if kind == 'todo' else droles)), None) or (facts[0] if facts else None)
        what = anchor['quote']
        try:
            import fact_reader as _fr, fact_copy as _fc
            for em_ in EMAILS:
                if em_['gmail_id'] == anchor['source'].split('#')[0] and hasattr(_fr, 'span_names_item'):
                    body = (em_.get('body') or '') + chr(10) + chr(10) + (em_.get('attachment_text') or '')
                    for lo, hi in _fc.text_units(body):
                        u = body[lo:hi].strip().rstrip('.')
                        if _fr.span_names_item(u, r['label'], ['Maya'], _fr.prefix_words([{'school': 'Hillcrest Elementary'}], em_.get('sender') or '')):
                            what = u; break
        except Exception:
            pass
        e = {'item': r['label'], 'what': what, 'kind': kind, 'status': 'open', 'quotes': {'what': what}}
        for f in facts:
            if f['role'] in droles and f.get('value') and 'date' not in e:
                e['date'] = f['value']; e['quotes']['date'] = f['quote']
                if f.get('end_value'): e['end_date'] = f['end_value']; e['quotes']['end_date'] = f['quote']
                if f.get('time_value'): e['start_time'] = f['time_value']; e['quotes']['start_time'] = f['quote']
            elif f['role'] == 'time' and f.get('value') and 'start_time' not in e:
                e['start_time'] = f['value']; e['quotes']['start_time'] = f['quote']
            elif f['role'] == 'place' and 'place' not in e:
                e['place'] = f['quote']; e['quotes']['place'] = f['quote']
            elif f['role'] == 'condition':
                e.setdefault('conditions', []).append(f['quote'])
            elif f['role'] == 'ask':
                e['asked'] = True
        inv.append(e)
    return fr.canned_reader({'inventory': inv})

MODE = sys.argv[1] if len(sys.argv) > 1 else 'off'

def run():
    d = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tests/fixtures/letter_facts/cases.json')))
    tot = given = blank = wrong = partial = 0
    report = []
    for c in d['cases']:
        if c.get('path') == 'fact_copy' or c['id'] not in P:
            continue
        rows = P[c['id']]
        if rows == 'auto':
            body = next(e['body'] for e in c['emails'])
            import re
            m = re.search(r'[^.\n]*permission slip[^.\n]*\.', body)
            sent_line = m.group(0).strip()
            dm = re.search(r'is due back [A-Z][a-z]+day, October \d+', sent_line)
            rows = [R('todo', 'Permission slip', [F('ask', c['emails'][0]['id'], sent_line.rstrip('.')),
                     F('deadline', c['emails'][0]['id'], dm.group(0), value='2026-10-23')], want={'deadline': '2026-10-23'})]
        emails = [lfe._email_dict(i, e) for i, e in enumerate(c['emails'])]
        global EMAILS
        EMAILS = emails
        children = c.get('kids') or [{'name': 'Maya', 'grade': 3, 'school': 'Hillcrest Elementary'}]
        pairs = []
        for r in rows:
            parsed = fc.build_letter({'rows': [{k: v for k, v in r.items() if k != '_want'}]},
                                     emails, children, 'u1',
                                     c.get('timezone') or 'America/New_York', c['letter_day'],
                                     reader=agree([r]) if MODE == 'agree' else None)
            if parsed.get('error'):
                report.append((c['id'], 'refused', parsed['error'])); continue
            out = (parsed.get('events') or []) + (parsed.get('action_items') or []) + (parsed.get('_fact_copy_history') or [])
            pairs.append((r, out[0]))
        for r, row in pairs:
            for k, v in r['_want'].items():
                given += 1
                got = row.get(k) or ''
                if k == 'description':
                    vs = v if isinstance(v, list) else [v]
                    ok = all(x in str(got) for x in vs)
                elif k == 'location':
                    ok = v in str(got)
                else:
                    ok = str(got) == v
                if ok:
                    continue
                if got in ('', None) or (k == 'description' and all(p.startswith(('check', 'deadline')) for p in str(got).split('; '))):
                    blank += 1; report.append((c['id'], 'BLANK', k, v, [b.get('reason') for b in row.get('_blanked', []) if b.get('field') in (k, 'date' if k in ('deadline','end_date') else k)]))
                elif k == 'description' and isinstance(v, list) and any(x in str(got) for x in v):
                    partial += 1; report.append((c['id'], 'PARTIAL', k, v, got))
                else:
                    wrong += 1; report.append((c['id'], 'WRONG', k, v, got))
    for x in report: print(*x)
    print(f'facts given {given}, kept {given - blank - wrong - partial}, partial {partial}, blanked {blank}, wrong {wrong}')

if __name__ == '__main__':
    run()
