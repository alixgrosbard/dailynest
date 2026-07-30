"""The PHASE-IN SPECIMEN — a real founder email, reconstructed for tests.

Source: the founder's own Pre-K transition email (school sender, 2026-07-16,
subject "Pre-K Group A Transition 2026 Schedule"). The body is BCC'd to
families, never names the kid, states "Your child is in *GROUP A.*", and the
day-by-day schedule arrived as a PDF whose text reached the parser appended
under gmail_client's '--- PDF ATTACHMENT TEXT ---' marker.

ANONYMIZED + RECONSTRUCTED: staff names/addresses are invented and the PDF
section below is a plausible reconstruction rebuilt FROM the 14 items
production actually extracted on 2026-07-16 — it is not the real PDF bytes.
The extraction rows in MODEL_RESPONSE mirror those 14 production items
one-for-one (titles, dates, times, kinds).

Production did WELL on this email (14 items, right kid, times, the group
assignment applied, the holiday closure caught). The three pinned defects:
  1. "Pre-K Transition – Lunch for Group B only" emitted for a GROUP A family
  2. Sep 10 / 11 / 15 each carry TWO rows (group-specific + generic)
  3. september_class_audit tagged phase_in but scored measurable=0

Dates are September 2026 (weekday-correct); like the closure-routing tests,
they must be moved forward when the suite's real clock passes them (the
parser's past-date filter runs on the real clock).
"""

PDF_MARKER = '--- PDF ATTACHMENT TEXT ---'

_PLAINTEXT_BODY = """Dear Pre-Kindergarten Families,

The school year is fast approaching and we are so excited to welcome our \
Pre-Kindergarten students! Attached to this e-mail is the transition \
schedule and group assignment for your Pre-Kindergarten student, as well as \
a guide on how to prepare for the first weeks of school.

Your child is in *GROUP A.*

In August we will contact you with other important information about the \
start of school. If you have any questions over the summer, please contact \
Bella Price (bprice@rivertonschool.org) or Maya Crane \
(mcrane@rivertonschool.org) during summer office hours.

Warmly,
The Pre-K Team
"""

# Reconstructed from the 14 extracted rows — see module docstring.
_PDF_TEXT = """Pre-K 2026-2027 Transition Schedule

Wednesday, September 9: Pre-K Orientation for Parents

Thursday, September 10: Groups A & B — shortened day, no lunch
  Group A: 8:45-10:00am / Group B: 10:30-11:45am

Friday, September 11: Groups A & B — shortened day, no lunch
  Group A: 10:30-11:45am / Group B: 8:45-10:00am

Monday, September 14: Whole Group, 8:45-11:00am

Tuesday, September 15: Group A 8:45am-12:00pm, Group B 8:45am-1:00pm.
  Lunch for Group B only.

Wednesday, September 16: Group A 8:45am-1:00pm (lunch day),
  Group B 8:45am-12:00pm

Thursday, September 17: Whole Group 8:45am-1:00pm, lunch for all

Friday, September 18: Whole Group 8:45am-1:00pm. Lunch for everyone.

Monday, September 21: School Closed — Yom Kippur

Tuesday, September 22: Regular Schedule Begins, 8:45am-2:50pm
"""

SPECIMEN_EMAIL = {
    'id': 'phasein-specimen-1',
    'threadId': 'thread-phasein-1',
    'sender': 'Pre-K Team <prek-office@rivertonschool.org>',
    'subject': 'Pre-K Group A Transition 2026 Schedule',
    'body': _PLAINTEXT_BODY + '\n\n' + PDF_MARKER + '\n\n' + _PDF_TEXT,
    'date': 'Thu, 16 Jul 2026 10:00:00 -0400',
}

# What production's parse pass emitted for this email on 2026-07-16 —
# 13 events + 1 action, one-for-one with the specimen's stored rows.
# Order follows the PDF grid (ascending dates), the order the model reads.
MODEL_RESPONSE = {
    'events': [
        {'title': 'Pre-K Orientation for Parents',
         'date': '2026-09-09', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition — Group A (8:45–10:00am)',
         'date': '2026-09-10 08:45', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition – Group A & B (shortened day, no lunch)',
         'date': '2026-09-10', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition — Group A (10:30–11:45am)',
         'date': '2026-09-11 10:30', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition – Group A & B (shortened day, no lunch)',
         'date': '2026-09-11', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition — Whole Group (8:45–11:00am)',
         'date': '2026-09-14 08:45', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition — Group A (8:45–12:00pm)',
         'date': '2026-09-15 08:45', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition – Lunch for Group B only',
         'date': '2026-09-15', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition — Group A (8:45am–1:00pm, lunch day)',
         'date': '2026-09-16 08:45', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition — Whole Group (8:45am–1:00pm, lunch for all)',
         'date': '2026-09-17 08:45', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Transition – Lunch for everyone',
         'date': '2026-09-18', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'School closed — Yom Kippur',
         'date': '2026-09-21', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
        {'title': 'Pre-K Regular Schedule Begins (8:45am–2:50pm)',
         'date': '2026-09-22 08:45', 'child': 'Lucie',
         'activity_type': 'school', 'source_email_num': 1},
    ],
    'action_items': [
        {'task': 'Contact Bella Price or Maya Crane with questions '
                 '(summer office hours)',
         'deadline': None, 'child': 'Lucie', 'item_type': 'other',
         'source_email_num': 1},
    ],
    'schedule_changes': [],
    'items_to_bring': [],
}

# The demand-pass fixture for this email: family group + the day grid AS THE
# PDF STATES IT (one row per date+cohort cell). This is what the extended
# _DEMAND_SYSTEM schema asks the audit AI to return; pinned here so the
# deterministic grid scorer is testable offline.
SPECIMEN_DEMANDS = {
    'teacher_names': [],
    'kid_named_in_body': False,
    'family_group': 'A',
    'phase_in_dates': ['2026-09-09', '2026-09-10', '2026-09-11', '2026-09-14',
                       '2026-09-15', '2026-09-16', '2026-09-17', '2026-09-18',
                       '2026-09-22'],
    'phase_in_grid': [
        {'date': '2026-09-09', 'groups': ['all'], 'start_time': None,
         'end_time': None, 'note': 'orientation for parents'},
        {'date': '2026-09-10', 'groups': ['A'], 'start_time': '8:45am',
         'end_time': '10:00am', 'note': 'shortened day, no lunch'},
        {'date': '2026-09-10', 'groups': ['B'], 'start_time': '10:30am',
         'end_time': '11:45am', 'note': 'shortened day, no lunch'},
        {'date': '2026-09-11', 'groups': ['A'], 'start_time': '10:30am',
         'end_time': '11:45am', 'note': 'shortened day, no lunch'},
        {'date': '2026-09-11', 'groups': ['B'], 'start_time': '8:45am',
         'end_time': '10:00am', 'note': 'shortened day, no lunch'},
        {'date': '2026-09-14', 'groups': ['all'], 'start_time': '8:45am',
         'end_time': '11:00am', 'note': None},
        {'date': '2026-09-15', 'groups': ['A'], 'start_time': '8:45am',
         'end_time': '12:00pm', 'note': 'no lunch'},
        {'date': '2026-09-15', 'groups': ['B'], 'start_time': '8:45am',
         'end_time': '1:00pm', 'note': 'lunch for Group B only'},
        {'date': '2026-09-16', 'groups': ['A'], 'start_time': '8:45am',
         'end_time': '1:00pm', 'note': 'lunch day'},
        {'date': '2026-09-16', 'groups': ['B'], 'start_time': '8:45am',
         'end_time': '12:00pm', 'note': None},
        {'date': '2026-09-17', 'groups': ['all'], 'start_time': '8:45am',
         'end_time': '1:00pm', 'note': 'lunch for all'},
        {'date': '2026-09-18', 'groups': ['all'], 'start_time': '8:45am',
         'end_time': '1:00pm', 'note': 'lunch for everyone'},
        {'date': '2026-09-22', 'groups': ['all'], 'start_time': '8:45am',
         'end_time': '2:50pm', 'note': 'regular schedule begins'},
    ],
    'closure_dates': ['2026-09-21'],
    'signup_deadline': None,
    'season_start_date': None,
    'recurring_slot': None,
    'first_session_date': '2026-09-09',
}

# The dates a GROUP A family attends, per the grid above.
FAMILY_GRID_DATES = ['2026-09-09', '2026-09-10', '2026-09-11', '2026-09-14',
                     '2026-09-15', '2026-09-16', '2026-09-17', '2026-09-18',
                     '2026-09-22']
