"""No committed file may carry a live See-email login token.

Twice on the night of 2026-08-27 a held 7am letter was committed to
`docs/handoffs/shadow_7am_2026-08-27/letters/` with live
`/email/<id>?u=<user>&t=<hmac>` links still in it — first the founder's,
then, after a sanitizer existed and the README said to run it, a
customer's (Allison Hamilton, caught by Cursor's security agent).

Those tokens need no session, are checked by
`digest_sender.verify_email_token` as a plain HMAC over
`user_id:gmail_id` with NO timestamp, and therefore never expire. They
open that parent's real Gmail message to anyone holding the URL until
`SECRET_KEY` is rotated. Six user ids ended up in that branch's history.

`scripts/sanitize_held_letter.py` is the right tool and the README says
to run it. It is also a MANUAL step, and a manual step that failed twice
in one night will fail again — the second miss happened *after* the
first was known. So this is the same step, enforced.

It is a floor, not the cure. A token already pushed is already exposed;
scrubbing the file afterwards does not un-publish it, because the blob
stays reachable by commit SHA. The only thing that invalidates a leaked
token is rotating SECRET_KEY. This test exists to stop the NEXT one.
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Assembled from parts so this file can never match its own pattern.
#
# Two shapes, both HMACs derived from SECRET_KEY:
#   /email/<id>?u=&t=   opens that parent's real Gmail message, no session.
#   /track?u=…&t=       telemetry only — the token gates the click LOG and a
#                       failed token still redirects, so a leak costs one
#                       bogus click record, not data.
# The second is far less severe and is still a secret-derived value sitting
# in a repo, and rotating SECRET_KEY is the remedy for both. Catching only
# the scary shape means reasoning about severity per URL, which is how the
# second one got missed in the first place.
_EMAIL_TOKEN_RE = re.compile(
    r'/email/[0-9a-f]{6,}\?' + 'u=' + r'[0-9a-f-]{20,}&(?:amp;)?' + 't=' +
    r'[0-9a-f]{8,}'
)
_SIGNED_URL_RE = re.compile(
    r'[?&]' + 'u=' + r'[0-9a-f]{8}-[0-9a-f-]{20,}'      # a real user UUID
    r'[^"\'\s]{0,200}?[?&]' + 't=' + r'[0-9a-f]{16,}'  # ...plus an HMAC
)


def _token_hits(body):
    return _EMAIL_TOKEN_RE.findall(body) + _SIGNED_URL_RE.findall(body)

# Text-ish files worth scanning. A token can only leak through something
# rendered or written down.
_SUFFIXES = ('.html', '.htm', '.md', '.txt', '.json', '.py', '.yaml', '.yml')

_SELF = os.path.basename(__file__)


def _tracked_files():
    out = subprocess.run(
        ['git', '-C', REPO, 'ls-files', '-z'],
        capture_output=True, text=True, timeout=60)
    return [p for p in out.stdout.split('\0') if p]


def test_no_tracked_file_carries_a_live_email_login_token():
    offenders = []
    for rel in _tracked_files():
        if not rel.endswith(_SUFFIXES) or rel.endswith(_SELF):
            continue
        path = os.path.join(REPO, rel)
        try:
            with open(path, 'r', encoding='utf-8', errors='ignore') as fh:
                body = fh.read()
        except (OSError, ValueError):
            continue
        hits = _token_hits(body)
        if hits:
            offenders.append(f'{rel} ({len(hits)} link(s))')

    assert not offenders, (
        'Live See-email login tokens are committed in:\n  '
        + '\n  '.join(offenders)
        + '\n\nThese never expire and open a parent\'s real Gmail message '
          'to anyone with the URL.\n'
          'Run: python3 scripts/sanitize_held_letter.py <file>\n'
          'And note: if the file was already PUSHED, sanitizing it is not '
          'enough — the blob stays reachable by commit SHA. Rotating '
          'SECRET_KEY is the only thing that invalidates a leaked token.'
    )


def test_the_guard_actually_catches_the_real_shape(tmp_path):
    """A guard nobody proves is a guard nobody has."""
    sample = (
        '<a href="https://dailynest.io/email/1a0394d6f9da83b0?'
        + 'u=' + '00000000-0000-4000-8000-000000000000&'
        + 't=' + '6ca25abc416a31a2">See email</a>'
    )
    assert _EMAIL_TOKEN_RE.search(sample)
    # and the sanitized shape passes
    assert not _EMAIL_TOKEN_RE.search('<a href="#">See email</a>')
    assert not _token_hits('<a href="#">See email</a>')
    # html-escaped ampersand, which is how it renders in a letter
    escaped = sample.replace('&' + 't=', '&amp;' + 't=')
    assert _EMAIL_TOKEN_RE.search(escaped)


def test_the_guard_also_catches_signed_track_links():
    """The shape that got missed: /track carries a SECRET_KEY HMAC too.
    Lower severity — the token gates only the click log — but it is still
    a secret-derived value in a committed file, and the same rotation is
    the remedy."""
    track = ('/track?' + 'u=' + 'f6c53b4b-5615-4f1e-8928-294b45eebce5'
             '&kind=event&id=f8064fd9-e9e8-4404-8507-60a3ff70bba3'
             '&aff=add_to_calendar&src=digest&'
             + 't=' + '43c1962305c2ccac5f4142441e27dc33')
    assert _token_hits(track)
    # An unsigned link with a user id is not a token and must not trip it.
    assert not _token_hits('/dashboard?' + 'u=' + 'not-a-uuid')
