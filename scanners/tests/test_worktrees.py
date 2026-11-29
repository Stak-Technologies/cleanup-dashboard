import json

from conftest import write_config
from fixtures import git

from cleanup_scan import jobs


def test_canonical_checkout_on_a_feature_branch_is_never_a_row(tmp_path, repo_rw):
    git(repo_rw["repo"], "checkout", "-q", "-b", "canon-feature")
    config, out = write_config(tmp_path, repo_rw), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    assert jobs.run_scan("branches", config, out) == 0
    worktrees = json.loads((out / "worktrees.json").read_text())["items"]
    assert str(repo_rw["repo"]) not in {i["path"] for i in worktrees}
    assert len(worktrees) == 12
    branch_names = {i["name"] for i in json.loads((out / "branches.json").read_text())["items"]}
    assert not branch_names & {"canon-feature", "staging", "main"}


def test_worktree_rows_carry_the_legacy_verdicts(tmp_path, repo_ro):
    config, out = write_config(tmp_path, repo_ro), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    rows = {i["name"]: i for i in json.loads((out / "worktrees.json").read_text())["items"]}
    assert {n for n, r in rows.items() if r["verdict"] == "prune"} == {
        "app-merged", "app-noise-only", "app-linker", "app-husk", "app-detached-pushed"}
    assert rows["app-unique-ignored"]["facts"]["unique_ignored"] == ["data/gold.json"]
    assert rows["app-ahead-local"]["facts"]["open_pr"]["number"] == 9
