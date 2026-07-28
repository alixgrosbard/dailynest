"""The camp-nudge dismiss route + token still round-trip after the digest
callout cards were deleted.

The 'add your camps' top-of-digest CALLOUT (_v2_render_camp_top_callout) was
DELETED 2026-07-28 with the rest of the growth/education callout family — zero
growth cards in the digest (founder). The signed dismiss route/token are kept
as harmless plumbing (fail-closed on a bad token), so those tests remain.
"""
from datetime import datetime

from digest_sender import DigestSender


def _sender(temp_db, uid):
    s = DigestSender.__new__(DigestSender)
    s.db = temp_db
    s.user_id = uid
    s.base_url = "https://dailynest.io"
    return s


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
