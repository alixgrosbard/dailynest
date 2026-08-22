"""Paperless Post puts the party date on the card picture, not in the words."""
import invite_card


VIVI_HTML = '''
<img alt="Event Invitation"
 src="https://assets.ppassets.com/p-BmviM1rQPNuXfCDnAiiwl/flyer/media_asset/jpeg_xLarge"
 width="560">
'''

VIVI_BODY = (
    "Lucie, you're invited to: Vivi's 3rd Birthday Party! "
    "Hosted by JULIA & BRETT."
)

CARD_TEXT = (
    "VIVI IS TURNING THREE!\n"
    "SATURDAY, SEPTEMBER 12TH\n"
    "10:30 AM – 12:00 PM\n"
    "THE CRAFT STUDIO TRIBECA\n"
    "176 DUANE ST"
)


def test_vivi_card_date_is_spliced_when_email_words_have_none():
    fetched = []

    def http_get(url):
        fetched.append(url)
        return b'\xff\xd8fake-jpeg'

    out = invite_card.augment_body_with_invite_card(
        VIVI_BODY,
        sender='paperlesspost@paperlesspost.com',
        raw_html=VIVI_HTML,
        http_get=http_get,
        ocr=lambda b: CARD_TEXT,
    )
    assert 'SEPTEMBER 12' in out
    assert '10:30' in out
    assert 'Craft Studio' in out.upper() or 'CRAFT STUDIO' in out
    assert fetched == [
        'https://assets.ppassets.com/p-BmviM1rQPNuXfCDnAiiwl/flyer/media_asset/jpeg_xLarge'
    ]


def test_skips_when_the_email_already_has_when():
    body = (
        "Alix and Aaron, you're invited to: Julia's Birthday Party! "
        "When: Fri. Aug. 28 7:00pm EDT."
    )
    out = invite_card.augment_body_with_invite_card(
        body,
        sender='paperlesspost@paperlesspost.com',
        raw_html=VIVI_HTML,
        http_get=lambda url: (_ for _ in ()).throw(AssertionError('no fetch')),
        ocr=lambda b: CARD_TEXT,
    )
    assert out == body


def test_non_paperless_sender_is_untouched():
    out = invite_card.augment_body_with_invite_card(
        VIVI_BODY,
        sender='schooloffice@ecfs.org',
        raw_html=VIVI_HTML,
        http_get=lambda url: (_ for _ in ()).throw(AssertionError('no fetch')),
        ocr=lambda b: CARD_TEXT,
    )
    assert out == VIVI_BODY


def test_fetch_error_leaves_body():
    out = invite_card.augment_body_with_invite_card(
        VIVI_BODY,
        sender='paperlesspost@paperlesspost.com',
        raw_html=VIVI_HTML,
        http_get=lambda url: (_ for _ in ()).throw(RuntimeError('net')),
        ocr=lambda b: CARD_TEXT,
    )
    assert out == VIVI_BODY


def test_oneshot_gather_runs_the_card_read():
    import oneshot_digest
    emails = [{
        'sender': 'paperlesspost@paperlesspost.com',
        'subject': "Vivi's 3rd Birthday Party",
        'body': VIVI_BODY,
        'raw_html': VIVI_HTML,
    }]

    import invite_card as ic
    orig = ic.augment_body_with_invite_card

    def fake_ocr_aug(body, sender='', raw_html='', **kw):
        return orig(
            body, sender=sender, raw_html=raw_html,
            http_get=lambda url: b'\xff\xd8x',
            ocr=lambda b: CARD_TEXT,
        )

    ic.augment_body_with_invite_card = fake_ocr_aug
    try:
        out = oneshot_digest._augment_gathered_emails(emails)
    finally:
        ic.augment_body_with_invite_card = orig
    assert 'SEPTEMBER 12' in out[0]['body']
    assert out[0]['body'].startswith('--- INVITE CARD ---')


def test_no_card_url_leaves_body():
    out = invite_card.augment_body_with_invite_card(
        VIVI_BODY,
        sender='paperlesspost@paperlesspost.com',
        raw_html='<p>no flyer jpeg here</p>',
        http_get=lambda url: (_ for _ in ()).throw(AssertionError('no fetch')),
        ocr=lambda b: CARD_TEXT,
    )
    assert out == VIVI_BODY


def test_ocr_reads_text_after_a_thinking_block():
    """Grok leads with a thinking block. content[0].text is not a thing."""
    import types
    import sms_media

    thinking = types.SimpleNamespace(type='thinking', text=None)
    text_block = types.SimpleNamespace(type='text', text=CARD_TEXT)
    resp = types.SimpleNamespace(content=[thinking, text_block])

    class _Msg:
        def create(self, **kw):
            return resp

    client = types.SimpleNamespace(messages=_Msg())
    out = sms_media.ocr_image(b'\xff\xd8\xff', 'image/jpeg', client=client)
    assert 'SEPTEMBER 12' in out
