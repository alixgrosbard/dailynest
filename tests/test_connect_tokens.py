"""Connect-token storage layer (2026-07-31, email-first signup foundation).

The mailed "connect your Gmail" link is the one credential in this product
that arrives in a parent's inbox, so it gets adversarial tests, not
happy-path ones. The properties that matter:

  1. The raw token is never written to the database.
  2. Expired, revoked, consumed, and garbage tokens grant nothing.
  3. Verification consumes nothing (mail clients prefetch links).
  4. A link is bound to the account it was minted for, and there is no way
     to point it at a different one.
"""

from datetime import datetime, timedelta

import pytest


def _mk_user(db, email="parent@example.com"):
    return db.create_user(email, "g-" + email, "Parent")


class TestHashOnlyStorage:
    def test_raw_token_is_never_stored(self, temp_db):
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        with temp_db._connection() as conn:
            rows = conn.execute("SELECT * FROM connect_tokens").fetchall()
        assert len(rows) == 1
        # Every column of the stored row, stringified. The raw token must not
        # appear in any of them.
        blob = " ".join(str(v) for v in rows[0])
        assert raw not in blob
        assert raw

    def test_stored_value_is_the_sha256(self, temp_db):
        import hashlib
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        expected = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with temp_db._connection() as conn:
            stored = conn.execute(
                "SELECT token_hash FROM connect_tokens").fetchone()[0]
        assert stored == expected

    def test_a_dump_of_the_table_yields_no_working_link(self, temp_db):
        """The whole point of hashing: someone holding every stored value
        cannot verify their way in with any of them."""
        uid = _mk_user(temp_db)
        temp_db.mint_connect_token(uid)
        with temp_db._connection() as conn:
            row = conn.execute(
                "SELECT * FROM connect_tokens").fetchone()
        for value in row:
            if value is None:
                continue
            assert temp_db.verify_connect_token(str(value)) is None


class TestVerification:
    def test_fresh_token_verifies_to_its_own_user(self, temp_db):
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        assert temp_db.verify_connect_token(raw) == uid

    def test_garbage_grants_nothing(self, temp_db):
        _mk_user(temp_db)
        for junk in ("", None, "not-a-token", "x" * 200, "../../etc/passwd",
                     "' OR 1=1 --"):
            assert temp_db.verify_connect_token(junk) is None

    def test_expired_grants_nothing(self, temp_db):
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        past = (datetime.utcnow() - timedelta(minutes=1)).strftime(
            '%Y-%m-%d %H:%M:%S')
        with temp_db._connection() as conn:
            conn.execute("UPDATE connect_tokens SET expires_at = ?", (past,))
        assert temp_db.verify_connect_token(raw) is None

    def test_unparseable_expiry_grants_nothing(self, temp_db):
        """A token whose lifetime we can't read is one we can't vouch for.
        Fails CLOSED, unlike the pair-invite path which treats an unparseable
        expiry as non-expiring."""
        if type(temp_db).__name__ == 'PostgresDatabase':
            # expires_at is a TIMESTAMP column there: the database itself
            # refuses text it cannot read ("whenever"), which is a stronger
            # form of the same guarantee, and nothing in the app writes the
            # column except mint_connect_token with a computed datetime.
            pytest.skip('a Postgres timestamp column cannot hold an '
                        'unparseable expiry')
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        with temp_db._connection() as conn:
            conn.execute("UPDATE connect_tokens SET expires_at = 'whenever'")
        assert temp_db.verify_connect_token(raw) is None

    def test_revoked_grants_nothing(self, temp_db):
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        assert temp_db.revoke_connect_tokens_for_user(uid) == 1
        assert temp_db.verify_connect_token(raw) is None

    def test_consumed_grants_nothing(self, temp_db):
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        assert temp_db.consume_connect_token(raw) is True
        assert temp_db.verify_connect_token(raw) is None

    def test_ttl_is_seven_days(self, temp_db):
        """Not fifteen minutes. A parent who signs up on her phone often
        finishes after bedtime."""
        uid = _mk_user(temp_db)
        temp_db.mint_connect_token(uid)
        with temp_db._connection() as conn:
            expires = conn.execute(
                "SELECT expires_at FROM connect_tokens").fetchone()[0]
        delta = datetime.strptime(str(expires)[:19], '%Y-%m-%d %H:%M:%S') \
            - datetime.utcnow()
        assert timedelta(days=6, hours=23) < delta <= timedelta(days=7)


class TestVerifyDoesNotConsume:
    def test_repeated_verification_keeps_working(self, temp_db):
        """Gmail and Apple Mail prefetch links to build previews. A one-shot
        GET would be burned before the parent ever taps it."""
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        for _ in range(5):
            assert temp_db.verify_connect_token(raw) == uid
        assert temp_db.fetch_connect_token(raw)['consumed_at'] is None


class TestAccountBinding:
    def test_a_link_for_a_cannot_resolve_to_b(self, temp_db):
        a = _mk_user(temp_db, "a@example.com")
        b = _mk_user(temp_db, "b@example.com")
        raw_a = temp_db.mint_connect_token(a)
        raw_b = temp_db.mint_connect_token(b)
        assert temp_db.verify_connect_token(raw_a) == a
        assert temp_db.verify_connect_token(raw_b) == b
        assert temp_db.verify_connect_token(raw_a) != b

    def test_verify_takes_no_account_argument(self, temp_db):
        """Structural proof that a caller cannot aim a link at an account:
        the account is derived from the token and nothing else. If this
        signature ever grows a user_id/email parameter, that is the moment
        the binding stops being enforced by construction."""
        import inspect
        params = list(inspect.signature(
            type(temp_db).verify_connect_token).parameters)
        assert params == ['self', 'raw_token']


class TestMintingRevokesPriorLinks:
    def test_a_new_link_does_not_kill_the_old_one(self, temp_db):
        """INVERTED 2026-08-03, after the founder hit the loop live.

        Revoke-on-mint meant two sends seconds apart produced identical
        emails in one Gmail thread where only the newest link worked;
        tapping any older one showed "expired" with a resend button, and
        every resend added another identical email while killing the rest.
        All live links attach the same account and die together at attach
        (see test_attach below), so multiple live links cost nothing."""
        uid = _mk_user(temp_db)
        first = temp_db.mint_connect_token(uid)
        second = temp_db.mint_connect_token(uid)
        assert temp_db.verify_connect_token(first) == uid
        assert temp_db.verify_connect_token(second) == uid

    def test_attach_still_kills_every_other_live_link(self, temp_db):
        """The property that actually matters: once ANY link is used, the
        rest die. auth._handle_connect_callback consumes the used token then
        calls revoke_connect_tokens_for_user; this pins the DB half."""
        uid = _mk_user(temp_db)
        first = temp_db.mint_connect_token(uid)
        second = temp_db.mint_connect_token(uid)
        assert temp_db.consume_connect_token(second) is True
        temp_db.revoke_connect_tokens_for_user(uid)
        assert temp_db.verify_connect_token(first) is None
        assert temp_db.verify_connect_token(second) is None

    def test_minting_for_one_user_leaves_another_alone(self, temp_db):
        a = _mk_user(temp_db, "a@example.com")
        b = _mk_user(temp_db, "b@example.com")
        raw_a = temp_db.mint_connect_token(a)
        temp_db.mint_connect_token(b)
        temp_db.mint_connect_token(b)
        assert temp_db.verify_connect_token(raw_a) == a

    def test_minting_does_not_resurrect_a_consumed_token(self, temp_db):
        uid = _mk_user(temp_db)
        first = temp_db.mint_connect_token(uid)
        temp_db.consume_connect_token(first)
        temp_db.mint_connect_token(uid)
        assert temp_db.verify_connect_token(first) is None
        assert temp_db.fetch_connect_token(first)['consumed_at'] is not None

    def test_tokens_are_unique_across_mints(self, temp_db):
        uid = _mk_user(temp_db)
        seen = {temp_db.mint_connect_token(uid) for _ in range(25)}
        assert len(seen) == 25

    def test_mint_requires_a_user(self, temp_db):
        with pytest.raises(ValueError):
            temp_db.mint_connect_token(None)


class TestConsume:
    def test_consume_is_single_winner(self, temp_db):
        """Two racing OAuth callbacks must not both claim one link."""
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        assert temp_db.consume_connect_token(raw) is True
        assert temp_db.consume_connect_token(raw) is False

    def test_consume_refuses_a_revoked_token(self, temp_db):
        uid = _mk_user(temp_db)
        raw = temp_db.mint_connect_token(uid)
        temp_db.revoke_connect_tokens_for_user(uid)
        assert temp_db.consume_connect_token(raw) is False

    def test_consume_of_garbage_is_false_not_an_error(self, temp_db):
        assert temp_db.consume_connect_token("nope") is False
        assert temp_db.consume_connect_token(None) is False


class TestRevokeAll:
    def test_revoke_is_idempotent(self, temp_db):
        uid = _mk_user(temp_db)
        temp_db.mint_connect_token(uid)
        assert temp_db.revoke_connect_tokens_for_user(uid) == 1
        assert temp_db.revoke_connect_tokens_for_user(uid) == 0

    def test_revoke_with_no_user_is_zero(self, temp_db):
        assert temp_db.revoke_connect_tokens_for_user(None) == 0
        assert temp_db.revoke_connect_tokens_for_user("") == 0
