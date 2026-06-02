"""Typed per-kid programs (camps, classes, sports, etc.).

children.programs is a JSON list of {name, type}. To keep the existing camp
-> kid attribution and the camp link-reader working unchanged, children.camp
is DERIVED on write from the camp-type rows (sleepaway + day_camp) only.
"""


class TestChildPrograms:
    PROGS = [
        {"name": "Camp Vega", "type": "sleepaway"},
        {"name": "Asphalt Green", "type": "day_camp"},
        {"name": "Ballet", "type": "class"},
        {"name": "Soccer", "type": "sports_league_team"},
    ]

    def test_add_child_persists_programs(self, temp_db):
        uid = temp_db.create_user("p@x.com", "g-p", "P")
        temp_db.add_child(uid, "Addie", programs=self.PROGS)
        got = temp_db.get_user_children(uid)[0]["programs"]
        assert got == self.PROGS

    def test_camp_derived_from_camp_type_rows_only(self, temp_db):
        uid = temp_db.create_user("p2@x.com", "g-p2", "P2")
        temp_db.add_child(uid, "Addie", programs=self.PROGS)
        camp = temp_db.get_user_children(uid)[0]["camp"]
        assert "Camp Vega" in camp and "Asphalt Green" in camp     # sleepaway + day_camp
        assert "Ballet" not in camp and "Soccer" not in camp        # class + sports excluded

    def test_update_child_sets_programs_and_rederives_camp(self, temp_db):
        uid = temp_db.create_user("p3@x.com", "g-p3", "P3")
        cid = temp_db.add_child(uid, "Bo")
        temp_db.update_child(cid, programs=[{"name": "Frost Valley", "type": "sleepaway"}])
        c = temp_db.get_user_children(uid)[0]
        assert c["programs"] == [{"name": "Frost Valley", "type": "sleepaway"}]
        assert c["camp"] == "Frost Valley"

    def test_clearing_programs_clears_derived_camp(self, temp_db):
        uid = temp_db.create_user("p4@x.com", "g-p4", "P4")
        cid = temp_db.add_child(uid, "Cy", programs=[{"name": "Camp X", "type": "day_camp"}])
        assert temp_db.get_user_children(uid)[0]["camp"] == "Camp X"
        temp_db.update_child(cid, programs=[])
        c = temp_db.get_user_children(uid)[0]
        assert not c.get("camp")
        assert c["programs"] == []

    def test_no_programs_leaves_legacy_camp_param_working(self, temp_db):
        # Back-compat: callers that still pass camp= (no programs) are unchanged.
        uid = temp_db.create_user("p5@x.com", "g-p5", "P5")
        temp_db.add_child(uid, "Dee", camp="Legacy Camp")
        assert temp_db.get_user_children(uid)[0]["camp"] == "Legacy Camp"


class TestProgramRowParsing:
    def test_parse_helper_zips_and_drops_blank_rows(self):
        from web_server import _parse_program_rows
        from werkzeug.datastructures import MultiDict
        form = MultiDict([
            ("program_name_0", "Camp Vega"), ("program_type_0", "sleepaway"),
            ("program_name_1", "Ballet"), ("program_type_1", "class"),
            ("program_name_2", ""), ("program_type_2", "other"),  # blank name dropped
        ])
        assert _parse_program_rows(form) == [
            {"name": "Camp Vega", "type": "sleepaway"},
            {"name": "Ballet", "type": "class"},
        ]

    def test_parse_helper_coerces_unknown_type(self):
        from web_server import _parse_program_rows
        from werkzeug.datastructures import MultiDict
        form = MultiDict([("program_name_0", "X"), ("program_type_0", "bogus")])
        assert _parse_program_rows(form) == [{"name": "X", "type": "other"}]


class TestProgramRoutes:
    def test_settings_add_child_saves_programs(self, app, temp_db):
        from flask import session
        from web_server import settings_children
        uid = temp_db.create_user("sp@x.com", "g-sp", "SP")
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        with app.test_request_context(
            "/settings/children", method="POST",
            data={"name": "Addie",
                  "program_name_0": "Camp Vega", "program_type_0": "sleepaway",
                  "program_name_1": "Ballet", "program_type_1": "class"}):
            session["user_id"] = uid
            settings_children()
        c = temp_db.get_user_children(uid)[0]
        assert {"name": "Camp Vega", "type": "sleepaway"} in c["programs"]
        assert c["camp"] == "Camp Vega"  # derived; class excluded

    def test_update_child_saves_programs(self, app, temp_db):
        from flask import session
        from web_server import update_child
        uid = temp_db.create_user("up@x.com", "g-up", "UP")
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        cid = temp_db.add_child(uid, "Bo")
        with app.test_request_context(
            f"/settings/children/{cid}/update", method="POST",
            data={"name": "Bo",
                  "program_name_0": "Frost Valley", "program_type_0": "sleepaway"}):
            session["user_id"] = uid
            update_child(cid)
        c = temp_db.get_user_children(uid)[0]
        assert c["programs"] == [{"name": "Frost Valley", "type": "sleepaway"}]
        assert c["camp"] == "Frost Valley"

    def test_onboard_children_saves_programs(self, app, temp_db):
        from flask import session
        from web_server import onboard_children
        uid = temp_db.create_user("op@x.com", "g-op", "OP")
        with app.test_request_context(
            "/onboard/children", method="POST",
            data={"name": "Maya",
                  "program_name_0": "Asphalt Green", "program_type_0": "day_camp"}):
            session["user_id"] = uid
            onboard_children()
        c = temp_db.get_user_children(uid)[0]
        assert c["programs"] == [{"name": "Asphalt Green", "type": "day_camp"}]
        assert c["camp"] == "Asphalt Green"


class TestLegacyCampBackfill:
    def _make_legacy_child(self, temp_db, uid, name, camp):
        """A pre-migration kid: camp set, programs NULL (what add_child used
        to write before typed programs existed)."""
        cid = temp_db.add_child(uid, name)
        with temp_db._connection() as conn:
            conn.execute("UPDATE children SET camp = ?, programs = NULL WHERE id = ?",
                         (camp, cid))
            conn.commit()
        return cid

    def test_backfills_each_camp_name_as_day_camp(self, temp_db):
        uid = temp_db.create_user("bf@x.com", "g-bf", "BF")
        self._make_legacy_child(temp_db, uid, "Addie", "Camp Vega, Asphalt Green")
        temp_db.backfill_child_programs_from_camp()
        progs = temp_db.get_user_children(uid)[0]["programs"]
        assert {"name": "Camp Vega", "type": "day_camp"} in progs
        assert {"name": "Asphalt Green", "type": "day_camp"} in progs

    def test_skips_children_that_already_have_programs(self, temp_db):
        uid = temp_db.create_user("bf2@x.com", "g-bf2", "BF2")
        temp_db.add_child(uid, "Bo", programs=[{"name": "Frost Valley", "type": "sleepaway"}])
        temp_db.backfill_child_programs_from_camp()
        assert temp_db.get_user_children(uid)[0]["programs"] == [
            {"name": "Frost Valley", "type": "sleepaway"}]

    def test_legacy_camp_survives_a_noop_edit_after_backfill(self, temp_db):
        # The regression this guards: opening + saving a legacy kid's form
        # must not wipe their camp. Post-backfill the row exists, so the form
        # round-trips it instead of clearing.
        uid = temp_db.create_user("bf3@x.com", "g-bf3", "BF3")
        cid = self._make_legacy_child(temp_db, uid, "Cy", "Camp Wildwood")
        temp_db.backfill_child_programs_from_camp()
        progs = temp_db.get_user_children(uid)[0]["programs"]
        temp_db.update_child(cid, programs=progs)  # simulate the form re-submitting them
        assert temp_db.get_user_children(uid)[0]["camp"] == "Camp Wildwood"


class TestProgramFormRender:
    def test_settings_add_form_has_program_rows_and_pills(self, app, temp_db):
        from flask import session
        from web_server import settings_children
        uid = temp_db.create_user("rf@x.com", "g-rf", "RF")
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        with app.test_request_context("/settings/children", method="GET"):
            session["user_id"] = uid
            res = settings_children()
        html = res if isinstance(res, str) else res.get_data(as_text=True)
        assert 'name="program_name_0"' in html
        assert 'value="sleepaway"' in html
        assert 'Sports League/Team' in html  # the renamed category label

    def test_settings_edit_form_prefills_existing_programs(self, app, temp_db):
        from flask import session
        from web_server import settings_children
        uid = temp_db.create_user("rf2@x.com", "g-rf2", "RF2")
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        temp_db.add_child(uid, "Addie",
                          programs=[{"name": "Camp Vega", "type": "sleepaway"}])
        with app.test_request_context("/settings/children", method="GET"):
            session["user_id"] = uid
            res = settings_children()
        html = res if isinstance(res, str) else res.get_data(as_text=True)
        assert "Camp Vega" in html  # name prefilled in the row

    def test_onboard_form_has_program_rows(self, app, temp_db):
        from flask import session
        from web_server import onboard_children
        uid = temp_db.create_user("rf3@x.com", "g-rf3", "RF3")
        with app.test_request_context("/onboard/children", method="GET"):
            session["user_id"] = uid
            res = onboard_children()
        html = res if isinstance(res, str) else res.get_data(as_text=True)
        assert 'name="program_name_0"' in html
        assert 'Sleepaway' in html

    def test_collapsed_summary_lists_programs(self, app, temp_db):
        # The at-a-glance child summary (not the edit form) shows the camps the
        # parent added, formatted "Name (Type)".
        from flask import session
        from web_server import settings_children
        uid = temp_db.create_user("sum@x.com", "g-sum", "S")
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        temp_db.add_child(uid, "Addie",
                          programs=[{"name": "Camp Vega", "type": "sleepaway"}])
        with app.test_request_context("/settings/children", method="GET"):
            session["user_id"] = uid
            res = settings_children()
        html = res if isinstance(res, str) else res.get_data(as_text=True)
        assert "Camp Vega (Sleepaway)" in html  # summary-specific format
