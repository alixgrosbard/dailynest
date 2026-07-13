"""Enrolled-camp newsletter link-follow (link_fetcher.follow_enrolled_newsletter_link
+ augment_body_with_newsletter_link).

Policy under test (hub-decided, 2026-07-13, the Ramapo Week-3 SOS): follow a
linked newsletter/schedule page to seed EXTRACTION only when ALL of
  (a) the sending camp is ENROLLED for the family,
  (b) the email is a content-poor SHELL (no dated events in its own text + a
      prominent newsletter/update/schedule/week link),
  (c) the fetched page is SAME-ORG (final URL registrable domain == sender's).
Flag NEWSLETTER_LINK_FOLLOW is default OFF. The Timber Lake case (a TOURED,
non-enrolled camp) is the negative test — it must never fetch.
"""
import io as _io
import os

import link_fetcher
from link_fetcher import (
    follow_enrolled_newsletter_link,
    augment_body_with_newsletter_link,
    _newsletter_link_follow_enabled,
    _sender_is_enrolled,
    _email_is_shell,
    _registrable_domain,
)


# ---------------------------------------------------------------- fixtures

# The SHELL email Blair gets every Sunday: a Constant Contact "View Newsletter
# Here" button (rs6.net redirect), zero dates in the body.
RAMAPO_SHELL_HTML = """
<html><body>
  <p>Hi Ramapo Families,</p>
  <p>Week 3 is here and it's going to be a blast. Tap below for everything
     happening this week at camp.</p>
  <a href="https://r20.rs6.net/tn.jsp?f=abc&amp;u=https://ramapocamp.com/2026-week-3-newsletter/">View Newsletter Here</a>
  <a href="https://visitor.constantcontact.com/do?p=un&amp;m=xyz">Unsubscribe</a>
</body></html>
"""

# The real Ramapo Week-3 page content the followed link resolves to.
RAMAPO_WEEK3_PAGE = """<html><body>
<h1>Week 3 Newsletter</h1>
<p>What a week it's going to be! Here is the theme-day lineup:</p>
<ul>
  <li>Water Day - Wednesday, July 15</li>
  <li>Wacky Day - Thursday, July 16</li>
</ul>
<p>Our production of Aladdin has two shows: Tuesday, July 21 and
Thursday, July 23. Family is welcome!</p>
</body></html>"""

# A content-RICH enrolled-camp email (dates already in the body) — no follow.
RAMAPO_RICH_HTML = """
<html><body>
  <p>Reminder: Water Day is Wednesday, July 15 and Wacky Day is Thursday,
     July 16. See the full schedule linked below.</p>
  <a href="https://r20.rs6.net/tn.jsp?u=https://ramapocamp.com/week-3-newsletter/">View Newsletter Here</a>
</body></html>
"""

# Timber Lake: a camp the family only TOURED (not enrolled). Same shell shape,
# but the sender is not enrolled -> must never fetch.
TIMBERLAKE_SHELL_HTML = """
<html><body>
  <p>Thanks for touring Timber Lake! Check out our latest weekly update.</p>
  <a href="https://r20.rs6.net/tn.jsp?u=https://timberlakecamp.com/weekly-update/">Read the Update</a>
</body></html>
"""

RAMAPO_CHILDREN = [{'name': 'Ezra', 'camp': 'Camp Ramapo'}]
RAMAPO_SENDER = 'Ramapo Country Day Camp <news@ramapocamp.com>'
TIMBERLAKE_SENDER = 'Timber Lake Camp <info@timberlakecamp.com>'


def _resolver(mapping):
    def r(host):
        if host not in mapping:
            raise OSError("no such host")
        return mapping[host]
    return r


# The camps' + tracker hosts resolve to public IPs.
_HOSTS = {
    'r20.rs6.net': '104.1.1.1',
    'ramapocamp.com': '104.18.9.9',
    'timberlakecamp.com': '104.18.7.7',
    'evil.internal': '10.0.0.5',
}


def _seq_get(seq):
    """Canned transport: returns (status, headers, BytesIO) per call, and
    counts calls so tests can assert zero fetches."""
    state = {'i': 0, 'calls': 0}

    def g(url):
        state['calls'] += 1
        st, hd, by = seq[min(state['i'], len(seq) - 1)]
        state['i'] += 1
        return (st, hd, _io.BytesIO(by))

    return g, state


def _page_get(page_bytes, host_map=None):
    """Transport that unwraps ONE rs6.net redirect to the camp page."""
    return _seq_get([
        (302, {'Location': 'https://ramapocamp.com/2026-week-3-newsletter/'}, b''),
        (200, {'Content-Type': 'text/html'}, page_bytes),
    ])


# ---------------------------------------------------------------- flag gate

def test_flag_off_by_default(monkeypatch):
    monkeypatch.delenv('NEWSLETTER_LINK_FOLLOW', raising=False)
    assert _newsletter_link_follow_enabled() is False


def test_flag_off_means_no_fetch(monkeypatch):
    """Flag OFF: augment does not even attempt a fetch (zero transport calls)."""
    monkeypatch.delenv('NEWSLETTER_LINK_FOLLOW', raising=False)
    g, state = _seq_get([(200, {'Content-Type': 'text/html'}, b'x')])
    body = link_fetcher._html_to_text(RAMAPO_SHELL_HTML)
    out = augment_body_with_newsletter_link(
        body, RAMAPO_SENDER, 'Week 3 Newsletter',
        raw_html=RAMAPO_SHELL_HTML, children=RAMAPO_CHILDREN,
        detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(_HOSTS), enabled=False)
    assert out == body
    assert state['calls'] == 0


# ---------------------------------------------------- (a) enrolled gate

def test_enrolled_via_children_camp():
    assert _sender_is_enrolled(RAMAPO_SENDER, RAMAPO_CHILDREN, set()) is True


def test_enrolled_via_detected_domain():
    assert _sender_is_enrolled(
        'news@ramapocamp.com', [], {'ramapocamp.com'}) is True


def test_not_enrolled_toured_camp():
    # Timber Lake: no children.camp match, not a detected domain.
    assert _sender_is_enrolled(TIMBERLAKE_SENDER, RAMAPO_CHILDREN,
                               {'ramapocamp.com'}) is False


def test_non_enrolled_sender_no_fetch():
    """Timber Lake (toured, not enrolled): NEVER fetch, even though it's a
    same-shaped shell. This is the reconciled negative case."""
    g, state = _seq_get([(200, {'Content-Type': 'text/html'},
                          RAMAPO_WEEK3_PAGE.encode())])
    appended, outcomes = follow_enrolled_newsletter_link(
        TIMBERLAKE_SHELL_HTML, TIMBERLAKE_SENDER, 'Weekly Update',
        children=RAMAPO_CHILDREN, detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(_HOSTS))
    assert appended == ''
    assert state['calls'] == 0
    assert outcomes and outcomes[0]['reason'] == 'not_enrolled'


# ------------------------------------------------------ (b) shell gate

def test_shell_detected_for_ramapo():
    body = link_fetcher._html_to_text(RAMAPO_SHELL_HTML)
    assert _email_is_shell(body, RAMAPO_SHELL_HTML) is True


def test_rich_email_is_not_shell():
    body = link_fetcher._html_to_text(RAMAPO_RICH_HTML)
    assert _email_is_shell(body, RAMAPO_RICH_HTML) is False


def test_content_rich_enrolled_email_no_fetch():
    """Enrolled + same-org link, but the body ALREADY has dated events ->
    no follow (it would extract on its own)."""
    g, state = _seq_get([(200, {'Content-Type': 'text/html'},
                          RAMAPO_WEEK3_PAGE.encode())])
    appended, outcomes = follow_enrolled_newsletter_link(
        RAMAPO_RICH_HTML, RAMAPO_SENDER, 'Week 3',
        children=RAMAPO_CHILDREN, detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(_HOSTS))
    assert appended == ''
    assert state['calls'] == 0
    assert outcomes and outcomes[0]['reason'] == 'not_shell'


# ----------------------------------------- (a)+(b)+(c) happy path

def test_enrolled_shell_same_org_seeds_extraction():
    """Ramapo Week-3: enrolled + shell + same-org -> the page text is appended
    under the newsletter marker with the Water Day / Wacky Day content."""
    g, state = _page_get(RAMAPO_WEEK3_PAGE.encode())
    appended, outcomes = follow_enrolled_newsletter_link(
        RAMAPO_SHELL_HTML, RAMAPO_SENDER, 'Week 3 Newsletter',
        children=RAMAPO_CHILDREN, detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(_HOSTS))
    assert '--- LINKED CAMP CONTENT (newsletter_link) ---' in appended
    assert 'Water Day' in appended and 'Wacky Day' in appended
    assert 'July 15' in appended and 'July 16' in appended
    # one redirect hop + one page fetch
    assert state['calls'] == 2
    assert any(o['reason'] == 'newsletter_link' for o in outcomes)


def test_augment_wrapper_appends_to_body(monkeypatch):
    monkeypatch.setenv('NEWSLETTER_LINK_FOLLOW', '1')
    g, _ = _page_get(RAMAPO_WEEK3_PAGE.encode())
    body = link_fetcher._html_to_text(RAMAPO_SHELL_HTML)
    out = augment_body_with_newsletter_link(
        body, RAMAPO_SENDER, 'Week 3 Newsletter',
        raw_html=RAMAPO_SHELL_HTML, children=RAMAPO_CHILDREN,
        detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(_HOSTS))
    assert out.startswith(body)
    assert 'Water Day' in out and 'Wacky Day' in out


# ------------------------------------------------------ (c) same-org gate

def test_cross_org_redirect_rejected():
    """Enrolled shell, but the followed link lands on a DIFFERENT org (a partner
    marketing site) -> reject; nothing appended."""
    hosts = dict(_HOSTS)
    hosts['evil.internal'] = '104.55.55.55'  # public but wrong org
    g, state = _seq_get([
        (302, {'Location': 'https://evil.internal/x'}, b''),
        (200, {'Content-Type': 'text/html'}, RAMAPO_WEEK3_PAGE.encode()),
    ])
    appended, outcomes = follow_enrolled_newsletter_link(
        RAMAPO_SHELL_HTML, RAMAPO_SENDER, 'Week 3 Newsletter',
        children=RAMAPO_CHILDREN, detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(hosts))
    assert appended == ''
    assert any(o['reason'] == 'cross_org' for o in outcomes)


# ------------------------------------------------- redirect cap + oversize

def test_redirect_unwrap_capped_at_two():
    """A chain longer than 2 hops is refused (redirect_limit), nothing appended."""
    def g(u):
        return (302, {'Location': 'https://ramapocamp.com/next'}, _io.BytesIO(b''))
    appended, outcomes = follow_enrolled_newsletter_link(
        RAMAPO_SHELL_HTML, RAMAPO_SENDER, 'Week 3 Newsletter',
        children=RAMAPO_CHILDREN, detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(_HOSTS), max_redirects=2)
    assert appended == ''
    assert any(o['reason'] == 'redirect_limit' for o in outcomes)


def test_oversize_page_skipped():
    big = b'<html>' + b'x' * (link_fetcher.MAX_BYTES + 10) + b'</html>'
    g, _ = _seq_get([
        (302, {'Location': 'https://ramapocamp.com/2026-week-3-newsletter/'}, b''),
        (200, {'Content-Type': 'text/html'}, big),
    ])
    appended, outcomes = follow_enrolled_newsletter_link(
        RAMAPO_SHELL_HTML, RAMAPO_SENDER, 'Week 3 Newsletter',
        children=RAMAPO_CHILDREN, detected_camp_domains={'ramapocamp.com'},
        http_get=g, resolver=_resolver(_HOSTS))
    assert appended == ''
    assert any(o['reason'] == 'oversize' for o in outcomes)


# ---------------------------------------------------------- helper sanity

def test_registrable_domain():
    assert _registrable_domain('news@mail.ramapocamp.com') == 'ramapocamp.com'
    assert _registrable_domain('https://r20.rs6.net/tn.jsp?u=x') == 'rs6.net'
    assert _registrable_domain('ramapocamp.com') == 'ramapocamp.com'
    assert _registrable_domain('') == ''


def test_recovered_events_tagged_newsletter_link(monkeypatch):
    """End-to-end tag: an email whose body carries the newsletter marker + the
    Week-3 page text flows through recover_camp_guide_events and the minted
    theme days carry _extracted_via='newsletter_link'. The focused LLM extract
    is stubbed to the two theme days so the test needs no network."""
    import claude_parser

    body = (link_fetcher._html_to_text(RAMAPO_SHELL_HTML)
            + '\n\n--- LINKED CAMP CONTENT (newsletter_link) ---\n\n'
            + 'Water Day - Wednesday, July 15\nWacky Day - Thursday, July 16')

    def _stub_focused(content, client, model):
        return [
            {'title': 'Water Day', 'date': '2026-07-15'},
            {'title': 'Wacky Day', 'date': '2026-07-16'},
        ]

    monkeypatch.setattr(claude_parser, '_focused_guide_extract', _stub_focused)
    # Neutralize the pairing guard so the stubbed specials survive (the pairing
    # logic is exercised by the camp-guide suite; here we test the TAG path).
    monkeypatch.setattr(claude_parser, '_pairing_verdict',
                        lambda iso, title, content: 'paired')

    emails = [{
        'id': 'm1', 'sender': RAMAPO_SENDER,
        'subject': 'Week 3 Newsletter', 'body': body,
    }]
    all_results = {'events': []}
    added = claude_parser.recover_camp_guide_events(
        all_results, emails, known_children=RAMAPO_CHILDREN,
        client=object(), model='x',
        detected_camp_domains={'ramapocamp.com'})

    assert added, "expected theme days minted from the newsletter page"
    assert all(e.get('_extracted_via') == 'newsletter_link' for e in added)
    assert all('newsletter' in (e.get('description') or '').lower() for e in added)
    titles = {e['title'] for e in added}
    assert 'Water Day' in titles and 'Wacky Day' in titles


def test_fail_open_on_transport_error():
    """A transport that raises never propagates — augment returns original body."""
    def boom(u):
        raise RuntimeError("network down")
    body = link_fetcher._html_to_text(RAMAPO_SHELL_HTML)
    out = augment_body_with_newsletter_link(
        body, RAMAPO_SENDER, 'Week 3 Newsletter',
        raw_html=RAMAPO_SHELL_HTML, children=RAMAPO_CHILDREN,
        detected_camp_domains={'ramapocamp.com'},
        http_get=boom, resolver=_resolver(_HOSTS), enabled=True)
    assert out == body


def test_reparse_path_wires_the_follow():
    """2026-07-13: the deep-rescan/reparse path re-fetches raw and bypassed the
    scanner's augment, so blair's Week-3 shell rescan parsed zero events even
    with the flag on. Source-contract: reparse_emails_for_user applies
    augment_body_with_newsletter_link to each fetched email."""
    import inspect
    import main
    src = inspect.getsource(main.reparse_emails_for_user)
    assert 'augment_body_with_newsletter_link' in src
    assert '_newsletter_link_follow_enabled' in src


# --- Relay fallback (founder-approved 2026-07-13) ---

def test_relay_kill_switch(monkeypatch):
    import link_fetcher as lf
    monkeypatch.setenv('NEWSLETTER_LINK_FOLLOW', '1')
    monkeypatch.setenv('NEWSLETTER_FETCH_RELAY', '0')
    assert lf._newsletter_fetch_relay_enabled() is False
    monkeypatch.delenv('NEWSLETTER_FETCH_RELAY', raising=False)
    assert lf._newsletter_fetch_relay_enabled() is True
    monkeypatch.setenv('NEWSLETTER_LINK_FOLLOW', '0')
    assert lf._newsletter_fetch_relay_enabled() is False


def test_relay_derive_matches_and_reads(monkeypatch):
    import link_fetcher as lf
    calls = []
    def fake_get(url):
        calls.append(url)
        if url.endswith('ramapocamp.com/'):
            body = b'Welcome! [2026 Week 3 Newsletter](https://ramapocamp.com/2026-week-3-newsletter/) [Contact](https://ramapocamp.com/contact/)'
        else:
            body = (b'Week 3 at Ramapo! Water Day - Wednesday, July 15. '
                    b'Wacky Day - Thursday, July 16. Wear your zaniest outfit! '
                    b'Aladdin performances July 21 and July 23 at 7pm.')
        import io
        return (200, {}, io.BytesIO(body))
    appended, outcomes = lf._derive_via_relay(
        'ramapocamp.com', ['week', '3', 'newsletter'], relay_get=fake_get)
    assert 'Water Day' in appended and 'Wacky Day' in appended
    assert all(u.startswith('https://r.jina.ai/') for u in calls)
    assert outcomes[-1]['reason'].startswith('relay_')
