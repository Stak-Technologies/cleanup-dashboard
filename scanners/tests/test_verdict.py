import json

from conftest import write_config

from cleanup_scan import jobs
from cleanup_scan.verdict import compile_noise, is_noise


def test_noise_table():
    assert is_noise("node_modules/x")
    assert not is_noise("apps/android/app/build.gradle.kts")
    assert is_noise("AGENTS.md")
    assert is_noise(".gradle/x")
    assert not is_noise("ledger.jsonl.lock")
    assert is_noise("ledger.jsonl.lock", compile_noise([r"ledger\.jsonl\.lock"]))
    assert not is_noise("src/app.ts")


def verdicts(out):
    return {i["name"]: i["verdict"] for i in json.loads((out / "worktrees.json").read_text())["items"]}


def test_prune_gate_never_relaxed_cold_or_warm(tmp_path, repo_rw):
    config, out = write_config(tmp_path, repo_rw), tmp_path / "out"
    never = ("app-dirty", "app-unique-ignored", "app-symlinked-into", "app-ahead-local")
    assert jobs.run_scan("worktrees", config, out) == 0
    cold = verdicts(out)
    assert jobs.run_scan("worktrees", config, out) == 0
    warm = verdicts(out)
    stats = json.loads((out / "worktrees.json").read_text())["stats"]
    assert stats["reused"] == stats["total"] > 0
    for name in never:
        assert cold[name] != "prune" and warm[name] != "prune", name
    assert cold == warm


def test_cached_legacy_verdict_still_follows_the_worktree_age(tmp_path, monkeypatch):
    """The legacy verdict is cached by age, not by date; moving the clock must still move keep -> flag.
    mock-justification: the clock, so the test does not wait a week."""
    import datetime

    import proof_fixtures as pf
    from fixtures import commit

    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    commit(p, "x.txt", "x\n", "local work")
    config, out = pf.config([f], tmp_path), tmp_path / "out"
    real_today = datetime.date.today()

    def scan_on(day):
        class Day(datetime.date):
            @classmethod
            def today(cls):
                return cls(day.year, day.month, day.day)
        monkeypatch.setattr(datetime, "date", Day)
        try:
            assert jobs.run_scan("worktrees", config, out) == 0
        finally:
            monkeypatch.undo()
        doc = json.loads((out / "worktrees.json").read_text())
        [row] = doc["items"]
        return row["verdict"], row["evidence"], doc["stats"]

    assert scan_on(real_today)[0] == "keep"
    verdict, evidence, stats = scan_on(real_today + datetime.timedelta(days=3))
    assert verdict == "keep" and evidence.endswith("touched 3d ago.")
    assert stats["reused"] == stats["total"] == 1
    verdict, evidence, stats = scan_on(real_today + datetime.timedelta(days=30))
    assert verdict == "flag"
    assert stats["reused"] == stats["total"] == 1
