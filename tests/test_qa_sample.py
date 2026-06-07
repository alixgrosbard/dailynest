"""
Tests for select_sample — the daily spot-check picks 8 digests, weighted
3 recently-modified + 3 recent signups + 2 tenured, deterministically (no
randomness, so a run is reproducible). Dedups across pools and backfills to
the target when a pool is short.
"""

from digest_qa import select_sample


class TestSelectSample:
    def test_full_pools_give_the_3_3_2_split(self):
        out = select_sample(
            modified=["m1", "m2", "m3", "m4"],
            new=["n1", "n2", "n3"],
            tenured=["t1", "t2", "t3"],
            n=8,
        )
        assert out == ["m1", "m2", "m3", "n1", "n2", "n3", "t1", "t2"]

    def test_dedups_a_user_in_two_pools(self):
        out = select_sample(
            modified=["a", "b", "c"],
            new=["a", "d", "e"],   # 'a' also recently modified
            tenured=["f", "g"],
            n=8,
        )
        assert out.count("a") == 1
        assert sorted(out) == ["a", "b", "c", "d", "e", "f", "g"]  # 7 unique

    def test_dedup_is_case_insensitive(self):
        out = select_sample(modified=["Becky@x.com"], new=["becky@x.com"],
                            tenured=[], n=8)
        assert len(out) == 1

    def test_short_pool_backfills_to_target(self):
        out = select_sample(
            modified=["m1"],
            new=["n1", "n2", "n3", "n4", "n5"],
            tenured=["t1", "t2", "t3", "t4"],
            n=8,
        )
        assert len(out) == 8
        assert "m1" in out

    def test_returns_all_when_fewer_than_target(self):
        out = select_sample(modified=["m1"], new=["n1"], tenured=["t1"], n=8)
        assert sorted(out) == ["m1", "n1", "t1"]

    def test_never_exceeds_target(self):
        out = select_sample(
            modified=[f"m{i}" for i in range(10)],
            new=[f"n{i}" for i in range(10)],
            tenured=[f"t{i}" for i in range(10)],
            n=8,
        )
        assert len(out) == 8
