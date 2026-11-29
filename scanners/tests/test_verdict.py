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
