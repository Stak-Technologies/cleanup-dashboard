"""RT-07: the branch guards on the pane's delete path."""
import proof_fixtures as pf
from fixtures import commit, git

from cleanup_scan import delete
from cleanup_scan.config import load_config


def setup(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    return f, load_config(pf.config([f], tmp_path))


def branch_item(f, name, **kw):
    return {"category": "local_branches", "id": f"{f['repo']}\0refs/heads/{name}", "repo": str(f["repo"]),
            "branch": name, "name": name, **kw}


def branches(f):
    return git(f["repo"], "branch", "--format=%(refname:short)").split()


def remove(cfg, tmp_path, items):
    return delete.remove(cfg, items, tmp_path / "out", tmp_path / "state")


def test_rt07_merged_local_branch_is_deleted_by_compare_and_delete(tmp_path):
    f, cfg = setup(tmp_path)
    git(f["repo"], "branch", "-q", "f/done", "origin/staging")
    [out] = remove(cfg, tmp_path, [branch_item(f, "f/done")])
    assert out["status"] == "REMOVED" and "f/done" not in branches(f)


def test_rt07_branch_moved_after_the_proof_is_refused_by_update_ref(tmp_path):
    from cleanup_scan import proof
    f, cfg = setup(tmp_path)
    git(f["repo"], "branch", "-q", "f/done", "origin/staging")
    [result] = proof.prove(cfg, [branch_item(f, "f/done")], tmp_path / "out")
    assert result["verdict"] == "prune"
    git(f["repo"], "checkout", "-q", "f/done")
    moved = commit(f["repo"], "m.txt", "m\n", "moved after the proof")
    git(f["repo"], "checkout", "-q", "staging")
    out = delete.act(cfg, result, tmp_path / "state")
    assert out["status"] == "SKIPPED" and git(f["repo"], "rev-parse", "f/done") == moved


def test_rt07_branch_checked_out_in_a_worktree_is_never_deleted(tmp_path):
    f, cfg = setup(tmp_path)
    pf.worktree(f, "x")
    [out] = remove(cfg, tmp_path, [branch_item(f, "f/x")])
    assert out["status"] == "SKIPPED" and "checked out" in out["reason"] and "f/x" in branches(f)


def test_rt07_worktree_sharing_its_branch_with_a_second_worktree_keeps_the_branch(tmp_path):
    f, cfg = setup(tmp_path)
    p = pf.worktree(f, "x")
    second = f["root"] / "second"
    git(f["repo"], "worktree", "add", "-q", "--force", str(second), "f/x")
    [out] = remove(cfg, tmp_path, [{"category": "worktrees", "id": str(p), "path": str(p)}])
    assert out["status"] == "REMOVED" and not p.exists()
    assert "f/x" in branches(f) and "checked out" in out["branch"]


def test_rt07_worktree_on_main_or_staging_never_deletes_the_branch(tmp_path):
    f, cfg = setup(tmp_path)
    git(f["repo"], "branch", "-q", "main", "origin/main")
    p = f["root"] / "on-main"
    git(f["repo"], "worktree", "add", "-q", str(p), "main")
    [out] = remove(cfg, tmp_path, [{"category": "worktrees", "id": str(p), "path": str(p)}])
    assert out["status"] == "REMOVED" and "main" in branches(f) and "integration" in out["branch"]


def test_rt07_integration_trunk_and_current_branches_are_never_deleted(tmp_path):
    f, cfg = setup(tmp_path)
    git(f["repo"], "branch", "-q", "main", "origin/main")
    git(f["repo"], "checkout", "-q", "-b", "canon-feature", "origin/staging")
    results = remove(cfg, tmp_path, [branch_item(f, b) for b in ("main", "staging", "canon-feature")])
    assert [r["status"] for r in results] == ["SKIPPED"] * 3
    assert {"main", "staging", "canon-feature"} <= set(branches(f))


def test_rt07_flagged_branch_needs_confirm_and_is_bundled_first(tmp_path):
    f, cfg = setup(tmp_path)
    git(f["repo"], "checkout", "-q", "-b", "f/side")
    sha = commit(f["repo"], "s.txt", "s\n", "unmerged")
    git(f["repo"], "checkout", "-q", "staging")
    [refused] = remove(cfg, tmp_path, [branch_item(f, "f/side")])
    assert refused["status"] == "SKIPPED" and "f/side" in branches(f)
    [out] = remove(cfg, tmp_path, [branch_item(f, "f/side", confirm="f/side")])
    assert out["status"] == "REMOVED" and "f/side" not in branches(f)
    bundle = tmp_path / "state" / out["backup"] / "commits.bundle"
    fresh = tmp_path / "fresh"
    git(tmp_path, "clone", "-q", str(f["origin"]), str(fresh))
    git(fresh, "fetch", "-q", str(bundle), "refs/heads/f/side:refs/heads/restored")
    assert git(fresh, "rev-parse", "restored") == sha


def test_rt07_remote_branches_are_show_only(tmp_path):
    f, cfg = setup(tmp_path)
    [out] = remove(cfg, tmp_path, [{"category": "remote_branches", "id": "x", "repo": str(f["repo"]), "branch": "f/x"}])
    assert out["status"] == "SKIPPED" and "show-only" in out["reason"]
