"""SAFE-02 (one fixture per way to lose work -> flag, cold and warm cache) and UT-09 (each check A-F passes
and fails where 04-p2-safe-delete.md says)."""
import json
import os
import subprocess
import time

import pytest
import proof_fixtures as pf
from fixtures import commit, git

from cleanup_scan import jobs, proof
from cleanup_scan.config import load_config


def prove_one(facts, tmp, target, **config_extra):
    cfg = load_config(pf.config([facts], tmp, **config_extra))
    return proof.prove(cfg, [target], tmp / "out")[0]


def wt_target(path):
    return {"category": "worktrees", "path": str(path)}


def checks(result):
    return {u["check"] for u in result["unproven"]}


# --- SAFE-02 cases: each returns (target, the check that must name it) ------------------------------------

def unmerged_commit(f):
    p = pf.worktree(f, "x")
    commit(p, "new.txt", "work\n", "unmerged work")
    return wt_target(p), "A"


def commit_after_pr_merge(f):
    p = pf.worktree(f, "x")
    merged = commit(p, "x.txt", "x\n", "work that merged")
    pf.land_on_staging(f, {"x.txt": "x\n"}, "Squashed (#3)")
    pf.add_pr(f, 3, "f/x", merged, "staging")
    commit(p, "x.txt", "x\nmore after the merge\n", "work after the merge")
    return wt_target(p), "A"


def pr_merged_into_plan_branch_at_tip(f):
    p = pf.worktree(f, "x")
    tip = commit(p, "x.txt", "x\n", "phase work")
    git(p, "push", "-q", "origin", "HEAD:refs/heads/plan-x/main")
    pf.add_pr(f, 4, "f/x", tip, "plan-x/main")
    return wt_target(p), "A"


def gh_result_at_the_limit(f):
    target, _ = squash_merged_then_staging_moved_on(f)
    pf.write_gh(f, filler=4000 - len(f["prs"]))
    return target, "A"


def squash_merged_then_staging_moved_on(f):
    """Only check A.4 (the merged PR) proves this one: staging later changed the same line, so merge-tree conflicts."""
    p = pf.worktree(f, "x")
    tip = commit(p, "a.txt", "a changed\n", "edit a")
    pf.land_on_staging(f, {"a.txt": "a changed\n"}, "Squashed (#5)")
    pf.land_on_staging(f, {"a.txt": "a changed again on staging\n"}, "later staging edit")
    pf.add_pr(f, 5, "f/x", tip, "staging")
    return wt_target(p), "A"


def merged_only_into_plan_branch(f):
    p = pf.worktree(f, "x")
    commit(p, "x.txt", "x\n", "phase work")
    git(p, "push", "-q", "origin", "HEAD:refs/heads/plan-x/main")
    return wt_target(p), "A"


def local_staging_ahead_of_origin(f):
    commit(f["repo"], "local.txt", "only on local staging\n", "unpushed staging commit")
    p = pf.worktree(f, "x", start="staging")
    return wt_target(p), "A"


def stale_origin_ref_with_a_narrow_fetch_refspec(f):
    """Found in P2 (not in the spec's list): `git fetch --prune origin` with a refspec that leaves out staging does
    not refresh origin/staging, so a stale tracking ref could vouch for a commit the remote no longer has."""
    p = pf.worktree(f, "x")
    tip = commit(p, "x.txt", "x\n", "work")
    git(p, "push", "-q", "origin", "HEAD:staging")
    git(f["repo"], "fetch", "-q", "origin")
    other = f["root"] / "other-clone"
    git(f["root"], "clone", "-q", str(f["origin"]), str(other))
    git(other, "push", "-q", "--force", "origin", f"{tip}~1:refs/heads/staging")
    git(f["repo"], "config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
    assert git(f["repo"], "rev-parse", "origin/staging") == tip
    return wt_target(p), "A"


def evil_merge(f):
    """Every non-merge commit's patch is on staging (cherry prints only `-`) but the merge resolution adds code."""
    p = pf.worktree(f, "x", start="origin/staging")
    git(p, "checkout", "-q", "-b", "side")
    commit(p, "e.txt", "e\n", "feature")
    git(p, "checkout", "-q", "f/x")
    pf.land_on_staging(f, {"e.txt": "e\n"}, "same feature, cherry-picked")
    git(p, "merge", "-q", "--no-commit", "--no-ff", "side")
    (p / "e.txt").write_text("e\nevil line only in the merge\n")
    git(p, "add", "e.txt")
    git(p, "commit", "-qm", "merge side")
    cherry = git(f["repo"], "cherry", "origin/staging", git(p, "rev-parse", "HEAD"))
    assert cherry.startswith("-") and "+" not in cherry
    return wt_target(p), "A"


def whitespace_only_commit(f):
    p = pf.worktree(f, "x")
    pf.land_on_staging(f, {"w.txt": "a b\n"}, "add w")
    commit(p, "w.txt", "a   b\n", "add w with other spacing")
    assert git(f["repo"], "cherry", "origin/staging", git(p, "rev-parse", "HEAD")).startswith("-")
    return wt_target(p), "A"


def merge_commit_ahead_with_a_change(f):
    p = pf.worktree(f, "x", start="origin/staging")
    pf.land_on_staging(f, {"s.txt": "s\n"}, "staging moves on")
    git(p, "merge", "-q", "--no-commit", "--no-ff", "origin/staging")
    (p / "m.txt").write_text("added in the merge commit\n")
    git(p, "add", "m.txt")
    git(p, "commit", "-qm", "merge staging")
    return wt_target(p), "A"


def modified_tracked_file(f):
    p = pf.worktree(f, "x")
    (p / "a.txt").write_text("edited\n")
    return wt_target(p), "B"


def deleted_tracked_file(f):
    p = pf.worktree(f, "x")
    (p / "a.txt").unlink()
    return wt_target(p), "B"


def staged_only_change(f):
    p = pf.worktree(f, "x")
    (p / "a.txt").write_text("staged\n")
    git(p, "add", "a.txt")
    (p / "a.txt").write_text("a\n")
    return wt_target(p), "B"


def index_equals_staging_but_worktree_differs(f):
    p = pf.worktree(f, "x")
    pf.land_on_staging(f, {"a.txt": "a2\n"}, "staging edits a")
    (p / "a.txt").write_text("a2\n")
    git(p, "add", "a.txt")
    (p / "a.txt").write_text("a3 only here\n")
    return wt_target(p), "B"


def worktree_equals_staging_but_index_differs(f):
    p = pf.worktree(f, "x")
    pf.land_on_staging(f, {"a.txt": "a2\n"}, "staging edits a")
    (p / "a.txt").write_text("a3 only in the index\n")
    git(p, "add", "a.txt")
    (p / "a.txt").write_text("a2\n")
    return wt_target(p), "B"


def skip_worktree_edit(f):
    p = pf.worktree(f, "x")
    git(p, "update-index", "--skip-worktree", "a.txt")
    (p / "a.txt").write_text("hidden edit\n")
    return wt_target(p), "B"


def assume_unchanged_edit(f):
    p = pf.worktree(f, "x")
    git(p, "update-index", "--assume-unchanged", "a.txt")
    (p / "a.txt").write_text("hidden edit\n")
    return wt_target(p), "B"


def untracked_source_under_a_build_folder(f):
    p = pf.worktree(f, "x")
    (p / "src/build").mkdir(parents=True)
    (p / "src/build/new.ts").write_text("export const x = 1\n")
    (p / ".gitignore").write_text(pf.IGNORES.replace("build/\n", "/build/\n"))
    git(p, "add", ".gitignore")
    git(p, "commit", "-qm", "anchor build ignore")
    pf.land_on_staging(f, {".gitignore": pf.IGNORES.replace("build/\n", "/build/\n")}, "same ignore on staging")
    return wt_target(p), "C"


def show_untracked_files_no(f):
    p = pf.worktree(f, "x")
    git(f["repo"], "config", "status.showUntrackedFiles", "no")
    (p / "notes.txt").write_text("untracked notes\n")
    return wt_target(p), "C"


def unique_env(f):
    p = pf.worktree(f, "x")
    (p / ".env").write_text("SECRET=only-here\n")
    return wt_target(p), "D"


def env_differing_by_one_byte(f):
    (f["repo"] / ".env").write_text("SECRET=abc\n")
    p = pf.worktree(f, "x")
    (p / ".env").write_text("SECRET=abd\n")
    return wt_target(p), "D"


def unique_db(f):
    p = pf.worktree(f, "x")
    (p / "local.db").write_bytes(b"SQLite format 3\x00rows")
    return wt_target(p), "D"


def canonical_env_is_a_symlink_into_the_worktree(f):
    p = pf.worktree(f, "x")
    (p / "config").mkdir()
    (p / "config/.env").write_text("SECRET=real copy lives in the worktree\n")
    (f["repo"] / "config").mkdir()
    (f["repo"] / "config/.env").symlink_to(p / "config/.env")
    return wt_target(p), "D"


def canonical_folder_is_a_symlink_into_the_worktree(f):
    p = pf.worktree(f, "x")
    (p / "data").mkdir()
    (p / "data/gold.json").write_text("{}\n")
    (f["repo"] / "data").symlink_to(p / "data")
    return wt_target(p), "D"


def unique_file_in_a_noise_named_ignored_folder(f):
    p = pf.worktree(f, "x")
    (p / ".claude").mkdir()
    (p / ".claude/settings.local.json").write_text('{"only": "here"}\n')
    (p / "build").mkdir()
    (p / "build/report.html").write_text("<p>review notes</p>\n")
    return wt_target(p), "D"


def nested_repo(f):
    p = pf.worktree(f, "x")
    git(p, "init", "-q", "tools/inner")
    commit(p / "tools/inner", "i.txt", "inner work\n", "inner")
    return wt_target(p), "D"


def nested_repo_inside_an_ignored_folder(f):
    p = pf.worktree(f, "x")
    git(p, "init", "-q", "data/inner")
    return wt_target(p), "D"


def symlink_into_it_from_another_checkout(f):
    p = pf.worktree(f, "x")
    (f["repo"] / "shared").symlink_to(p / "a.txt")
    return wt_target(p), "D"


def rebase_in_progress(f):
    """The rebase has moved HEAD back to staging; the branch's own commit is reachable only from the branch ref."""
    p = pf.worktree(f, "x")
    commit(p, "r.txt", "r\n", "work being rebased")
    done = subprocess.run(["git", "rebase", "-i", "HEAD~1"], cwd=p, capture_output=True, text=True,
                          env={**os.environ, **pf_git_env(), "GIT_SEQUENCE_EDITOR": "sh -c 'echo break > \"$1\"' --"})
    assert done.returncode == 0, done.stderr
    return wt_target(p), "F"


def bisect_in_progress(f):
    p = pf.worktree(f, "x")
    git(p, "bisect", "start")
    return wt_target(p), "F"


def locked_worktree(f):
    p = pf.worktree(f, "x")
    git(f["repo"], "worktree", "lock", str(p))
    return wt_target(p), "E"


def canonical_checkout(f):
    return wt_target(f["repo"]), "E"


def fetch_failure(f):
    p = pf.worktree(f, "x")
    git(f["repo"], "remote", "set-url", "origin", str(f["root"] / "nowhere.git"))
    return wt_target(p), "fetch"


def detached_pushed_but_unmerged(f):
    p = pf.worktree(f, "x")
    commit(p, "x.txt", "x\n", "pushed, never merged")
    git(p, "push", "-q", "origin", "f/x")
    q = pf.worktree(f, "y", start="f/x", branch=False)
    return wt_target(q), "A"


def local_branch_unmerged(f):
    git(f["repo"], "checkout", "-q", "-b", "f/side")
    commit(f["repo"], "side.txt", "side work\n", "work on a branch with no worktree")
    git(f["repo"], "checkout", "-q", "staging")
    return {"category": "local_branches", "repo": str(f["repo"]), "branch": "f/side"}, "A"


def pf_git_env():
    from fixtures import GIT_ENV
    return GIT_ENV


CASES = [unmerged_commit, commit_after_pr_merge, pr_merged_into_plan_branch_at_tip, gh_result_at_the_limit,
         merged_only_into_plan_branch, local_staging_ahead_of_origin, stale_origin_ref_with_a_narrow_fetch_refspec,
         evil_merge, whitespace_only_commit, merge_commit_ahead_with_a_change, modified_tracked_file,
         deleted_tracked_file, staged_only_change, index_equals_staging_but_worktree_differs,
         worktree_equals_staging_but_index_differs, skip_worktree_edit, assume_unchanged_edit,
         untracked_source_under_a_build_folder, show_untracked_files_no, unique_env, env_differing_by_one_byte,
         unique_db, canonical_env_is_a_symlink_into_the_worktree, canonical_folder_is_a_symlink_into_the_worktree,
         unique_file_in_a_noise_named_ignored_folder, nested_repo, nested_repo_inside_an_ignored_folder,
         symlink_into_it_from_another_checkout, rebase_in_progress, bisect_in_progress, locked_worktree,
         canonical_checkout, fetch_failure, detached_pushed_but_unmerged, local_branch_unmerged]


@pytest.mark.parametrize("case", CASES, ids=[c.__name__ for c in CASES])
def test_safe02_every_way_to_lose_work_is_flag(tmp_path, case):
    f = pf.base_repo(tmp_path / "r")
    target, check = case(f)
    result = prove_one(f, tmp_path, target)
    assert result["verdict"] == "flag", result
    assert check in checks(result), result["unproven"]
    if target["category"] != "worktrees" or check == "E" and target["path"] == str(f["repo"]):
        return
    config, out = pf.config([f], tmp_path), tmp_path / "scan"
    for run in ("cold", "warm"):
        assert jobs.run_scan("worktrees", config, out) == 0
        rows = {r["path"]: r for r in json.loads((out / "worktrees.json").read_text())["items"]}
        row = rows[target["path"]]
        assert row["facts"]["proof"]["verdict"] == "flag", (run, row["facts"]["proof"])


def test_safe02_process_cwd_inside_through_a_symlink_or_other_case(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    link = tmp_path / "via-link"
    link.symlink_to(p)
    for cwd in (link, p.parent / p.name.upper()):
        proc = subprocess.Popen(["sleep", "30"], cwd=str(cwd))
        try:
            time.sleep(0.3)
            result = prove_one(f, tmp_path, wt_target(p))
        finally:
            proc.kill()
            proc.wait()
        assert result["verdict"] == "flag" and "E" in checks(result), (cwd, result)
    assert prove_one(f, tmp_path, wt_target(p))["verdict"] == "prune"


def test_safe02_this_sessions_cwd_is_never_prune(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    cfg = load_config(pf.config([f], tmp_path))
    result = proof.prove(cfg, [wt_target(p)], tmp_path / "out", session_cwd=str(p / "sub"))[0]
    assert result["verdict"] == "flag" and "E" in checks(result)


# --- UT-09: the positive controls, so a prover that flags everything does not pass ------------------------

def test_ut09_ancestor_of_staging_is_prune_and_names_the_proof(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    commit(p, "x.txt", "x\n", "work")
    git(p, "push", "-q", "origin", "HEAD:staging")
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "prune", result["unproven"]
    assert any("ancestor of origin/staging" in line for line in result["proofs"])


def test_ut09_ancestor_of_main_only_is_prune(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    commit(p, "x.txt", "x\n", "work")
    git(p, "push", "-q", "origin", "HEAD:main")
    assert prove_one(f, tmp_path, wt_target(p))["verdict"] == "prune"


def test_ut09_squash_merged_content_is_proven_by_merge_tree(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    commit(p, "s.txt", "one\n", "part 1")
    commit(p, "s.txt", "one\ntwo\n", "part 2")
    pf.land_on_staging(f, {"s.txt": "one\ntwo\n"}, "Squashed (#9)")
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "prune" and any("content is already in" in line for line in result["proofs"])


def test_ut09_merged_pr_at_this_tip_into_staging_is_prune(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    target, _ = squash_merged_then_staging_moved_on(f)
    result = prove_one(f, tmp_path, target)
    assert result["verdict"] == "prune", result["unproven"]
    assert any("PR #5" in line for line in result["proofs"])


def test_ut09_merge_commit_ahead_with_no_change_is_prune(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x", start="origin/staging")
    pf.land_on_staging(f, {"s.txt": "s\n"}, "staging moves on")
    git(p, "merge", "-q", "--no-ff", "-m", "merge staging", "origin/staging")
    assert prove_one(f, tmp_path, wt_target(p))["verdict"] == "prune"


def test_ut09_changed_and_untracked_files_equal_to_staging_are_proven(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    pf.land_on_staging(f, {"a.txt": "a2\n", "new/b.txt": "b\n"}, "staging has both")
    (p / "a.txt").write_text("a2\n")
    git(p, "add", "a.txt")
    (p / "new").mkdir()
    (p / "new/b.txt").write_text("b\n")
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "prune", result["unproven"]


def test_ut09_noise_and_identical_data_and_outbound_links_pass(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    (f["repo"] / ".env").write_text("SECRET=same\n")
    p = pf.worktree(f, "x")
    (p / ".env").write_text("SECRET=same\n")
    for rel in ("node_modules/x/index.js", ".next/cache.bin", "pkg/node_modules/y.js", "__pycache__/m.pyc"):
        (p / rel).parent.mkdir(parents=True, exist_ok=True)
        (p / rel).write_text("noise\n")
    (p / "data").symlink_to(f["root"])
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "prune", result["unproven"]


def test_ut09_a_copy_inside_the_same_batch_does_not_count(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    a, b = pf.worktree(f, "a"), pf.worktree(f, "b")
    for p in (a, b):
        (p / "local.db").write_text("same data\n")
    cfg = load_config(pf.config([f], tmp_path))
    alone = proof.prove(cfg, [wt_target(a)], tmp_path / "out")[0]
    assert alone["verdict"] == "prune", alone["unproven"]
    both = proof.prove(cfg, [wt_target(a), wt_target(b)], tmp_path / "out")
    assert [r["verdict"] for r in both] == ["flag", "flag"]


def test_ut09_unproven_commits_list_sha_subject_and_files(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    sha = commit(p, "new.txt", "work\n", "unmerged work")
    result = prove_one(f, tmp_path, wt_target(p))
    [item] = [u for u in result["unproven"] if u["check"] == "A"]
    assert item["sha"] == sha and item["subject"] == "unmerged work" and item["files"] == ["new.txt"]


def test_ut09_local_branch_merged_into_staging_is_prune(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    git(f["repo"], "branch", "-q", "f/done", "origin/staging")
    target = {"category": "local_branches", "repo": str(f["repo"]), "branch": "f/done"}
    assert prove_one(f, tmp_path, target)["verdict"] == "prune"


def test_ut09_proof_noise_is_strict():
    assert set(proof.PROOF_NOISE) >= {"node_modules", ".next", "__pycache__", ".gradle", ".venv"}
    for never in (".claude", "playwright", "change_orders", "smoke-screenshots", "build", "dist", ".cache"):
        assert never not in proof.PROOF_NOISE


def test_ut09_bulk_ignored_data_is_flagged_without_comparing(tmp_path, monkeypatch):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    (p / "build").mkdir()
    for i in range(4):
        (p / f"build/{i}.o").write_text("same\n")
    (f["repo"] / "build").mkdir()
    for i in range(4):
        (f["repo"] / f"build/{i}.o").write_text("same\n")
    assert prove_one(f, tmp_path, wt_target(p))["verdict"] == "prune"
    monkeypatch.setattr(proof, "BULK_FILES", 3)
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "flag" and "bulk local data" in result["unproven"][0]["reason"]
