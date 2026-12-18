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


def _git(cwd, *args):
    import subprocess
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path):
    repo = tmp_path / "canon"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "staging")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("a\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    return repo


def test_env_file_with_a_key_only_here_is_unique_data(tmp_path):
    from cleanup_scan.verdict import inspect
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text(".env*\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "ignore env")
    (repo / ".env").write_text("SHARED=1\n")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "f/x", str(wt))
    (wt / ".env.local").write_text("SHARED=1\nSLACK_URL=secret\n")
    dirty, extra = inspect(str(wt), str(repo))
    assert dirty == [] and len(extra) == 1 and "SLACK_URL" in extra[0] and "SHARED" not in extra[0]
    (wt / ".env.local").write_text("SHARED=1\n")
    assert inspect(str(wt), str(repo)) == ([], [])


def test_merge_only_history_counts_as_merged(tmp_path):
    from cleanup_scan.verdict import merge_is_noop
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "f/merge")
    (repo / "b.txt").write_text("b\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "b")
    _git(repo, "checkout", "-q", "staging")
    _git(repo, "merge", "-q", "--squash", "f/merge")
    _git(repo, "commit", "-qm", "squash")
    assert merge_is_noop(str(repo), "staging", "f/merge")
    _git(repo, "checkout", "-q", "f/merge")
    (repo / "c.txt").write_text("c\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "c")
    assert not merge_is_noop(str(repo), "staging", "f/merge")


def test_symlinks_into_finds_nested_links_and_ignores_others(tmp_path):
    from cleanup_scan.verdict import symlinks_into
    target = tmp_path / "target"
    (target / "node_modules").mkdir(parents=True)
    other = tmp_path / "other" / "svc" / "engine"
    other.mkdir(parents=True)
    (other / "node_modules").symlink_to(target / "node_modules")
    (tmp_path / "other" / "plain").mkdir()
    assert symlinks_into(str(target), [str(tmp_path / "other")]) == [str(other / "node_modules")]
    assert symlinks_into(str(target), [str(target)]) == []


def test_live_process_in_matches_the_working_directory(tmp_path):
    import subprocess
    from cleanup_scan import verdict
    p = subprocess.Popen(["sleep", "30"], cwd=tmp_path)
    try:
        verdict._CWDS = None
        assert verdict.live_process_in(str(tmp_path.resolve())) or verdict.live_process_in(str(tmp_path))
    finally:
        p.kill()
        verdict._CWDS = None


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
