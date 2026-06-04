"""Orphan 'Bring:' items show their source org (Packer) instead of rendering
context-free. Only for standalone brings; never a raw email or a described item."""
from digest_sender import DigestSender

def _ds(): return DigestSender.__new__(DigestSender)

def test_org_name_extraction():
    ds = _ds()
    assert ds._v2_extract_org_name('Packer Summer Camp <camp=packer.edu@campbrain.com>') == 'Packer Summer Camp'
    assert ds._v2_extract_org_name('office@ramapocamp.com') == ''      # bare email -> no raw-address label
    assert ds._v2_extract_org_name('noreply@school.org') == ''         # generic
    assert ds._v2_extract_org_name('') == ''

def test_subtitle_shows_org_for_orphan_bring():
    html = DigestSender._v2_why_subtitle({'task': 'Bring: Medications, EpiPens'},
                                         source_org='Packer Summer Camp', is_bring=True)
    assert 'Packer Summer Camp' in html

def test_subtitle_no_org_when_not_bring_or_no_org():
    assert DigestSender._v2_why_subtitle({'task': 'RSVP'}, source_org='Packer Summer Camp', is_bring=False) == ''
    assert DigestSender._v2_why_subtitle({'task': 'Bring: x'}, source_org='', is_bring=True) == ''

def test_description_wins_over_org():
    html = DigestSender._v2_why_subtitle(
        {'task': 'Bring: water', 'description': 'Field Day is June 13, please bring water bottles and sunscreen.'},
        source_org='Some Camp', is_bring=True)
    assert 'Field Day' in html and 'Some Camp' not in html
