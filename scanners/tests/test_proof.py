"""SAFE-02 (one fixture per way to lose work -> flag, cold and warm cache) and UT-09 (each check A-F passes
and fails where 04-p2-safe-delete.md says)."""
import json
import os
import shutil
import subprocess
import time

import pytest
import fixtures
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


# --- red-team round 1 (DL-1, DL-2): each was REMOVED as prune on fd452c9 -----------------------------------

def dotgit_folder_inside_a_tracked_folder(f):
    """DL-1a: git never shows an entry named .git, so a plain folder of that name was invisible to B-D."""
    pf.land_on_staging(f, {"src/app.py": "print(1)\n"}, "src")
    p = pf.worktree(f, "x")
    (p / "src/.git").mkdir()
    (p / "src/.git/notes.txt").write_text("three weeks of design notes, only copy\n")
    return wt_target(p), "D"


def nested_repo_inside_a_tracked_path(f):
    """DL-1b: the outer repo tracks vendor/lib's files, so its status is clean; the inner history is unique."""
    pf.land_on_staging(f, {"vendor/lib/lib.py": "v2\n"}, "vendored lib")
    p = pf.worktree(f, "x")
    inner = p / "vendor/lib"
    git(inner, "init", "-q", ".")
    (inner / "lib.py").write_text("v1 with a local patch\n")
    git(inner, "add", "lib.py")
    git(inner, "commit", "-qm", "local patch history")
    (inner / "lib.py").write_text("v2\n")
    git(inner, "add", "lib.py")
    git(inner, "commit", "-qm", "sync to v2")
    assert git(p, "status", "--porcelain") == ""
    return wt_target(p), "D"


def nested_repo_inside_a_noise_folder(f):
    """DL-1c: an editable dependency cloned under .venv/ with an unpushed commit."""
    pf.land_on_staging(f, {".gitignore": pf.IGNORES + ".venv/\n"}, "ignore .venv")
    p = pf.worktree(f, "x")
    inner = p / ".venv/src/mylib"
    inner.mkdir(parents=True)
    git(inner, "init", "-q", ".")
    commit(inner, "fix.py", "local fix, never pushed\n", "local fix")
    return wt_target(p), "D"


def work_committed_then_reverted(f):
    """DL-2: the net change is zero, so merge-tree alone says nothing new; the WIP commit exists nowhere else."""
    p = pf.worktree(f, "x")
    work = commit(p, "feature.py", "def big_feature():\n    return 'weeks of work'\n", "WIP: big feature")
    git(p, "revert", "--no-edit", work)
    return wt_target(p), "A"


def ours_merge_of_a_deleted_side_branch(f):
    """DL-2: `merge -s ours` keeps the tree unchanged while the side branch's commit hangs off the merge only."""
    p = pf.worktree(f, "x")
    git(p, "checkout", "-q", "-b", "f/side")
    commit(p, "side.py", "side work\n", "side branch work")
    git(p, "checkout", "-q", "f/x")
    git(p, "merge", "-q", "-s", "ours", "--no-edit", "f/side")
    git(p, "branch", "-D", "f/side")
    return wt_target(p), "A"


def local_branch_committed_then_reverted(f):
    repo = f["repo"]
    git(repo, "checkout", "-q", "-b", "f/parked", "origin/staging")
    work = commit(repo, "feature.py", "unique\n", "WIP: experiment")
    git(repo, "revert", "--no-edit", work)
    git(repo, "checkout", "-q", "staging")
    return {"category": "local_branches", "repo": str(repo), "branch": "f/parked"}, "A"


def local_branch_ours_merge(f):
    repo = f["repo"]
    git(repo, "checkout", "-q", "-b", "f/side", "origin/staging")
    commit(repo, "side.py", "side work\n", "side work")
    git(repo, "checkout", "-q", "-b", "f/merger", "origin/staging")
    git(repo, "merge", "-q", "-s", "ours", "--no-edit", "f/side")
    git(repo, "checkout", "-q", "staging")
    git(repo, "branch", "-D", "f/side")
    return {"category": "local_branches", "repo": str(repo), "branch": "f/merger"}, "A"


def squash_of_two_commits_with_no_merged_pr(f):
    """Content is on staging, but neither commit is patch-identical to the squash: A.3 alone no longer proves it."""
    p = pf.worktree(f, "x")
    commit(p, "s.txt", "one\n", "part 1")
    commit(p, "s.txt", "one\ntwo\n", "part 2")
    pf.land_on_staging(f, {"s.txt": "one\ntwo\n"}, "Squashed (#9)")
    return wt_target(p), "A"


def merge_commit_ahead_with_no_change(f):
    """A merge commit in I..T fails A.2, so even a merge that changes nothing is flag (DL-2's ours-merge shape)."""
    p = pf.worktree(f, "x", start="origin/staging")
    pf.land_on_staging(f, {"s.txt": "s\n"}, "staging moves on")
    git(p, "merge", "-q", "--no-ff", "-m", "merge staging", "origin/staging")
    return wt_target(p), "A"


# --- red-team round 2 (DL-5): on a case-insensitive disk git hides .GIT and .Git as well -----------------

def dotgit_folder_in_other_case(f):
    pf.land_on_staging(f, {"src/app.py": "print(1)\n"}, "src")
    p = pf.worktree(f, "x")
    (p / "src/.GIT").mkdir()
    (p / "src/.GIT/notes.txt").write_text("design notes, only copy\n")
    assert git(p, "status", "--porcelain", "-uall", "--ignored") == ""
    return wt_target(p), "D"


def untracked_repo_whose_git_folder_is_renamed_in_other_case(f):
    """Regression from the round-1 walk: git shows it as `?? tools/inner/`, and that record must still flag."""
    p = pf.worktree(f, "x")
    git(p, "init", "-q", "tools/inner")
    commit(p / "tools/inner", "i.txt", "inner work, never pushed\n", "inner")
    (p / "tools/inner/.git").rename(p / "tools/inner/.Git")
    assert "?? tools/inner/" in git(p, "status", "--porcelain", "-uall")
    return wt_target(p), "D"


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
         canonical_checkout, fetch_failure, detached_pushed_but_unmerged, local_branch_unmerged,
         dotgit_folder_inside_a_tracked_folder, nested_repo_inside_a_tracked_path, nested_repo_inside_a_noise_folder,
         work_committed_then_reverted, ours_merge_of_a_deleted_side_branch, local_branch_committed_then_reverted,
         local_branch_ours_merge, squash_of_two_commits_with_no_merged_pr, merge_commit_ahead_with_no_change,
         dotgit_folder_in_other_case, untracked_repo_whose_git_folder_is_renamed_in_other_case]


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
    assert result["rescue"] is False


def test_ut09_ancestor_of_main_only_is_prune(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    commit(p, "x.txt", "x\n", "work")
    git(p, "push", "-q", "origin", "HEAD:main")
    assert prove_one(f, tmp_path, wt_target(p))["verdict"] == "prune"


def test_ut09_single_commit_squash_is_proven_by_cherry_and_merge_tree_and_needs_a_rescue_ref(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    commit(p, "s.txt", "one\ntwo\n", "the work")
    pf.land_on_staging(f, {"s.txt": "one\ntwo\n"}, "Squashed (#9)")
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "prune", result["unproven"]
    assert result["rescue"] is True
    assert any("patch-identical" in line and "content is already in" in line for line in result["proofs"])


def test_ut09_merged_pr_at_this_tip_into_staging_is_prune(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    target, _ = squash_merged_then_staging_moved_on(f)
    result = prove_one(f, tmp_path, target)
    assert result["verdict"] == "prune", result["unproven"]
    assert any("PR #5" in line for line in result["proofs"])
    assert result["rescue"] is False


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
    summary = proof.summary(result, limit=0)
    assert (summary["unproven"], summary["commit_count"], summary["file_count"]) == ([], 1, 0)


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


# --- M-2: a failed in-use probe is never a pass ------------------------------------------------------------

REAL_TOOLS = {name: shutil.which(name) for name in ("git", "lsof")}


def fake_bin(tmp_path, scripts, link=("git", "lsof")):
    """A PATH holding real git (and lsof), plus shell stand-ins for the tool under test.
    mock-justification: lsof and tmux are external tools; the stand-ins make them fail the way a broken install does."""
    d = tmp_path / "bin"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir()
    for name in link:
        (d / name).symlink_to(REAL_TOOLS[name])
    for name, body in scripts.items():
        (d / name).write_text("#!/bin/sh\n" + body + "\n")
        (d / name).chmod(0o755)
    return f"{d}:/bin"


def test_safe02_m2_lsof_failing_or_missing_is_flag(tmp_path, monkeypatch):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    monkeypatch.setenv("TMUX_TMPDIR", str(fixtures.short_tmux_dir()))
    for name, scripts, link in (("fails", {"lsof": "echo 'lsof: boom' >&2; exit 1"}, ("git",)), ("missing", {}, ("git",))):
        monkeypatch.setenv("PATH", fake_bin(tmp_path, scripts, link))
        result = prove_one(f, tmp_path, wt_target(p))
        assert result["verdict"] == "flag", (name, result)
        assert any(u["check"] == "E" and "could not check" in u["reason"] for u in result["unproven"]), (name, result["unproven"])


def test_safe02_m2_tmux_error_is_flag_and_no_tmux_or_no_server_passes(tmp_path, monkeypatch):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    monkeypatch.setenv("TMUX_TMPDIR", str(fixtures.short_tmux_dir()))
    assert prove_one(f, tmp_path, wt_target(p))["verdict"] == "prune", "no tmux server running is a pass"
    monkeypatch.setenv("PATH", fake_bin(tmp_path, {"tmux": "echo 'protocol version mismatch' >&2; exit 1"}))
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "flag" and any("could not check" in u["reason"] for u in result["unproven"]), result
    monkeypatch.setenv("PATH", fake_bin(tmp_path, {}))
    result = prove_one(f, tmp_path, wt_target(p))
    assert result["verdict"] == "prune", result["unproven"]
    assert any("tmux is not installed" in line for line in result["proofs"]), result["proofs"]


# --- SAFE-02 warm cache when trunk moves: reuse what trunk cannot change, re-prove what it can -------------

def scan_rows(config, out):
    assert jobs.run_scan("worktrees", config, out) == 0
    doc = json.loads((out / "worktrees.json").read_text())
    return {r["path"]: r for r in doc["items"]}, doc["stats"]


def count_calls(monkeypatch, module, name):
    """Records each call to the real function and still runs it."""
    real, calls = getattr(module, name), []

    def counted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)
    monkeypatch.setattr(module, name, counted)
    return calls


def with_shared_data(f, rel="data/deep/notes.db", text="rows\n"):
    """A worktree on staging whose only ignored data file has an identical copy in the canonical checkout."""
    p = pf.worktree(f, "x")
    for root in (f["repo"], p):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return p


def test_safe02_trunk_move_reuses_facts_and_the_data_comparison(tmp_path, monkeypatch):
    f = pf.base_repo(tmp_path / "r")
    p = with_shared_data(f)
    commit(p, "x.txt", "x\n", "work")
    config, out = pf.config([f], tmp_path), tmp_path / "scan"
    scan_rows(config, out)
    pf.land_on_staging(f, {"other.txt": "o\n"}, "unrelated staging work")
    compared = count_calls(monkeypatch, proof, "compare_data_files")
    commits_checked = count_calls(monkeypatch, proof, "check_commits")
    warm, stats = scan_rows(config, out)
    assert stats["reused"] == stats["total"] == 1
    assert compared == []
    assert len(commits_checked) == 1
    cold, _ = scan_rows(config, tmp_path / "cold")
    assert warm == cold


def test_safe02_trunk_move_still_updates_the_verdict_both_ways(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, "x")
    commit(p, "x.txt", "x\n", "work")
    before = git(f["repo"], "rev-parse", "origin/staging")
    config, out = pf.config([f], tmp_path), tmp_path / "scan"

    def row_state():
        rows, stats = scan_rows(config, out)
        row = rows[str(p)]
        return row["facts"]["proof"]["verdict"], row["verdict"], row["facts"]["ancestor_of_trunk"], stats

    proven, legacy, ancestor, _ = row_state()
    assert (proven, ancestor) == ("flag", False) and legacy != "prune"
    git(p, "push", "-q", "origin", "HEAD:staging")
    git(f["repo"], "fetch", "-q", "origin")
    proven, legacy, ancestor, stats = row_state()
    assert (proven, legacy, ancestor) == ("prune", "prune", True)
    assert stats["reused"] == stats["total"] == 1
    git(f["repo"], "push", "-q", "--force", "origin", f"{before}:refs/heads/staging")
    git(f["repo"], "fetch", "-q", "origin")
    proven, legacy, ancestor, stats = row_state()
    assert (proven, ancestor) == ("flag", False) and legacy != "prune"
    assert stats["reused"] == stats["total"] == 1


def test_safe02_a_changed_ignored_file_invalidates_the_cached_data_comparison(tmp_path, monkeypatch):
    f = pf.base_repo(tmp_path / "r")
    p = with_shared_data(f)
    config, out = pf.config([f], tmp_path), tmp_path / "scan"
    rows, _ = scan_rows(config, out)
    assert rows[str(p)]["facts"]["proof"]["verdict"] == "prune", rows[str(p)]["facts"]["proof"]
    compared = count_calls(monkeypatch, proof, "compare_data_files")
    (p / "data/deep/notes.db").write_text("rows\nedited only in the worktree\n")
    rows, _ = scan_rows(config, out)
    shown = rows[str(p)]["facts"]["proof"]
    assert shown["verdict"] == "flag"
    assert {(u["check"], u.get("path")) for u in shown["unproven"]} == {("D", "data/deep/notes.db")}
    assert len(compared) == 1


def test_safe02_a_changed_copy_elsewhere_invalidates_the_cached_data_comparison(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    p = with_shared_data(f)
    config, out = pf.config([f], tmp_path), tmp_path / "scan"
    rows, _ = scan_rows(config, out)
    assert rows[str(p)]["facts"]["proof"]["verdict"] == "prune"
    (f["repo"] / "data/deep/notes.db").write_text("rows\nedited only in the canonical checkout\n")
    rows, _ = scan_rows(config, out)
    shown = rows[str(p)]["facts"]["proof"]
    assert shown["verdict"] == "flag"
    assert {(u["check"], u.get("path")) for u in shown["unproven"]} == {("D", "data/deep/notes.db")}


def scan_by_name(config, out):
    assert jobs.run_scan("worktrees", config, out) == 0
    return {r["name"]: r for r in json.loads((out / "worktrees.json").read_text())["items"]}


@pytest.mark.parametrize("change", ["edit_tracked", "add_untracked", "add_ignored_data", "nested_repo", "delete_untracked"])
def test_a_warm_scan_sees_a_change_made_in_a_subfolder_after_the_first_scan(tmp_path, change):
    """The warm scan must give the answer a cold scan gives: a subfolder edit never leaves a stale prune."""
    f = pf.base_repo(tmp_path / "r")
    path = pf.worktree(f, "sub")
    (path / "src").mkdir()
    (path / "src/a.txt").write_text("a\n")
    git(path, "add", "src/a.txt")
    git(path, "commit", "-q", "-m", "add a")
    git(path, "push", "-q", "origin", "HEAD:staging")
    git(f["repo"], "fetch", "-q", "origin")
    (path / "src/gone.txt").write_text("gone\n")
    config, warm_out = pf.config([f], tmp_path), tmp_path / "warm"
    scan_by_name(config, warm_out)
    if change == "edit_tracked":
        (path / "src/a.txt").write_text("changed\n")
    elif change == "add_untracked":
        (path / "src/new.txt").write_text("new\n")
    elif change == "add_ignored_data":
        (path / ".gitignore").write_text("*.db\n")
        (path / "src/x.db").write_text("data\n")
    elif change == "nested_repo":
        (path / "src/inner").mkdir()
        git(path / "src/inner", "init", "-q")
    else:
        (path / "src/gone.txt").unlink()
    warm = scan_by_name(config, warm_out)["app-sub"]
    cold = scan_by_name(config, tmp_path / "cold")["app-sub"]
    assert warm["facts"]["proof"]["verdict"] == cold["facts"]["proof"]["verdict"]
    assert warm["facts"]["proof"]["unproven"] == cold["facts"]["proof"]["unproven"]
