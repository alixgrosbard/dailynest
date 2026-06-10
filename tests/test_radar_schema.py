"""Tests for the Radar entity store schema (Task 0.2).

Four tables: radar_items, observations, obs_links, capture_log.
TDD — this file was written before the schema was implemented.
"""

import pytest
import uuid


class TestRadarItemsTable:
    """Schema and CRUD for radar_items."""

    def test_add_and_get_radar_item_dated(self, temp_db):
        user_id = temp_db.create_user("parent@example.com", "g-1", "Parent")
        item_id = str(uuid.uuid4())
        result_id = temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='dated',
            title='Spring Concert',
            date='2026-06-15',
            time='18:00',
            kids=['Jack'],
            category='SCHOOL',
        )
        assert result_id == item_id
        item = temp_db.get_radar_item(item_id)
        assert item is not None
        assert item['item_id'] == item_id
        assert item['user_id'] == user_id
        assert item['kind'] == 'dated'
        assert item['title'] == 'Spring Concert'
        assert item['date'] == '2026-06-15'
        assert item['time'] == '18:00'
        assert item['status'] == 'active'
        assert item['category'] == 'SCHOOL'

    def test_add_radar_item_deadline(self, temp_db):
        user_id = temp_db.create_user("a@example.com", "g-2", "A")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='deadline',
            title='Return permission slip',
            date='2026-06-20',
        )
        item = temp_db.get_radar_item(item_id)
        assert item['kind'] == 'deadline'
        assert item['title'] == 'Return permission slip'
        assert item['end_date'] is None
        assert item['time'] is None

    def test_add_radar_item_dateless(self, temp_db):
        user_id = temp_db.create_user("b@example.com", "g-3", "B")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='dateless',
            title='Buy extra sunscreen',
        )
        item = temp_db.get_radar_item(item_id)
        assert item['kind'] == 'dateless'
        assert item['date'] is None

    def test_add_radar_item_with_household_id(self, temp_db):
        user_id = temp_db.create_user("c@example.com", "g-4", "C")
        hh_id = temp_db.insert_household(
            primary_user_id=user_id,
            billing_tier='individual',
            stripe_subscription_id=None,
            timezone='America/New_York',
            digest_time='07:00',
            digest_frequency='daily',
            digest_days='everyday',
        )
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            household_id=hh_id,
            kind='dated',
            title='Field Day',
            date='2026-06-18',
        )
        item = temp_db.get_radar_item(item_id)
        assert item['household_id'] == hh_id

    def test_kids_json_roundtrip(self, temp_db):
        user_id = temp_db.create_user("d@example.com", "g-5", "D")
        item_id = str(uuid.uuid4())
        kids = ['Mia', 'Leo']
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='dated',
            title='Swim meet',
            date='2026-07-01',
            kids=kids,
        )
        item = temp_db.get_radar_item(item_id)
        assert item['kids'] == kids

    def test_facets_json_roundtrip(self, temp_db):
        user_id = temp_db.create_user("e@example.com", "g-6", "E")
        item_id = str(uuid.uuid4())
        facets = [{'label': 'location', 'value': 'School gym', 'obs_id': None}]
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='dated',
            title='Assembly',
            date='2026-06-12',
            facets=facets,
        )
        item = temp_db.get_radar_item(item_id)
        assert item['facets'] == facets

    def test_null_kids_and_facets(self, temp_db):
        user_id = temp_db.create_user("f@example.com", "g-7", "F")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='dateless',
            title='TBD',
        )
        item = temp_db.get_radar_item(item_id)
        # Should come back as None or empty list — not a raw JSON string
        assert item['kids'] in (None, [])
        assert item['facets'] in (None, [])

    def test_get_radar_item_returns_none_for_missing(self, temp_db):
        assert temp_db.get_radar_item('no-such-id') is None

    def test_get_radar_items_for_user_returns_all(self, temp_db):
        user_id = temp_db.create_user("g@example.com", "g-8", "G")
        for i in range(3):
            temp_db.add_radar_item(
                item_id=str(uuid.uuid4()),
                user_id=user_id,
                kind='dated',
                title=f'Event {i}',
                date=f'2026-06-{10 + i:02d}',
            )
        items = temp_db.get_radar_items_for_user(user_id)
        assert len(items) == 3

    def test_get_radar_items_for_user_status_filter(self, temp_db):
        user_id = temp_db.create_user("h@example.com", "g-9", "H")
        active_id = str(uuid.uuid4())
        done_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=active_id, user_id=user_id, kind='dated',
            title='Active event', date='2026-06-10',
        )
        temp_db.add_radar_item(
            item_id=done_id, user_id=user_id, kind='deadline',
            title='Done task', date='2026-06-05',
        )
        temp_db.update_radar_item_status(done_id, 'done')

        active_items = temp_db.get_radar_items_for_user(user_id, status='active')
        assert len(active_items) == 1
        assert active_items[0]['item_id'] == active_id

        done_items = temp_db.get_radar_items_for_user(user_id, status='done')
        assert len(done_items) == 1
        assert done_items[0]['item_id'] == done_id

    def test_get_radar_items_for_user_no_cross_contamination(self, temp_db):
        uid1 = temp_db.create_user("u1@example.com", "g-u1", "U1")
        uid2 = temp_db.create_user("u2@example.com", "g-u2", "U2")
        temp_db.add_radar_item(
            item_id=str(uuid.uuid4()), user_id=uid1, kind='dated',
            title='U1 event', date='2026-06-10',
        )
        temp_db.add_radar_item(
            item_id=str(uuid.uuid4()), user_id=uid2, kind='dated',
            title='U2 event', date='2026-06-10',
        )
        assert len(temp_db.get_radar_items_for_user(uid1)) == 1
        assert len(temp_db.get_radar_items_for_user(uid2)) == 1

    def test_update_radar_item_status(self, temp_db):
        user_id = temp_db.create_user("i@example.com", "g-10", "I")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Soccer practice', date='2026-06-14',
        )
        temp_db.update_radar_item_status(item_id, 'dismissed', reason='not relevant')
        item = temp_db.get_radar_item(item_id)
        assert item['status'] == 'dismissed'
        assert item['status_reason'] == 'not relevant'
        assert item['updated_at'] is not None

    def test_update_radar_item_status_hidden(self, temp_db):
        user_id = temp_db.create_user("j@example.com", "g-11", "J")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dateless',
            title='Old notice',
        )
        temp_db.update_radar_item_status(item_id, 'hidden', reason='marketing_sender')
        item = temp_db.get_radar_item(item_id)
        assert item['status'] == 'hidden'
        assert item['status_reason'] == 'marketing_sender'

    def test_update_radar_item_fields(self, temp_db):
        user_id = temp_db.create_user("k@example.com", "g-12", "K")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Old title', date='2026-06-10',
        )
        temp_db.update_radar_item_fields(
            item_id,
            title='New title',
            date='2026-06-11',
            time='09:00',
            end_date='2026-06-12',
            kids=['Sam'],
            facets=[{'label': 'note', 'value': 'bring hat', 'obs_id': None}],
        )
        item = temp_db.get_radar_item(item_id)
        assert item['title'] == 'New title'
        assert item['date'] == '2026-06-11'
        assert item['time'] == '09:00'
        assert item['end_date'] == '2026-06-12'
        assert item['kids'] == ['Sam']
        assert item['facets'][0]['value'] == 'bring hat'
        assert item['updated_at'] is not None

    def test_update_radar_item_fields_partial_leaves_others_intact(self, temp_db):
        """Selective update: passing only title= must not touch date, kids, or facets."""
        user_id = temp_db.create_user("partial@example.com", "g-partial", "Partial")
        item_id = str(uuid.uuid4())
        original_kids = ['Mia', 'Leo']
        original_facets = [{'label': 'location', 'value': 'Gym', 'obs_id': None}]
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='dated',
            title='Old title',
            date='2026-06-20',
            time='10:00',
            end_date='2026-06-21',
            kids=original_kids,
            facets=original_facets,
        )
        temp_db.update_radar_item_fields(item_id, title='New title')
        item = temp_db.get_radar_item(item_id)
        assert item['title'] == 'New title'
        assert item['date'] == '2026-06-20'
        assert item['time'] == '10:00'
        assert item['end_date'] == '2026-06-21'
        assert item['kids'] == original_kids
        assert item['facets'] == original_facets

    def test_update_radar_item_fields_no_args_is_noop(self, temp_db):
        """Calling update_radar_item_fields with no field args leaves the row unchanged."""
        user_id = temp_db.create_user("noop@example.com", "g-noop", "Noop")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id,
            user_id=user_id,
            kind='dated',
            title='Unchanged title',
            date='2026-07-04',
        )
        before = temp_db.get_radar_item(item_id)
        temp_db.update_radar_item_fields(item_id)  # no args
        after = temp_db.get_radar_item(item_id)
        assert after['title'] == before['title']
        assert after['date'] == before['date']
        assert after['updated_at'] == before['updated_at']

    def test_radar_item_description_roundtrip(self, temp_db):
        user_id = temp_db.create_user("desc@example.com", "g-desc", "Desc")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Field Day', date='2026-06-18',
            description='Wear sneakers and sunscreen; lunch provided.',
        )
        item = temp_db.get_radar_item(item_id)
        assert item['description'] == 'Wear sneakers and sunscreen; lunch provided.'

    def test_radar_item_description_defaults_null(self, temp_db):
        user_id = temp_db.create_user("desc2@example.com", "g-desc2", "Desc2")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Assembly', date='2026-06-12',
        )
        item = temp_db.get_radar_item(item_id)
        assert item['description'] is None

    def test_update_radar_item_fields_description(self, temp_db):
        user_id = temp_db.create_user("desc3@example.com", "g-desc3", "Desc3")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Picnic', date='2026-06-16', description='Old details.',
        )
        temp_db.update_radar_item_fields(item_id, description='Much richer details.')
        item = temp_db.get_radar_item(item_id)
        assert item['description'] == 'Much richer details.'
        assert item['title'] == 'Picnic'          # untouched
        assert item['date'] == '2026-06-16'       # untouched

    def test_update_radar_item_fields_kind(self, temp_db):
        """Selective kind update (resolver upgrades dateless -> dated/deadline
        when an attach fills in a missing date)."""
        user_id = temp_db.create_user("kind@example.com", "g-kind", "Kind")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dateless',
            title="RSVP for Benny's party",
        )
        temp_db.update_radar_item_fields(item_id, kind='dated', date='2026-06-14')
        item = temp_db.get_radar_item(item_id)
        assert item['kind'] == 'dated'
        assert item['date'] == '2026-06-14'
        assert item['title'] == "RSVP for Benny's party"   # untouched

    def test_created_at_set_on_insert(self, temp_db):
        user_id = temp_db.create_user("l@example.com", "g-13", "L")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Any event', date='2026-06-10',
        )
        item = temp_db.get_radar_item(item_id)
        assert item['created_at'] is not None


class TestObservationsTable:
    """Schema and CRUD for observations (immutable provenance)."""

    def test_add_and_get_observation(self, temp_db):
        user_id = temp_db.create_user("obs@example.com", "g-obs1", "Obs")
        obs_id = str(uuid.uuid4())
        extracted = {'title': 'Field trip', 'date': '2026-06-20'}
        spans = [{'text': 'June 20', 'start': 10, 'end': 17}]
        result_id = temp_db.add_observation(
            obs_id=obs_id,
            user_id=user_id,
            source_email_id='gmail_abc123',
            doc_ref='body',
            extracted=extracted,
            spans=spans,
            parse_version=1,
        )
        assert result_id == obs_id
        obs = temp_db.get_observations_for_user(user_id)
        assert len(obs) == 1
        assert obs[0]['obs_id'] == obs_id
        assert obs[0]['source_email_id'] == 'gmail_abc123'
        assert obs[0]['doc_ref'] == 'body'
        assert obs[0]['extracted'] == extracted
        assert obs[0]['spans'] == spans
        assert obs[0]['parse_version'] == 1

    def test_observation_no_update_method(self, temp_db):
        """Immutability contract: Database has no update_observation method."""
        assert not hasattr(temp_db, 'update_observation')

    def test_observation_extracted_json_roundtrip(self, temp_db):
        user_id = temp_db.create_user("obs2@example.com", "g-obs2", "Obs2")
        obs_id = str(uuid.uuid4())
        extracted = {'title': 'Camp start', 'date': '2026-07-07', 'kids': ['Emma']}
        temp_db.add_observation(
            obs_id=obs_id,
            user_id=user_id,
            source_email_id='gmail_xyz',
            doc_ref='Camp Guide.pdf',
            extracted=extracted,
            spans=None,
            parse_version=2,
        )
        obs = temp_db.get_observations_for_user(user_id)
        assert obs[0]['extracted'] == extracted
        assert obs[0]['spans'] is None

    def test_get_observations_for_user_no_cross_contamination(self, temp_db):
        uid1 = temp_db.create_user("o1@example.com", "g-o1", "O1")
        uid2 = temp_db.create_user("o2@example.com", "g-o2", "O2")
        temp_db.add_observation(
            obs_id=str(uuid.uuid4()), user_id=uid1,
            source_email_id='em1', doc_ref='body',
            extracted={'title': 'E1'}, spans=None, parse_version=1,
        )
        assert len(temp_db.get_observations_for_user(uid1)) == 1
        assert len(temp_db.get_observations_for_user(uid2)) == 0

    def test_observation_created_at_set(self, temp_db):
        user_id = temp_db.create_user("obs3@example.com", "g-obs3", "Obs3")
        obs_id = str(uuid.uuid4())
        temp_db.add_observation(
            obs_id=obs_id, user_id=user_id,
            source_email_id='em2', doc_ref='body',
            extracted={}, spans=None, parse_version=1,
        )
        obs = temp_db.get_observations_for_user(user_id)
        assert obs[0]['created_at'] is not None

    def test_observation_doc_ref_attachment(self, temp_db):
        """doc_ref can be an attachment filename or fetched URL."""
        user_id = temp_db.create_user("obs4@example.com", "g-obs4", "Obs4")
        obs_id = str(uuid.uuid4())
        temp_db.add_observation(
            obs_id=obs_id, user_id=user_id,
            source_email_id='em3',
            doc_ref='https://drive.google.com/file/camp_guide.pdf',
            extracted={'title': 'Camp dates'}, spans=None, parse_version=1,
        )
        obs = temp_db.get_observations_for_user(user_id)
        assert obs[0]['doc_ref'] == 'https://drive.google.com/file/camp_guide.pdf'


class TestObsLinksTable:
    """Schema and CRUD for obs_links (observation → item linking)."""

    def _make_obs_and_item(self, temp_db, email_suffix='x'):
        user_id = temp_db.create_user(
            f"link{email_suffix}@example.com", f"g-lnk{email_suffix}", "Linker"
        )
        obs_id = str(uuid.uuid4())
        item_id = str(uuid.uuid4())
        temp_db.add_observation(
            obs_id=obs_id, user_id=user_id,
            source_email_id='em_link', doc_ref='body',
            extracted={'title': 'Some event'}, spans=None, parse_version=1,
        )
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Some event', date='2026-06-15',
        )
        return obs_id, item_id

    def test_add_obs_link_new_item(self, temp_db):
        obs_id, item_id = self._make_obs_and_item(temp_db, '1')
        link_id = str(uuid.uuid4())
        result_id = temp_db.add_obs_link(
            link_id=link_id,
            obs_id=obs_id,
            item_id=item_id,
            decision='new_item',
            confidence=1.0,
            decided_by='deterministic',
            guard_verdict=None,
        )
        assert result_id == link_id
        links = temp_db.get_obs_links_for_item(item_id)
        assert len(links) == 1
        lnk = links[0]
        assert lnk['link_id'] == link_id
        assert lnk['obs_id'] == obs_id
        assert lnk['item_id'] == item_id
        assert lnk['decision'] == 'new_item'
        assert lnk['confidence'] == 1.0
        assert lnk['decided_by'] == 'deterministic'
        assert lnk['guard_verdict'] is None

    def test_add_obs_link_attach_decision(self, temp_db):
        obs_id, item_id = self._make_obs_and_item(temp_db, '2')
        link_id = str(uuid.uuid4())
        temp_db.add_obs_link(
            link_id=link_id,
            obs_id=obs_id,
            item_id=item_id,
            decision='attach',
            confidence=0.85,
            decided_by='llm',
            guard_verdict='passed',
        )
        links = temp_db.get_obs_links_for_item(item_id)
        assert links[0]['decision'] == 'attach'
        assert links[0]['guard_verdict'] == 'passed'

    def test_add_obs_link_nest_decision(self, temp_db):
        obs_id, item_id = self._make_obs_and_item(temp_db, '3')
        link_id = str(uuid.uuid4())
        temp_db.add_obs_link(
            link_id=link_id,
            obs_id=obs_id,
            item_id=item_id,
            decision='nest',
            confidence=0.6,
            decided_by='deterministic',
            guard_verdict=None,
        )
        links = temp_db.get_obs_links_for_item(item_id)
        assert links[0]['decision'] == 'nest'

    def test_get_obs_links_for_item_empty(self, temp_db):
        assert temp_db.get_obs_links_for_item('no-such-item') == []

    def test_multiple_links_for_item(self, temp_db):
        """Multiple observations can link to the same item (e.g. follow-up emails)."""
        user_id = temp_db.create_user("multi@example.com", "g-multi", "Multi")
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(
            item_id=item_id, user_id=user_id, kind='dated',
            title='Recurring event', date='2026-06-15',
        )
        for i in range(3):
            obs_id = str(uuid.uuid4())
            temp_db.add_observation(
                obs_id=obs_id, user_id=user_id,
                source_email_id=f'em_{i}', doc_ref='body',
                extracted={'title': 'Recurring event'}, spans=None, parse_version=1,
            )
            temp_db.add_obs_link(
                link_id=str(uuid.uuid4()),
                obs_id=obs_id, item_id=item_id,
                decision='attach', confidence=0.9,
                decided_by='deterministic', guard_verdict=None,
            )
        links = temp_db.get_obs_links_for_item(item_id)
        assert len(links) == 3

    def test_obs_link_created_at_set(self, temp_db):
        obs_id, item_id = self._make_obs_and_item(temp_db, '4')
        link_id = str(uuid.uuid4())
        temp_db.add_obs_link(
            link_id=link_id, obs_id=obs_id, item_id=item_id,
            decision='new_item', confidence=1.0,
            decided_by='deterministic', guard_verdict=None,
        )
        links = temp_db.get_obs_links_for_item(item_id)
        assert links[0]['created_at'] is not None


class TestCaptureLogTable:
    """Schema and CRUD for capture_log."""

    def test_log_capture_captured(self, temp_db):
        user_id = temp_db.create_user("cap@example.com", "g-cap1", "Cap")
        log_id = str(uuid.uuid4())
        result_id = temp_db.log_capture(
            log_id=log_id,
            user_id=user_id,
            gmail_id='gmail_msg_1',
            sender='school@example.org',
            subject='Spring Concert Details',
            verdict='captured',
            tier='T1',
            reason=None,
        )
        assert result_id == log_id
        logs = temp_db.get_capture_log_for_user(user_id)
        assert len(logs) == 1
        row = logs[0]
        assert row['log_id'] == log_id
        assert row['user_id'] == user_id
        assert row['gmail_id'] == 'gmail_msg_1'
        assert row['sender'] == 'school@example.org'
        assert row['subject'] == 'Spring Concert Details'
        assert row['verdict'] == 'captured'
        assert row['tier'] == 'T1'
        assert row['reason'] is None

    def test_log_capture_dropped(self, temp_db):
        user_id = temp_db.create_user("cap2@example.com", "g-cap2", "Cap2")
        log_id = str(uuid.uuid4())
        temp_db.log_capture(
            log_id=log_id,
            user_id=user_id,
            gmail_id='gmail_msg_2',
            sender='promo@retailer.com',
            subject='20% off sale',
            verdict='dropped',
            tier='T2',
            reason='marketing_sender',
        )
        logs = temp_db.get_capture_log_for_user(user_id)
        assert logs[0]['verdict'] == 'dropped'
        assert logs[0]['reason'] == 'marketing_sender'

    def test_get_capture_log_verdict_filter_captured(self, temp_db):
        user_id = temp_db.create_user("cap3@example.com", "g-cap3", "Cap3")
        temp_db.log_capture(
            log_id=str(uuid.uuid4()), user_id=user_id,
            gmail_id='gm1', sender='s1@s.com', subject='Captured one',
            verdict='captured', tier='T1', reason=None,
        )
        temp_db.log_capture(
            log_id=str(uuid.uuid4()), user_id=user_id,
            gmail_id='gm2', sender='s2@s.com', subject='Dropped one',
            verdict='dropped', tier='T3', reason='promo',
        )
        captured = temp_db.get_capture_log_for_user(user_id, verdict='captured')
        assert len(captured) == 1
        assert captured[0]['subject'] == 'Captured one'

        dropped = temp_db.get_capture_log_for_user(user_id, verdict='dropped')
        assert len(dropped) == 1
        assert dropped[0]['subject'] == 'Dropped one'

    def test_get_capture_log_limit(self, temp_db):
        user_id = temp_db.create_user("cap4@example.com", "g-cap4", "Cap4")
        for i in range(5):
            temp_db.log_capture(
                log_id=str(uuid.uuid4()), user_id=user_id,
                gmail_id=f'gm_{i}', sender='s@s.com', subject=f'Email {i}',
                verdict='captured', tier='T1', reason=None,
            )
        logs = temp_db.get_capture_log_for_user(user_id, limit=3)
        assert len(logs) == 3

    def test_get_capture_log_no_cross_contamination(self, temp_db):
        uid1 = temp_db.create_user("cl1@example.com", "g-cl1", "CL1")
        uid2 = temp_db.create_user("cl2@example.com", "g-cl2", "CL2")
        temp_db.log_capture(
            log_id=str(uuid.uuid4()), user_id=uid1,
            gmail_id='gm_cl1', sender='s@s.com', subject='For user 1',
            verdict='captured', tier='T1', reason=None,
        )
        assert len(temp_db.get_capture_log_for_user(uid1)) == 1
        assert len(temp_db.get_capture_log_for_user(uid2)) == 0

    def test_capture_log_created_at_set(self, temp_db):
        user_id = temp_db.create_user("cap5@example.com", "g-cap5", "Cap5")
        temp_db.log_capture(
            log_id=str(uuid.uuid4()), user_id=user_id,
            gmail_id='gm_ts', sender='s@s.com', subject='With ts',
            verdict='captured', tier='T1', reason=None,
        )
        logs = temp_db.get_capture_log_for_user(user_id)
        assert logs[0]['created_at'] is not None

    def test_capture_log_null_sender_and_subject(self, temp_db):
        """sender/subject may be NULL when metadata isn't yet fetched."""
        user_id = temp_db.create_user("cap6@example.com", "g-cap6", "Cap6")
        temp_db.log_capture(
            log_id=str(uuid.uuid4()), user_id=user_id,
            gmail_id='gm_null', sender=None, subject=None,
            verdict='dropped', tier='T0', reason='before_fetch',
        )
        logs = temp_db.get_capture_log_for_user(user_id)
        assert logs[0]['sender'] is None
        assert logs[0]['subject'] is None
