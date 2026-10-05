"""A prompt-side label ("Now 30 days out:") must never reach a parent."""
import oneshot_digest as od


def test_prefix_is_stripped():
    assert (od.strip_internal_title_label(
        "Now 30 days out: Indigenous Peoples' Day - no school")
        == "Indigenous Peoples' Day - no school")
    assert (od.strip_internal_title_label("now 30 Days Out - Fall Break")
            == "Fall Break")


def test_mid_sentence_days_out_untouched():
    t = "Field trip is 30 days out from the camp start"
    assert od.strip_internal_title_label(t) == t
    t2 = "Reminder: Now 30 days out is not a label here"
    assert od.strip_internal_title_label(t2) == t2


def test_label_only_title_is_kept():
    assert od.strip_internal_title_label("Now 30 days out:") == "Now 30 days out:"


def test_finalize_strips_event_and_todo_titles():
    parsed = {
        'events': [{'title': 'Now 30 days out: Fall Break',
                    'date': '2026-11-05', 'child': 'Family'}],
        'action_items': [{'task': 'Now 30 days out: Book childcare',
                          'deadline': '2026-11-01', 'child': 'Family'}],
    }
    out = od.finalize_one_brain_letter(parsed, [], today_iso='2026-10-05')
    assert out['events'][0]['title'] == 'Fall Break'
    assert out['action_items'][0]['task'] == 'Book childcare'


def test_refold_strips_late_rows():
    parsed = {'events': [{'title': 'Now 30 days out: Fall Break',
                          'date': '2026-11-05', 'child': 'Family'}],
              'action_items': []}
    out = od.refold_letter_rows(parsed, [])
    assert out['events'][0]['title'] == 'Fall Break'


def test_prompt_no_longer_asks_for_the_label():
    import inspect
    src = inspect.getsource(od)
    assert '(\\"Now 30 days out: ...\\")' not in src
