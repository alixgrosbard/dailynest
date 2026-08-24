#!/usr/bin/env python3
"""Prompt-variant bench for the Digest 2.0 writer (2026-08-24).

Runs the SAME email window through each prompt variant in
oneshot_prompt_variants.py with the REAL model (whatever llm_client
resolves — Grok when ONESHOT_XAI_ENABLED is on) and prints a side-by-side:
every row each variant produced, canary pass/fail, and a junk count.

Two input modes:
  --user EMAIL [--days 2]      on-box: real DB roster + real Gmail window
                               (needs the prod disk; run on the web box).
  --emails-json PATH           offline: a JSON list of email dicts
                               {sender, subject, date, body} — optionally
                               carrying "_expect" for auto-scoring:
                                 {"in_letter": false}            junk/out
                                 {"in_letter": true, "child": "Jack"}
                               plus --children-json for the roster.

Scoring is advisory — the printout is the deliverable. One model call per
variant; real cost. Founder ask 2026-08-24: "run some tests on variations
with my account tonight and see what works best."

Usage (offline):
  python3 scripts/oneshot_prompt_bench.py \
    --emails-json /tmp/bench/bench_emails.json \
    --children-json /tmp/bench/children.json \
    --display-name "Alix" --email alixgrosbard@gmail.com \
    --today 2026-08-24 --variants current,rules_first,slim \
    --out-dir /tmp/bench/results
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import oneshot_digest as od
import oneshot_prompt_variants as opv


def _build_prompt(variant, profile, children, emails, today_iso):
    if variant == 'current':
        return od.build_oneshot_prompt(
            profile, children, emails, today_iso,
            remember_block='', extra_rules='')
    fn = opv.VARIANTS.get(variant)
    if not fn:
        raise SystemExit(f'unknown variant {variant!r}')
    return fn(profile, children, emails, today_iso,
              remember_block='', extra_rules='')


def _call_model(prompt):
    model = od._oneshot_model()
    client = od._oneshot_client(model)
    kw = od._oneshot_create_kwargs(model, prompt)
    resp = od._messages_create(client, **kw)
    text = od._response_text(resp)
    usage = getattr(resp, 'usage', None)
    return od._extract_json(text), model, usage


def _rows(parsed):
    evs = parsed.get('events') or []
    acts = parsed.get('action_items') or []
    return evs, acts


def _score(emails, parsed):
    """Check rows against per-email _expect markers. Returns (lines, junk)."""
    evs, acts = _rows(parsed)
    by_num = {}
    for row, kind in [(e, 'event') for e in evs] + [(a, 'action') for a in acts]:
        try:
            n = int(row.get('source_email_num') or 0)
        except (TypeError, ValueError):
            n = 0
        by_num.setdefault(n, []).append((kind, row))

    lines, junk_rows = [], 0
    for i, em in enumerate(emails, 1):
        exp = em.get('_expect')
        rows_here = by_num.get(i, [])
        if exp is None:
            continue
        subj = (em.get('subject') or '')[:52]
        if exp.get('in_letter') is False:
            if rows_here:
                junk_rows += len(rows_here)
                titles = '; '.join(
                    (r.get('title') or r.get('task') or '?')[:40]
                    for _, r in rows_here)
                lines.append(f'  FAIL  [{i}] {subj!r} should be OUT — '
                             f'{len(rows_here)} row(s): {titles}')
            else:
                lines.append(f'  ok    [{i}] {subj!r} correctly absent')
            continue
        if not rows_here:
            lines.append(f'  FAIL  [{i}] {subj!r} expected in letter, missing')
            continue
        want_child = exp.get('child')
        if want_child is None:
            lines.append(f'  ok    [{i}] {subj!r} present ({len(rows_here)} row(s))')
            continue
        kids = sorted({(r.get('child') or '').strip() for _, r in rows_here})
        good = all(k == want_child for k in kids if k)
        tag = 'ok   ' if good and kids else 'FAIL '
        lines.append(f'  {tag} [{i}] {subj!r} child={kids} want {want_child!r}')
    return lines, junk_rows


def _print_rows(parsed):
    evs, acts = _rows(parsed)
    print(f'  events={len(evs)} actions={len(acts)} '
          f'summary={((parsed.get("summary") or "")[:100])!r}')
    for e in evs:
        print(f'    EV  {e.get("date")} {(e.get("child") or ""):>8} | '
              f'{(e.get("title") or "")[:64]}')
    for a in acts:
        print(f'    ACT {a.get("deadline")} {(a.get("child") or ""):>8} | '
              f'{(a.get("task") or "")[:64]}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--user', help='on-box mode: user email (real DB + Gmail)')
    ap.add_argument('--days', type=int, default=2)
    ap.add_argument('--emails-json', help='offline mode: email list JSON')
    ap.add_argument('--children-json', help='offline mode: roster JSON')
    ap.add_argument('--display-name', default='')
    ap.add_argument('--email', default='')
    ap.add_argument('--today', default=None, help='YYYY-MM-DD (default today)')
    ap.add_argument('--variants', default='current,rules_first,slim')
    ap.add_argument('--out-dir', default='/tmp/oneshot_prompt_bench')
    args = ap.parse_args()

    from datetime import date
    today_iso = args.today or date.today().isoformat()

    if args.emails_json:
        emails = json.load(open(args.emails_json))
        children = json.load(open(args.children_json)) if args.children_json else []
        profile = {'display_name': args.display_name, 'email': args.email}
    elif args.user:
        from database import Database
        db = Database()
        user = db.get_user_by_email(args.user)
        if not user:
            raise SystemExit(f'no user {args.user}')
        children = [c for c in (db.get_user_children(user['id']) or [])
                    if c.get('name')]
        emails = od._fetch_window_emails(user['id'], args.days)
        profile = {'display_name': user.get('display_name') or '',
                   'email': user.get('email')}
    else:
        raise SystemExit('need --user or --emails-json')

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    results = {}
    for variant in [v.strip() for v in args.variants.split(',') if v.strip()]:
        prompt = _build_prompt(variant, profile, children, emails, today_iso)
        (out_dir / f'prompt_{variant}.txt').write_text(prompt)
        print(f'\n=== {variant} ===  prompt_chars={len(prompt)}')
        try:
            parsed, model, usage = _call_model(prompt)
        except Exception as e:
            print(f'  MODEL CALL FAILED: {e}')
            continue
        (out_dir / f'result_{variant}.json').write_text(
            json.dumps(parsed, indent=1))
        in_tok = getattr(usage, 'input_tokens', '?')
        out_tok = getattr(usage, 'output_tokens', '?')
        print(f'  model={model} in={in_tok} out={out_tok}')
        _print_rows(parsed)
        lines, junk = _score(emails, parsed)
        if lines:
            print('  -- expectations --')
            for ln in lines:
                print(ln)
            print(f'  junk rows from should-be-OUT emails: {junk}')
        results[variant] = parsed

    print(f'\nSaved prompts + raw results under {out_dir}/')
    return results


if __name__ == '__main__':
    main()
