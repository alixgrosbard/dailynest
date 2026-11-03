"""The answer key: every saved real letter must come out the way it did when
a person last approved it (founder 2026-10-02, "Yes we want that").

If this fails, a code change moved a row a parent would see. Run

    python letter_answer_key.py diff

read every line, and only if each change is right run

    python letter_answer_key.py approve

and commit the new answer with the change. Never approve to make the test
pass; a NOW HIDDEN line is a real row leaving real letters.
"""
import pytest

import letter_answer_key as key

LETTERS = key.load_letters()
MUST = key.load_must()


@pytest.fixture(autouse=True)
def _standard_on(monkeypatch):
    # The answer is what parents get with the standard's fold on (its
    # default); a developer's shell switch must not paint the key red.
    monkeypatch.delenv('LETTER_STANDARD_ENFORCE', raising=False)


def test_there_are_letters_to_check():
    assert len(LETTERS) >= 100
    assert sum(len(L['rows']) for L in LETTERS) >= 2000


@pytest.mark.parametrize('letter', LETTERS, ids=[L['label'] for L in LETTERS])
def test_letter_comes_out_as_approved(letter):
    lines = key.differences(letter)
    assert not lines, ('%s changed (run `python letter_answer_key.py diff`):\n  '
                       % letter['label']) + '\n  '.join(lines)


@pytest.mark.parametrize('fact', MUST['must_print'], ids=lambda f: f['letter'] + ' ' + f['title'])
def test_hand_checked_row_prints(fact):
    letter = key.find_letter(LETTERS, fact['letter'])
    i = key.find_row(letter, fact['title'], fact.get('day', ''), fact.get('detail', ''))
    assert i in key.answer(letter)['prints'], fact['why']


@pytest.mark.parametrize('fact', MUST['must_fold'], ids=lambda f: f['letter'] + ' ' + f['gone']['title'])
def test_hand_checked_repeat_folds(fact):
    letter = key.find_letter(LETTERS, fact['letter'])
    g, k = fact['gone'], fact['kept']
    gone = key.find_row(letter, g['title'], g.get('day', ''), g.get('detail', ''))
    kept = key.find_row(letter, k['title'], k.get('day', ''), k.get('detail', ''))
    got = key.answer(letter)
    assert gone not in got['prints'] and kept in got['prints'], fact['why']
    assert got['leaves'].get(str(gone)) == kept, fact['why']


def test_saved_letters_carry_nothing_that_identifies_a_family():
    text = '\n'.join(r['title'] + ' ' + r['description'] + ' ' + ' '.join(r['kids'])
                     for L in LETTERS for r in L['rows'])
    found = [n for n in ('dailynest.io', 'mail.google', 'http', 'www.', '?u=', '&t=')
             if n in text]
    for rx in (key._EMAIL_RE, key._URL_RE, key._PHONE_RE, key._HANDLE_RE,
               key._LONG_NUMBER_RE):
        found += rx.findall(text)[:3]
    assert not found, found
    for L in LETTERS:
        assert set(L) == {'label', 'letter_day', 'kid_names', 'org_names', 'rows', 'answer'}
        for k in L['kid_names']:
            for part in k.split(','):
                assert part.strip() in key.STAND_IN_NAMES or part.strip().startswith('Kid'), k


def test_scrub_catches_what_the_review_found():
    swaps = key._swaps_for([{'kids': ['Eddie']}], 'karyn.marciniak@gmail.com')
    out = key._scrub("For the Marciniak girls; call (212)874-1200, Venmo @dcoop, "
                     "invoice 119454809, https://meet.google.com/abc-defg-hij, "
                     "forms.gle/F52oYKNtFd1LUbjC7, Eddie's evaluation", swaps)
    for leaked in ('Marciniak', '874-1200', '@dcoop', '119454809', 'meet.google',
                   'forms.gle', 'Eddie'):
        assert leaked not in out, (leaked, out)
    # Times, dates and grades are not numbers worth hiding.
    assert key._scrub('10:30 AM on Oct 12, grades 10-11, 2026') == '10:30 AM on Oct 12, grades 10-11, 2026'


def test_the_renderer_runs_the_same_passes_the_key_checks():
    # The key is only worth anything if it tests what parents get: the
    # renderer must call the one function the key calls.
    import inspect
    import digest_sender
    src = inspect.getsource(digest_sender.DigestSender._one_brain_chronological_sections)
    assert 'one_fact_one_row(' in src


def test_a_change_that_hides_a_row_is_caught():
    # Prove the alarm rings: pretend the approved answer printed a row that
    # today's code folds, and the difference is reported.
    letter = key.find_letter(LETTERS, 'family-11 2026-09-30')
    gone = key.find_row(letter, 'FBCWP: Fall Break', '2026-09-30')
    fake = dict(letter, answer={'prints': sorted(set(letter['answer']['prints']) | {gone}),
                                'leaves': {}})
    lines = key.differences(fake)
    assert any(line.startswith('NOW HIDDEN') and 'FBCWP: Fall Break' in line for line in lines)
