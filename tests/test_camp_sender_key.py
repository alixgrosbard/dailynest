"""Camp sender identity used by the live near-term promotion path."""


def test_camp_sender_key_on_real_captured_senders():
    from digest_sender import _camp_sender_key as key

    assert key({
        'source_sender': 'Ramapo Country Day Camp <office@ramapocamp.com>'
    }) == 'ramapocamp.com'
    assert key({
        'source_sender': 'Camp Vega <mayu@campvega.com>'
    }) == 'campvega.com'
    assert key({
        'source_sender': 'ShipCamps <shipcamps@notify.shipcamps.com>'
    }) == 'shipcamps.com'
    assert key({
        'source_sender': 'Chess Max Academy <noreply@jackrabbittech.com>'
    }) == 'jackrabbittech.com'
    assert key({'source_sender': 'PS 9 Parents <news@ps9school.org>'}) is None
    assert key({'source_sender': ''}) is None
    assert key({}) is None
