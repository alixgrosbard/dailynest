"""Phase 2 — make the learned-marketing learner predictive + safe.

Three pure additions (2026-06-07):
1. SHARED-PLATFORM ROOT GUARD — never flag a bare shared ESP/CMS root
   (ccsend.com / finalsiteconnect.com / myenotice.com); they send for MANY orgs
   incl. real schools/camps. The Saltaire-on-Finalsite leak that almost suppressed
   every school on finalsiteconnect.com. Specific subdomains still flag.
2. ROUTING METADATA — tag each candidate 'human' vs 'structure' corroborator, and
   a pure route_status() so the orchestration can send NEW structure-only drops to
   SHADOW (measure first) while human-corroborated drops still auto-enforce.
3. TIGHTER AI CLEAR-BIAS — the prompt surfaces the newsletter structure and stops
   reflexively keeping a high-volume all-unattributed roundup (the PJ-Library
   'borderline-keep' miss). Real enrolled camps are protected by the INTERLOCK,
   which filters kid-tied senders out BEFORE the AI ever runs.
"""
from marketing_learner import (
    compute_marketing_candidates,
    ai_confirm_marketing,
    route_status,
    _SHARED_PLATFORM_ROOTS,
)


def _stat(domain, **kw):
    base = dict(domain=domain, family_events=0, named_kid_events=0, user_count=1,
                has_school_binding=False, has_enrolled_tie=False,
                skip_user_count=0, dismiss_count=0, max_events_per_email=1)
    base.update(kw)
    return base


def _domains(cands):
    return {c['domain'] for c in cands}


# ---------- 1. shared-platform root guard ----------

def test_bare_shared_esp_root_never_candidate():
    # Even a textbook fingerprint (high volume + dismissed + multi-listing) must
    # NOT flag the bare shared root — it would suppress every org on the platform.
    for root in _SHARED_PLATFORM_ROOTS:
        stats = [_stat(root, family_events=25, skip_user_count=5, dismiss_count=3,
                       max_events_per_email=12)]
        assert compute_marketing_candidates(stats) == [], root


def test_finalsite_and_ccsend_and_enotice_are_in_the_guard():
    assert {'ccsend.com', 'finalsiteconnect.com', 'myenotice.com'} <= _SHARED_PLATFORM_ROOTS


def test_specific_subdomain_of_shared_root_still_candidate():
    # A single org on its own subdomain (Cape Cod Museum = ccmnh.ccsend.com) may
    # still be flagged — the guard is the BARE root only.
    stats = [_stat('newmuseum.ccsend.com', family_events=8, max_events_per_email=9)]
    assert 'newmuseum.ccsend.com' in _domains(compute_marketing_candidates(stats))


# ---------- 2. routing metadata ----------

def test_two_distinct_dismissers_tagged_human():
    c = compute_marketing_candidates([_stat('blast.org', family_events=5, dismiss_count=2)])[0]
    assert c['corroborator'] == 'human'


def test_single_dismiss_is_not_human_so_it_shadows():
    # C1 fix: ONE dismiss (one user) must NOT auto-enforce. Still a candidate
    # (surfaced), but tagged 'structure' -> route_status sends it to shadow.
    c = compute_marketing_candidates([_stat('oneoff.org', family_events=5, dismiss_count=1)])[0]
    assert c['corroborator'] == 'structure'
    assert route_status(c, 'drop', current_active=frozenset()) == 'shadow'


def test_skip_users_tagged_human():
    c = compute_marketing_candidates([_stat('venue.org', family_events=6, skip_user_count=2)])[0]
    assert c['corroborator'] == 'human'


def test_structure_only_tagged_structure_and_exposes_mpe():
    c = compute_marketing_candidates([_stat('roundup.org', family_events=8, max_events_per_email=9)])[0]
    assert c['corroborator'] == 'structure'
    assert c['max_events_per_email'] == 9


# ---------- route_status (pure routing policy) ----------

def test_keep_verdict_routes_cleared():
    c = {'domain': 'x.org', 'corroborator': 'structure'}
    assert route_status(c, 'keep') == 'cleared'


def test_human_corroborated_drop_routes_active():
    c = {'domain': 'x.org', 'corroborator': 'human'}
    assert route_status(c, 'drop') == 'active'


def test_new_structure_only_drop_routes_shadow():
    c = {'domain': 'newroundup.org', 'corroborator': 'structure'}
    assert route_status(c, 'drop', current_active=frozenset()) == 'shadow'


def test_already_active_structure_drop_not_downgraded():
    # Don't un-suppress a sender we're already enforcing.
    c = {'domain': 'greenwichlibrary.org', 'corroborator': 'structure'}
    assert route_status(c, 'drop', current_active={'greenwichlibrary.org'}) == 'active'


def test_already_active_match_is_case_insensitive():
    c = {'domain': 'Greenwichlibrary.ORG', 'corroborator': 'structure'}
    assert route_status(c, 'drop', current_active={'greenwichlibrary.org'}) == 'active'


def test_keep_on_already_active_stays_active_not_cleared():
    # S1 fix: a single (non-deterministic) AI 'keep' must NOT auto-un-suppress a
    # sender we're already enforcing. Exoneration is the explicit manual /clear.
    c = {'domain': 'enforced.org', 'corroborator': 'structure'}
    assert route_status(c, 'keep', current_active={'enforced.org'}) == 'active'


def test_keep_on_new_domain_still_clears():
    c = {'domain': 'newkeep.org', 'corroborator': 'structure'}
    assert route_status(c, 'keep', current_active=frozenset()) == 'cleared'


# ---------- 3. tighter AI clear-bias ----------

class _Block:
    def __init__(self, text):
        self.text = text


class _Resp:
    def __init__(self, text):
        self.content = [_Block(text)]


class _FakeClient:
    """Captures the prompt and returns a canned JSON body."""
    def __init__(self, body, captured=None):
        self._body = body
        self._captured = captured if captured is not None else {}
        self.messages = self

    def create(self, **kwargs):
        self._captured['prompt'] = kwargs['messages'][0]['content']
        return _Resp(self._body)


def test_prompt_surfaces_structure_and_enrollment_language():
    captured = {}
    client = _FakeClient('{"verdict":"drop","reason":"roundup"}', captured)
    ai_confirm_marketing(
        {'domain': 'x.org', 'family_events': 12, 'max_events_per_email': 11,
         'sample_subjects': ['Concert', 'US Open']},
        client=client)
    p = captured['prompt'].lower()
    assert '11' in p                 # max events-per-email surfaced to the model
    assert 'enroll' in p             # enrollment is the keep test
    # The blanket "when unsure, keep" bias is gone.
    assert 'when unsure, answer keep' not in p
    assert 'when unsure, keep' not in p


def test_ai_drop_and_keep_are_parsed():
    drop = _FakeClient('{"verdict":"drop","reason":"public roundup"}')
    assert ai_confirm_marketing({'domain': 'x.org'}, client=drop)[0] == 'drop'
    keep = _FakeClient('{"verdict":"keep","reason":"enrolled camp"}')
    assert ai_confirm_marketing({'domain': 'y.org'}, client=keep)[0] == 'keep'


def test_ai_fail_open_keeps_on_error():
    class _Boom:
        def __init__(self):
            self.messages = self

        def create(self, **kwargs):
            raise RuntimeError('boom')
    verdict, reason = ai_confirm_marketing({'domain': 'x.org'}, client=_Boom())
    assert verdict == 'keep'
    assert 'fail-open' in reason or 'error' in reason
