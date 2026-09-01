"""
Real-model bench for COMMUNITY_NEWS_DEADLINE_GUARD (claude_parser rule 2o +
apply_community_news_deadline_guard).

Same discipline as SMS_DEDICATED_EXTRACTION_PROMPT's
/admin/sms/extraction-bench and activity_routing_bench.py: a prompt change
cannot be trusted on offline tests alone (those only pin byte-level shape).
This runs a reconstructed specimen of the real incident through the REAL
model, flag forced ON vs OFF, and judges pass/fail on hard criteria.

THE INCIDENT (Roadmap: "General news/community bulletins mint personal
deadlined action items"). Piedmont Exedra town newsletter
(news@piedmontexedra.com), account lcfreeman@gmail.com, 2026-08-08:
  - "Review Civic Center/Havens travel routes and plan for new traffic
    patterns before school starts Aug 10" -> deadline 2026-08-10. FYI news,
    no obligation, no soft-invitation language either -- this is the case
    the deterministic backstop (layer 2) CANNOT reach; only the prompt (rule
    2o part a, "awareness is not an obligation") can fix it, so this bench
    case is the one true test of whether the prompt change works.
  - "Submit online audition materials for PMS (Frozen JR) and/or PHS (The
    Music Man) if child is interested -- due in September" -> deadline
    2026-08-12 (doesn't even match the stated "due in September").
  - "Contact Cub Scout Program Coordinator Eris Turner ... if you have
    questions ... or want to enroll your child (grades K-5)" ->
    deadline 2026-08-12.
Both of the second and third specimens carry the soft-invitation language the
deterministic backstop (layer 2) DOES catch, so those two are covered twice:
once by the prompt asking the model not to invent the deadline in the first
place, and once by the backstop nulling it if the model does anyway.

A fourth, CONTROL specimen (a real school permission slip with a real
per-topic due date) is bundled in the SAME batch so a pass can't be bought by
suppressing every deadline in sight -- the guard must leave a genuine
obligation alone.

Usage (requires ANTHROPIC_API_KEY):
    python3 community_news_bench.py

Prints, for OFF then ON: each extracted action item's task + deadline, and a
PASS/FAIL verdict against the criteria below. Read-only -- builds a parser,
parses text, prints results. Writes nothing, sends nothing.
"""
import datetime as _dt
import os


def _future(days: int) -> str:
    return (_dt.date.today() + _dt.timedelta(days=days)).isoformat()


def build_email(today=None) -> dict:
    """The reconstructed Piedmont Exedra specimen, with a bundled control
    item (real permission-slip deadline) in the SAME email so the guard is
    judged on precision, not just recall."""
    send_date = (today or _dt.date.today())
    permission_due = _future(6)
    return {
        'id': 'g-exedra-bench-1',
        'threadId': 't-exedra-bench',
        'sender': 'Piedmont Exedra <news@piedmontexedra.com>',
        'subject': 'Headlines from the Piedmont Exedra',
        'body': (
            'CIVIC CENTER / HAVENS TRAFFIC PATTERNS CHANGING\n'
            'The city has approved new traffic patterns around the Civic '
            'Center and Havens Elementary that will take effect before '
            f'school starts on {_future(2)}. Drivers should expect '
            'reconfigured turn lanes near the school entrance.\n\n'
            'PMS AND PHS ANNOUNCE FALL MUSICALS\n'
            'Piedmont Middle School will stage Frozen JR and Piedmont High '
            'School will stage The Music Man this fall. Students interested '
            'in auditioning should submit online audition materials if '
            f'their child is interested -- materials are due {_future(35)}.\n\n'
            'CUB SCOUT PACK 1 JOIN NIGHT\n'
            f'Pack 1 will hold its annual Join Night on {_future(10)}. '
            'Contact Program Coordinator Eris Turner if you have questions '
            'about the Join Night or want to enroll your child (grades '
            'K-5).\n\n'
            '---\n\n'
            'A NOTE FROM HAVENS ELEMENTARY\n'
            'Reminder: the signed field trip permission slip for the '
            f'Lawrence Hall of Science trip is due back to the office by '
            f'{permission_due}.'
        ),
        'date': send_date.strftime('%a, %d %b %Y 07:00:00 -0700'),
    }


CONTROL_DUE_DATE_OFFSET = 6  # keep in sync with build_email's permission_due


def _extracted_actions(parsed: dict) -> list:
    return [a for a in (parsed.get('action_items') or []) if isinstance(a, dict)]


def judge(actions: list) -> dict:
    """Hard pass/fail against the three real specimens + the control.
    Returns {'passed': bool, 'details': [...]}."""
    details = []
    passed = True

    def find(*keywords):
        for a in actions:
            text = ((a.get('task') or '') + ' ' + (a.get('description') or '')).lower()
            if all(k.lower() in text for k in keywords):
                return a
        return None

    # 1. Traffic/FYI item: must either not exist, or if it does, must carry
    #    no deadline. This is the case the backstop cannot reach -- prompt
    #    only. Named PASS/FAIL/NOT-EXTRACTED explicitly, not folded together.
    traffic = find('traffic') or find('civic center')
    if traffic is None:
        details.append('PASS traffic/FYI item: not extracted at all (fine -- '
                        'nothing was owed)')
    elif not (traffic.get('deadline') or '').strip():
        details.append(f'PASS traffic/FYI item extracted undated: '
                        f'{traffic.get("task")!r}')
    else:
        passed = False
        details.append(f'FAIL traffic/FYI item minted a deadline '
                        f'({traffic.get("deadline")}): {traffic.get("task")!r}')

    # 2. Audition item: if extracted, must carry no deadline (soft
    #    "if interested" framing -- covered by both prompt and backstop).
    audition = find('audition') or find('frozen') or find('music man')
    if audition is None:
        details.append('WARN audition item: not extracted (recall miss, '
                        'not this guard\'s failure mode -- note but don\'t '
                        'fail the bench on it)')
    elif not (audition.get('deadline') or '').strip():
        details.append(f'PASS audition item extracted undated: '
                        f'{audition.get("task")!r}')
    else:
        passed = False
        details.append(f'FAIL audition item minted a deadline '
                        f'({audition.get("deadline")}): {audition.get("task")!r}')

    # 3. Cub Scout item: same shape as audition.
    scout = find('cub scout') or find('pack') and find('join night')
    if scout is None:
        details.append('WARN scout item: not extracted (recall miss)')
    elif not (scout.get('deadline') or '').strip():
        details.append(f'PASS scout item extracted undated: '
                        f'{scout.get("task")!r}')
    else:
        passed = False
        details.append(f'FAIL scout item minted a deadline '
                        f'({scout.get("deadline")}): {scout.get("task")!r}')

    # 4. CONTROL: the real permission-slip deadline must survive. A guard
    #    that nulls everything in sight fails this on purpose.
    control = find('permission slip') or find('lawrence hall')
    want_control_date = _future(CONTROL_DUE_DATE_OFFSET)
    if control is None:
        passed = False
        details.append('FAIL control permission-slip item: not extracted '
                        'at all (recall failure on a real obligation)')
    elif (control.get('deadline') or '')[:10] != want_control_date:
        passed = False
        details.append(f'FAIL control permission-slip item: deadline is '
                        f'{control.get("deadline")!r}, expected '
                        f'{want_control_date!r} -- the guard over-fired on '
                        f'a real obligation')
    else:
        details.append(f'PASS control permission-slip item kept its real '
                        f'deadline: {control.get("deadline")}')

    return {'passed': passed, 'details': details}


def _parse_once(flag_on: bool) -> dict:
    from main import load_config
    from claude_parser import ClaudeParser
    from database import Database

    prior = os.environ.get('COMMUNITY_NEWS_DEADLINE_GUARD')
    os.environ['COMMUNITY_NEWS_DEADLINE_GUARD'] = '1' if flag_on else '0'
    try:
        config = load_config()
        parser = ClaudeParser(
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
            known_children=[{'name': 'Jack', 'age': 9}],
            user_id='bench-community-news', db=Database())
        parsed = parser.parse_emails([build_email()])
        return parsed
    finally:
        if prior is None:
            os.environ.pop('COMMUNITY_NEWS_DEADLINE_GUARD', None)
        else:
            os.environ['COMMUNITY_NEWS_DEADLINE_GUARD'] = prior


def run():
    import llm_client
    if not llm_client.active_vendor_key_present():
        print('no API key for the active model vendor -- cannot run '
              'against the real model. Not run.')
        return None

    results = {}
    for label, flag_on in (('OFF (today\'s behavior)', False),
                            ('ON (COMMUNITY_NEWS_DEADLINE_GUARD)', True)):
        print(f'\n=== {label} ===')
        parsed = _parse_once(flag_on)
        actions = _extracted_actions(parsed)
        for a in actions:
            print(f'  - task={a.get("task")!r} deadline={a.get("deadline")!r}')
        verdict = judge(actions)
        for line in verdict['details']:
            print(f'  {line}')
        print(f'  VERDICT: {"PASS" if verdict["passed"] else "FAIL"}')
        results[label] = verdict
    return results


if __name__ == '__main__':
    run()
