#!/usr/bin/env python3
"""Collect the camp-readiness FORMAT MATRIX from the live admin endpoints in ONE
run — so nobody hand-runs 20 URLs and copy/pastes results.

For each camp family it hits the read-only diagnostics and saves the JSON:
  - /admin/camp-format-dump?list=1&camp_only=1  -> what camp mail we ingested
  - /admin/camp-format-sweep                    -> dates we pull per camp email
  - /admin/camp-lookback?days=45 (DRY-RUN)      -> camp mail just outside the scan window
  - /admin/camp-format-dump?sender=<g>          -> per-guide table/theme-day dump
Optional (--send): /admin/send-digest?to=PREVIEW_TO -> the family's REAL digest
delivered ONLY to PREVIEW_TO (the customer gets nothing), so we can confirm the
FIRST DAY OF CAMP + THEME DAYS actually appear in the shipped digest.

Everything except --send is read-only. Results are written per family to
scratch/camp_matrix_<date>/ (gitignored — customer PII, never commit).

Usage:
  ADMIN_KEY=...  python3 scripts/collect_camp_matrix.py
  ADMIN_KEY=...  python3 scripts/collect_camp_matrix.py --send
  ADMIN_KEY=...  python3 scripts/collect_camp_matrix.py --config scratch/camp_matrix_config.json

The matrix (emails + which sender filters are guide-format) is the MATRIX list
below; edit it or pass --config <json> with the same shape. The ADMIN_KEY comes
from the environment ONLY — never hardcode it, never commit it.
"""
import os
import sys
import json
import time
import datetime

try:
    import requests
except ImportError:
    sys.exit("requests not installed: pip install requests")

BASE = os.environ.get('DN_BASE', 'https://dailynest.io')
KEY = os.environ.get('ADMIN_KEY')
PREVIEW_TO = os.environ.get('PREVIEW_TO', 'alixgrosbard@gmail.com')
SEND = '--send' in sys.argv

# label, email, and the sender filters whose schedule is a LINK/ATTACHMENT guide
# (those get an individual dump for their table/theme-day dates). Fill the <...>
# emails before running, or pass --config <json> with this shape.
MATRIX = [
    {'label': 'Ramapo',        'email': 'alixgrosbard@gmail.com',     'guides': ['ramapo']},
    {'label': 'Heather',       'email': 'heather.n.soffer@gmail.com', 'guides': ['fscamps', 'spring']},
    {'label': 'Neha',          'email': '<neha email>',               'guides': ['southampton']},
    {'label': 'Allison',       'email': '<allison email>',            'guides': ['hampton']},
]

# --config <path> overrides MATRIX
if '--config' in sys.argv:
    cfg = sys.argv[sys.argv.index('--config') + 1]
    with open(cfg) as f:
        MATRIX = json.load(f)


def _get(path, params, label, name, outdir):
    params = dict(params)
    params['key'] = KEY
    url = f"{BASE}{path}"
    try:
        r = requests.get(url, params=params, timeout=120)
        body = r.json() if r.headers.get('content-type', '').startswith('application/json') else {'raw': r.text[:2000]}
    except Exception as e:
        body = {'error': f'request failed: {e}'}
    out = os.path.join(outdir, f"{label}__{name}.json")
    with open(out, 'w') as f:
        json.dump(body, f, indent=2)
    # one-line console summary
    if isinstance(body, dict) and body.get('error'):
        print(f"  [{label}] {name}: ERROR {body['error']}")
    else:
        print(f"  [{label}] {name}: ok -> {out}")
    return body


def main():
    if not KEY:
        sys.exit("ADMIN_KEY not set. Run:  ADMIN_KEY=... python3 scripts/collect_camp_matrix.py")
    day = datetime.date.today().isoformat()
    outdir = os.path.join('scratch', f'camp_matrix_{day}')
    os.makedirs(outdir, exist_ok=True)
    print(f"Collecting camp matrix -> {outdir}  (send={SEND})\n")

    for fam in MATRIX:
        label, email = fam['label'], fam['email']
        if email.startswith('<'):
            print(f"[{label}] SKIP — fill in the email (got {email!r})")
            continue
        print(f"[{label}] {email}")
        # 1. what camp mail did we ingest at all (also reveals real senders)
        _get(f"/admin/camp-format-dump/{email}", {'list': 1, 'camp_only': 1}, label, 'list', outdir)
        # 2. dates we pull per camp email (deterministic, fast)
        _get(f"/admin/camp-format-sweep/{email}", {'limit': 15}, label, 'sweep', outdir)
        # 3. camp mail just outside the scan window (DRY-RUN, persists nothing)
        _get("/admin/camp-lookback", {'email': email, 'days': 45}, label, 'lookback', outdir)
        # 4. per-guide table/theme-day dump
        for g in fam.get('guides', []):
            _get(f"/admin/camp-format-dump/{email}", {'sender': g}, label, f'dump_{g}', outdir)
        # 5. (opt-in) the REAL digest -> PREVIEW_TO only; confirms first-day/theme-days ship
        if SEND:
            _get(f"/admin/send-digest/{email}",
                 {'to': PREVIEW_TO, 'repeat': 1},
                 label, 'digest_preview', outdir)
            time.sleep(3)  # space sends — single worker
        print()

    print(f"Done. JSON in {outdir}/ (gitignored). "
          f"{'Digest previews sent to ' + PREVIEW_TO if SEND else 'Read-only — no emails sent.'}")


if __name__ == '__main__':
    main()
