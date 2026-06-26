"""Top-of-digest 'add your camps' banner + its auto-hide / dismiss / tracking.

Mirrors the existing zero-kids 'add your kids' nudge. Shows when a household
HAS kids but NO camp logged; vanishes the moment any kid gets a camp (self-serve
or a reply you enter) or the parent dismisses it (snoozed 14 days).
"""
from datetime import datetime

from digest_sender import DigestSender


def _sender(temp_db, uid):
    s = DigestSender.__new__(DigestSender)
    s.db = temp_db
    s.user_id = uid
    s.base_url = "https://dailynest.io"
    return s


class TestCampBannerGating:
    def test_retired_returns_empty_even_when_kids_no_camp(self, temp_db):
        # RETIRED 2026-06-26 (founder: remove the top tip/nudge banners). The
        # camp top callout is now always empty, even for the kids-but-no-camp
        # case it used to target. To restore, remove the early return in
        # _v2_render_camp_top_callout.
        uid = temp_db.create_user("cb@x.com", "g-cb", "CB")
        temp_db.add_child(uid, "Jack")  # a kid, no camp
        assert _sender(temp_db, uid)._v2_render_camp_top_callout() == ''

    def test_hidden_when_no_kids(self, temp_db):
        # The zero-kids 'add your kids' nudge owns that case; camp nudge stays quiet.
        uid = temp_db.create_user("cb2@x.com", "g-cb2", "CB2")
        assert _sender(temp_db, uid)._v2_render_camp_top_callout() == ""

    def test_hidden_when_a_kid_already_has_a_camp(self, temp_db):
        uid = temp_db.create_user("cb3@x.com", "g-cb3", "CB3")
        temp_db.add_child(uid, "Addie",
                          programs=[{"name": "Camp Vega", "type": "sleepaway"}])
        assert _sender(temp_db, uid)._v2_render_camp_top_callout() == ""

    def test_hidden_when_recently_dismissed(self, temp_db):
        uid = temp_db.create_user("cb4@x.com", "g-cb4", "CB4")
        temp_db.add_child(uid, "Bo")
        temp_db.update_user(uid, camp_nudge_dismissed_at=datetime.now().isoformat())
        assert _sender(temp_db, uid)._v2_render_camp_top_callout() == ""


class TestCampNudgeDismissRoute:
    def test_camp_dismiss_sets_flag(self, app, temp_db):
        from web_server import dismiss_digest_nudge
        from digest_sender import signed_nudge_dismiss_url
        uid = temp_db.create_user("dn@x.com", "g-dn", "DN")
        token = signed_nudge_dismiss_url("https://dailynest.io", uid, "camp").split("&t=")[1]
        with app.test_request_context(f"/digest/nudge/camp/dismiss?u={uid}&t={token}",
                                      method="GET"):
            dismiss_digest_nudge("camp")
        assert temp_db.get_user(uid)["camp_nudge_dismissed_at"]

    def test_bad_token_does_not_dismiss(self, app, temp_db):
        from web_server import dismiss_digest_nudge
        uid = temp_db.create_user("dn2@x.com", "g-dn2", "DN2")
        with app.test_request_context(f"/digest/nudge/camp/dismiss?u={uid}&t=bogus",
                                      method="GET"):
            dismiss_digest_nudge("camp")
        assert not temp_db.get_user(uid).get("camp_nudge_dismissed_at")


class TestProgramsUpdatedAt:
    def test_stamped_when_programs_added(self, temp_db):
        uid = temp_db.create_user("pu@x.com", "g-pu", "PU")
        temp_db.add_child(uid, "Addie",
                          programs=[{"name": "Camp Vega", "type": "sleepaway"}])
        assert temp_db.get_user_children(uid)[0].get("programs_updated_at")

    def test_not_stamped_without_programs(self, temp_db):
        uid = temp_db.create_user("pu2@x.com", "g-pu2", "PU2")
        temp_db.add_child(uid, "Jack")
        assert not temp_db.get_user_children(uid)[0].get("programs_updated_at")
