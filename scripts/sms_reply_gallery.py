"""
Render EVERY inbound-SMS reply shape at once, from realistic parser output.

Why this exists (2026-07-27): one reply sentence took three founder
round-trips to get right, because each screenshot showed a single instance.
I patched that instance, shipped, and the next flaw only appeared when she
texted again. The outbound side already had the cure — /admin/sms/
moment-backtest replays 30 days at once and surfaced three defect classes in
one read. Inbound replies had no equivalent, so the copy space was only ever
reviewed one text at a time.

Run this before shipping ANY reply-copy change:

    python scripts/sms_reply_gallery.py

It calls the real reply builders (no network, no DB, no model) and prints
every shape side by side, so a bad sentence is obvious in one screen instead
of one text message.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sms_inbound as S


def _p(**kw):
    base = {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': []}
    base.update(kw)
    return base


# (label, parsed payload) — realistic parser output, including the messy
# shapes real extraction produces (trailing day words, scaffolding phrases,
# times in two different carriers, cross-bucket restatements).
CASES = [
    ("single dated to-do",
     _p(action_items=[{'task': 'Sign the permission slip',
                       'deadline': '2026-07-30'}])),
    ("single undated to-do",
     _p(action_items=[{'task': 'Call the school office', 'deadline': ''}])),
    ("event with a time inside the date field",
     _p(events=[{'title': 'Back to School Night',
                 'date': '2026-09-03 18:30'}])),
    ("event on the hour",
     _p(events=[{'title': 'Fall concert', 'date': '2026-09-03 19:00'}])),
    ("schedule change with new_time + trailing day word",
     _p(schedule_changes=[{
         'change': 'Soccer practice moved from usual day to Thursday',
         'date': '2026-07-30', 'new_time': '17:30'}])),
    ("schedule change, no time",
     _p(schedule_changes=[{'change': 'Early dismissal Friday',
                           'date': '2026-07-31'}])),
    ("two items, distinct days (the bake-sale note)",
     _p(action_items=[
         {'task': 'Bring cupcakes for Ethical Culture bake sale',
          'deadline': '2026-07-27'},
         {'task': 'Bring brownies for Ethical Culture bake sale',
          'deadline': '2026-07-28'}])),
    ("five theme days (spirit week flyer)",
     _p(events=[{'title': 'Pajama Day', 'date': '2026-09-14'},
                {'title': 'Crazy Hair Day', 'date': '2026-09-15'},
                {'title': 'Jersey Day', 'date': '2026-09-16'},
                {'title': 'Twin Day', 'date': '2026-09-17'},
                {'title': 'School Colors Day', 'date': '2026-09-18'}])),
    ("long title that must truncate",
     _p(action_items=[{
         'task': "Complete Jack's Magnus Health records for ECFS "
                 "(Vital Health Record, Prescription Medication Form, "
                 "Inhaler Prescription Form, Consent to Treatment)",
         'deadline': '2026-08-03'}])),
    ("title whose day word is its NAME (must not be stripped)",
     _p(events=[{'title': 'Sunday School registration',
                 'date': '2026-09-06'}])),
    ("relative day word in the title",
     _p(action_items=[{'task': 'Return library books tomorrow',
                       'deadline': '2026-07-28'}])),
    ("mixed: dated + undated",
     _p(events=[{'title': 'Field trip', 'date': '2026-08-14'}],
        action_items=[{'task': 'Buy a red folder', 'deadline': ''}])),
]

# Payloads that exercise the COLLAPSE rules (what the parser over-produces).
COLLAPSE_CASES = [
    ("event + its own schedule change (one real thing)",
     _p(events=[{'title': 'Soccer Practice, Riverside Field 4',
                 'date': '2026-07-30'}],
        schedule_changes=[{
            'change': 'Soccer practice moved from usual day to Thursday',
            'date': '2026-07-30', 'new_time': '17:30'}],
        action_items=[{'task': 'Get shin guards ready for soccer',
                       'deadline': '2026-07-30'}])),
    ("action_item restated as items_to_bring",
     _p(action_items=[
         {'task': 'Bring cupcakes for the bake sale', 'deadline': '2026-07-27'}],
        items_to_bring=[{'item': 'Cupcakes', 'deadline': '2026-07-27'}])),
]


def _rule(title):
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")


def main():
    _rule('COMMITTED replies  ("Got it. Added: ...")')
    for label, parsed in CASES:
        body = S._added_reply(parsed, 'America/New_York')
        print(f"\n  {label}\n    {body}\n    [{len(body)} chars]")
        for flag, msg in _lint(body):
            print(f"    {flag} {msg}")

    _rule('COLLAPSE: what the parser over-produces vs what we say')
    for label, parsed in COLLAPSE_CASES:
        before = S._count_items(parsed)
        dropped = S._collapse_cross_bucket_dupes(parsed)
        body = S._added_reply(parsed, 'America/New_York')
        print(f"\n  {label}\n    parser gave {before}, collapsed {dropped}, "
              f"we say {S._count_items(parsed)}\n    {body}")
        for flag, msg in _lint(body):
            print(f"    {flag} {msg}")

    _rule('ASKS (nothing committed yet)')
    asks = [
        ('date unknown', S.REPLY_DATE_ASK.format(title='Bring cupcakes')),
        ('date guessed', S.REPLY_DATE_GUESS.format(title='Dinner with Sara',
                                                   guess='Tue Jul 28')),
        ('multi-item proposal', S.REPLY_MULTI_GUESS.format(
            n=2, listing='Bring cupcakes Mon Jul 27, '
                         'Bring brownies Tue Jul 28')),
        ('not kid-related', S.REPLY_NOT_KID),
        ('not kid-related, dateless', S.REPLY_NOT_KID_DATELESS),
        ('nothing found', S.REPLY_NOTHING_FOUND),
        ('already have it', S.REPLY_ALREADY),
        ('yes, nothing pending', S.REPLY_YES_NOTHING),
        ('question deferred', S.REPLY_QUESTION),
        ('audio', S.REPLY_AUDIO),
        ('too many media', S.REPLY_TOO_MANY_MEDIA),
        ('rate limited', S.REPLY_RATE_LIMITED),
    ]
    for label, body in asks:
        print(f"\n  {label}\n    {body}\n    [{len(body)} chars]")
        for flag, msg in _lint(body):
            print(f"    {flag} {msg}")
    print()


def _lint(body):
    """House rules + the specific failures that cost round-trips."""
    out = []
    if '—' in body or '–' in body:
        out.append(('FAIL', 'em/en dash in customer copy'))
    if len(body) > 320:
        out.append(('WARN', 'over 2 SMS segments'))
    for day in ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
                'Saturday', 'Sunday'):
        if day in body and day[:3] in body.replace(day, ''):
            out.append(('WARN', f'{day} may be stated twice'))
    if 'usual day' in body:
        out.append(('FAIL', 'dangling "usual day" scaffolding'))
    if '  ' in body:
        out.append(('WARN', 'double space'))
    if ' ,' in body or body.endswith(','):
        out.append(('WARN', 'stray comma'))
    return out


if __name__ == '__main__':
    main()
