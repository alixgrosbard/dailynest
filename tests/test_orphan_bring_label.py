"""A context-poor standalone action (a bring materials list, an orphan RSVP, a
form/payment/sign-up) with no description shows WHERE it's from (e.g. "Packer
Summer Camp") so it isn't unanchored. Never a raw email; a richer description
always wins; generic senders show nothing."""
from digest_sender import DigestSender

def _ds(): return DigestSender.__new__(DigestSender)

def test_org_name_extraction():
    ds = _ds()
    assert ds._v2_extract_org_name('Packer Summer Camp <camp=packer.edu@campbrain.com>') == 'Packer Summer Camp'
    assert ds._v2_extract_org_name('office@ramapocamp.com') == ''      # bare email -> no raw-address label
    assert ds._v2_extract_org_name('noreply@school.org') == ''         # generic
    assert ds._v2_extract_org_name('') == ''


def test_org_name_rejects_person_names():
    """A sender's PERSONAL name must never be returned as the org/program label
    (the 2026-06-28 'David Cohen:'/'Becky Davis:' prefix bug). Only display
    names with positive org evidence pass."""
    ds = _ds()
    for person in ('David Cohen <d@templesholom.com>',
                   'Lori Baden <lori@templesholom.com>',
                   'Toni Jones <t@greenwichschools.org>',
                   'Becky Davis <becky@gmail.com>',
                   'Kathleen Smith-Ramirez <k@x.org>',
                   'Tordre <hello@tordre.com>'):            # lone brand, no org token
        assert ds._v2_extract_org_name(person) == '', person


def test_org_name_keeps_real_orgs():
    ds = _ds()
    for sender, exp in (
        ('Mohawk Day Camp <hi@mohawk.com>', 'Mohawk Day Camp'),
        ('Greenwich Public Schools <no@gps.org>', 'Greenwich Public Schools'),
        ('Flip-Flop Gymnastics <i@ff.com>', 'Flip-Flop Gymnastics'),
        ('Fountain Pediatric Dentistry <x@y.com>', 'Fountain Pediatric Dentistry'),
    ):
        assert ds._v2_extract_org_name(sender) == exp, sender

def test_org_shows_for_any_context_poor_action():
    # bring, RSVP, form -> all show the source org when there's no description
    for task in ('Bring: Medications, EpiPens', 'RSVP to summer kickoff', 'Sign the medical form'):
        html = DigestSender._v2_why_subtitle({'task': task}, source_org='Packer Summer Camp')
        assert 'Packer Summer Camp' in html, task

def test_no_org_when_empty_org():
    assert DigestSender._v2_why_subtitle({'task': 'Bring: x'}, source_org='') == ''
    assert DigestSender._v2_why_subtitle({'task': 'RSVP'}, source_org='') == ''

def test_description_wins_over_org():
    html = DigestSender._v2_why_subtitle(
        {'task': 'Bring: water', 'description': 'Field Day is June 13, please bring water bottles and sunscreen.'},
        source_org='Some Camp')
    assert 'Field Day' in html and 'Some Camp' not in html
