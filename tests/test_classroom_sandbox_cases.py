from scripts.classroom_sandbox_cases import SYNTHETIC_EMAILS, get_synthetic_emails, validate_result


def _parsed():
    return {
        "_classroom_openings": [
            {"child": "Maya", "paragraph": "Maya tested bridge designs and wrote a clear explanation.", "source_email_id": "maya-bridges-1", "source_subject": "Willow class: building bridges", "source_email_num": 1, "source_quote": "Maya tested bridge designs with blocks."},
            {"child": "Leo", "paragraph": "Leo read aloud and used picture clues.", "source_email_id": "leo-reading-3", "source_subject": "Willow class: Leo reads aloud", "source_email_num": 3, "source_quote": "Leo read aloud to the group."},
        ],
        "events": [{"source_kind": "email", "source_ref": "logistics-4", "_source_binding_ref": "logistics-4", "source_email_id": "logistics-4", "source_subject": "Willow: forms and photo permission", "source_email_num": 4, "source_evidence": {"identity": "Return the field-trip form"}, "_source_quote_proof": "verified-source-quote", "source_quote": "", "task": "Return the field-trip form", "deadline": "2026-09-18"}],
        "action_items": [{"source_kind": "email", "source_ref": "logistics-4", "_source_binding_ref": "logistics-4", "gmail_id": "logistics-4", "source_subject": "Willow: forms and photo permission", "source_email_num": 4, "source_evidence": {"identity": "Return the field-trip form"}, "_source_quote_proof": "verified-source-quote", "source_quote": "", "task": "Return the field-trip form", "deadline": "2026-09-18"}],
    }


def _html(second=""):
    return """<article><section data-dn-classroom-opening="1"><div>From Maya’s classroom</div>Maya tested bridge designs and wrote a clear explanation.</section><section data-dn-classroom-opening="1"><div>From Leo’s classroom</div>Leo read aloud and used picture clues.</section><p>Return the field-trip form by Friday if it is not already returned. Send two family photos if still needed. Dismissal plan is permanent; email Ms. Chen about later changes. Office attendance and bus questions go to the office. Nurse medical questions go to the nurse.</p></article>""", second


def test_case_set_has_fixed_date_people_logistics_and_duplicate():
    assert isinstance(SYNTHETIC_EMAILS, list)
    assert all(item["message_id"] for item in SYNTHETIC_EMAILS)
    assert all(set(("message_id", "sender", "subject", "date", "body")) <= item.keys() for item in SYNTHETIC_EMAILS)
    assert all("14 Sep 2026" in item["date"] for item in SYNTHETIC_EMAILS)
    assert sum(item["message_id"] == "maya-bridges-1" for item in SYNTHETIC_EMAILS) == 2
    subjects = " ".join(item["subject"] for item in SYNTHETIC_EMAILS).lower()
    assert "bridge" in subjects and "read" in subjects and "welcome" in subjects
    copied = get_synthetic_emails()
    copied[0]["body"] = "changed"
    assert SYNTHETIC_EMAILS[0]["body"] != "changed"


def test_evaluator_accepts_complete_result():
    first, second = _html()
    checks = validate_result(_parsed(), first, second, receipt_count=3, decoded_ids=list(dict.fromkeys(item["message_id"] for item in get_synthetic_emails())))
    assert all(checks.values())


def test_evaluator_detects_missing_practical_fact():
    first, _ = _html()
    first = first.replace("two family photos", "family photos")
    checks = validate_result(_parsed(), first, second_html="", receipt_count=3, decoded_ids=["maya-bridges-1"])
    assert checks["photos_condition_preserved"] is False


def test_evaluator_detects_repeated_opening_and_duplicate_input():
    first, _ = _html()
    first += '<section data-dn-classroom-opening="1"><div>From Maya’s classroom</div>Repeated</section>'
    checks = validate_result(_parsed(), first, first, receipt_count=3, decoded_ids=["maya-bridges-1", "maya-bridges-1"])
    assert checks["one_grouped_opening_per_kid"] is False
    assert checks["second_opening_omitted"] is False
    assert checks["no_duplicate_input_rows"] is False


def test_evaluator_detects_dropped_learning_and_contact_facts():
    first, second = _html()
    # Since #508 only Maya's newest (writing) update is kept, so dropping the
    # writing words is what loses her learning.
    first = first.replace("wrote a clear explanation", "had a good day").replace("email Ms. Chen about later changes", "contact us")
    checks = validate_result(_parsed(), first, second, receipt_count=3, decoded_ids=[item["message_id"] for item in get_synthetic_emails()])
    assert checks["learning_topics_present"] is False
    assert checks["later_changes_contact_preserved"] is False


def test_form_condition_accepts_rendered_abbreviated_date_with_matching_deadline():
    first, second = _html()
    first = first.replace("by Friday", "by Fri, Sep 18")
    checks = validate_result(_parsed(), first, second, receipt_count=3, decoded_ids=list(dict.fromkeys(item["message_id"] for item in get_synthetic_emails())))
    assert checks["form_condition_preserved"] is True


def test_form_condition_rejects_missing_or_wrong_parsed_deadline():
    first, second = _html()
    first = first.replace("by Friday", "by Fri, Sep 18")
    parsed = _parsed()
    parsed["events"][0]["deadline"] = "2026-09-19"
    parsed["action_items"][0]["deadline"] = None
    checks = validate_result(parsed, first, second, receipt_count=3, decoded_ids=["one"])
    assert checks["form_condition_preserved"] is False
