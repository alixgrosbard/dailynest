"""CM-3 — the generic-fill path excludes 'description' from its name scan.

The generic-fill path (filling a blank/Family item that names a kid) used to
scan 'description' too, so an incidental two-name mention in a genuinely-Family
item's model-summarized prose manufactured kid pills. It now scans
title/task/change/honoree but NOT description. 'change' stays because it is a
schedule-change's headline (title-equivalent) — a name there is the subject,
not incidental prose. The confident-override path keeps the full field set.
"""
from attribution_rules import apply_explicit_name_attribution


def _kids(*names):
    return [{'name': n} for n in names]


# ---- the boundary CM-3 fixes ----------------------------------------------

def test_two_names_only_in_description_stays_family():
    # The red-team failure mode: a Family-tagged item whose DESCRIPTION prose
    # incidentally names two registered kids must NOT get pills.
    data = {
        'events': [{
            'title': 'Spring Community Picnic',
            'description': 'Older siblings Ari and Isabelle also attend the '
                           'middle-school session.',
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Isabelle'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Family'


def test_single_name_only_in_description_stays_family():
    data = {
        'action_items': [{
            'task': 'Sign up to volunteer at the book fair',
            'description': "This helps fund Ari's classroom library too.",
            'child': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Isabelle'))
    assert changed == 0
    assert data['action_items'][0].get('child_name', 'Family') in ('Family', None)


# ---- fields that SHOULD still fill ----------------------------------------

def test_name_in_title_still_fills():
    data = {'events': [{'title': "Ari's class party", 'child': 'Family',
                        'child_name': 'Family'}]}
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Isabelle'))
    assert changed == 1
    assert data['events'][0]['child_name'] == 'Ari'


def test_name_in_change_field_still_fills():
    # 'change' is the schedule-change's headline — a name here is the subject.
    data = {'schedule_changes': [{'change': 'Eliana early dismissal Friday',
                                  'child': 'Family'}]}
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 1
    assert data['schedule_changes'][0]['child'] == 'Eliana'


def test_name_in_task_still_fills():
    data = {'action_items': [{'task': "Return Isabelle's permission slip",
                              'child': 'Family'}]}
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Isabelle'))
    assert changed == 1
    assert data['action_items'][0]['child_name'] == 'Isabelle'
