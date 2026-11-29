import json

from cleanup_scan import cache


def test_same_facts_reuse_and_any_change_rescans(tmp_path):
    parts = {"head": "a" * 40, "index": 1.0, "trunk": "b" * 40, "folder": 2.0}
    fp = cache.fingerprint(**parts)
    cache.save(tmp_path / "c.json", {"k": {"fp": fp, "data": {"x": 1}}})
    loaded = cache.load(tmp_path / "c.json")
    assert not cache.needs_rescan(loaded, "k", cache.fingerprint(**dict(parts)))
    for key, value in (("head", "c" * 40), ("index", 1.5), ("trunk", "d" * 40), ("folder", 3.0)):
        assert cache.needs_rescan(loaded, "k", cache.fingerprint(**{**parts, key: value})), key
    assert cache.needs_rescan(loaded, "other", fp)


def test_older_schema_means_full_rescan(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"schema": cache.SCHEMA_VERSION - 1, "items": {"k": {"fp": "x", "data": 1}}}))
    assert cache.load(path) == {}


def test_corrupt_cache_means_full_rescan_without_crash(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("{{{ not json")
    assert cache.load(path) == {}
    path.write_text(json.dumps({"schema": cache.SCHEMA_VERSION, "items": {"k": "not a dict"}}))
    assert cache.needs_rescan(cache.load(path), "k", "x")


def test_cached_counts_reuse(tmp_path):
    first = cache.Cached(tmp_path / "c.json")
    assert first.get("k", "fp1", lambda: 1) == 1
    first.save()
    second = cache.Cached(tmp_path / "c.json")
    assert second.get("k", "fp1", lambda: 2) == 1 and second.get("j", "fp", lambda: 3) == 3
    assert second.stats() == {"total": 2, "reused": 1}
