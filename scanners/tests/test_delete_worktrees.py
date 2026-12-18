"""RT-06 (re-prove and pin at delete time), IT-03 (worktree deletes on the fixture states) and IT-08 (a flagged
delete is backed up first and the backup restores; every delete is in the recovery log)."""
import json
import os
import stat
import subprocess
import sys
import tarfile

import pytest

import proof_fixtures as pf
from conftest import write_config
from fixtures import commit, git

from cleanup_scan import delete, jobs, proof
from cleanup_scan.config import load_config


def setup(tmp_path, name="x", start="origin/staging", branch=True):
    f = pf.base_repo(tmp_path / "r")
    p = pf.worktree(f, name, start=start, branch=branch)
    cfg = load_config(pf.config([f], tmp_path))
    return f, p, cfg


def proven(cfg, tmp_path, p):
    [result] = proof.prove(cfg, [{"category": "worktrees", "path": str(p)}], tmp_path / "out")
    assert result["verdict"] == "prune", result["unproven"]
    return result


def act(cfg, tmp_path, result, **kw):
    return delete.act(cfg, result, tmp_path / "state", **kw)


def log_lines(tmp_path):
    path = tmp_path / "state/recovery.log"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# --- RT-06 ------------------------------------------------------------------------------------------------

def test_rt06_commit_between_proof_and_remove_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    result = proven(cfg, tmp_path, p)
    sha = commit(p, "late.txt", "late\n", "committed after the proof")
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and "HEAD moved" in out["reason"]
    assert p.is_dir() and git(f["repo"], "rev-parse", "f/x") == sha


def test_rt06_file_added_between_proof_and_remove_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    result = proven(cfg, tmp_path, p)
    (p / "late.txt").write_text("new work\n")
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and "changed since" in out["reason"]
    assert (p / "late.txt").read_text() == "new work\n"


def test_rt06_ignored_file_added_inside_a_collapsed_folder_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    (p / "data").mkdir()
    (f["repo"] / "data").mkdir()
    for root in (p, f["repo"]):
        (root / "data/copy.json").write_text("{}\n")
    result = proven(cfg, tmp_path, p)
    (p / "data/new.json").write_text('{"new": true}\n')
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and (p / "data/new.json").exists()


def test_rt06_untracked_file_edited_in_place_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    pf.land_on_staging(f, {"u.txt": "u\n"}, "staging has u")
    (p / "u.txt").write_text("u\n")
    result = proven(cfg, tmp_path, p)
    (p / "u.txt").write_text("U\n")
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and (p / "u.txt").read_text() == "U\n"


def test_rt06_branch_moved_between_proof_and_remove_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    result = proven(cfg, tmp_path, p)
    git(f["repo"], "checkout", "-q", "-b", "elsewhere")
    moved = commit(f["repo"], "m.txt", "m\n", "moved")
    git(f["repo"], "checkout", "-q", "staging")
    git(f["repo"], "update-ref", "refs/heads/f/x", moved)
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and p.is_dir()
    assert git(f["repo"], "rev-parse", "f/x") == moved


def test_rt06_detached_head_commit_is_skipped_and_leaves_the_rescue_ref(tmp_path):
    f, p, cfg = setup(tmp_path, branch=False)
    result = proven(cfg, tmp_path, p)
    tip = result["tip"]
    late = commit(p, "late.txt", "late\n", "detached commit after the proof")
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and p.is_dir()
    assert git(f["repo"], "rev-parse", f"refs/cleanup-rescue/{tip}") == tip
    assert git(p, "rev-parse", "HEAD") == late


def test_rt06_remove_reproves_instead_of_trusting_the_scan(tmp_path):
    f, p, cfg = setup(tmp_path)
    commit(p, "work.txt", "w\n", "unmerged")
    [out] = delete.remove(cfg, [{"category": "worktrees", "id": str(p), "path": str(p), "verdict": "prune"}],
                          tmp_path / "out", tmp_path / "state")
    assert out["status"] == "SKIPPED" and "flag" in out["reason"] and p.is_dir()


# --- IT-03 ------------------------------------------------------------------------------------------------

def test_it03_worktree_deletes_on_the_fixture_states(tmp_path, repo_rw):
    config_path, out = write_config(tmp_path, repo_rw), tmp_path / "out"
    cfg = load_config(config_path)
    items = [{"category": "worktrees", "id": str(p), "path": str(p), "name": p.name}
             for p in repo_rw["worktrees"].values()]
    results = {r["id"]: r for r in delete.remove(cfg, items, out, tmp_path / "state")}
    status = {name: results[str(p)]["status"] for name, p in repo_rw["worktrees"].items()}
    assert {n for n, s in status.items() if s == "REMOVED"} == {"merged", "squashed", "noise-only", "linker", "husk"}
    for name, p in repo_rw["worktrees"].items():
        if status[name] == "SKIPPED":
            assert results[str(p)]["reason"], name
            assert p.is_dir(), name
        elif name != "husk":
            assert not p.exists(), name
    assert status["detached-pushed"] == "SKIPPED"
    assert status["merge-commit-ahead"] == "SKIPPED", "a merge in I..T fails A.2, and A.3 alone never proves (DL-2)"
    listed = git(repo_rw["repo"], "worktree", "list", "--porcelain")
    assert str(repo_rw["worktrees"]["husk"]) not in listed
    assert (repo_rw["worktrees"]["husk"] / "a.txt").exists(), "a husk's folder is left in place"
    branches = git(repo_rw["repo"], "branch", "--format=%(refname:short)").split()
    for name in ("merged", "squashed", "noise-only", "linker"):
        assert f"f/{name}" not in branches, name
    assert "f/husk" in branches and "f/ahead-local" in branches and "f/merge-commit-ahead" in branches
    assert len(log_lines(tmp_path)) == 5


def test_it03_the_canonical_checkout_and_a_missing_folder(tmp_path):
    f, p, cfg = setup(tmp_path)
    [canon] = delete.remove(cfg, [{"category": "worktrees", "id": str(f["repo"]), "path": str(f["repo"])}],
                            tmp_path / "out", tmp_path / "state")
    assert canon["status"] == "SKIPPED" and f["repo"].is_dir()
    import shutil
    shutil.rmtree(p)
    [gone] = delete.remove(cfg, [{"category": "worktrees", "id": str(p), "path": str(p)}],
                           tmp_path / "out", tmp_path / "state")
    assert gone["status"] == "REMOVED", gone
    assert str(p) not in git(f["repo"], "worktree", "list", "--porcelain")


def test_it03_remove_cli_returns_json_per_item(tmp_path):
    f, p, cfg = setup(tmp_path)
    q = pf.worktree(f, "y")
    commit(q, "w.txt", "w\n", "unmerged")
    items = tmp_path / "items.json"
    items.write_text(json.dumps([{"category": "worktrees", "id": str(p), "path": str(p)},
                                 {"category": "worktrees", "id": str(q), "path": str(q)},
                                 {"category": "remote_branches", "id": "r\0refs/remotes/origin/x"}]))
    done = subprocess.run(["python3", "-m", "cleanup_scan", "remove", "--config", str(tmp_path / "config.json"),
                           "--items", str(items), "--out", str(tmp_path / "out"), "--state", str(tmp_path / "state")],
                          capture_output=True, text=True, cwd=str(jobs.Path(jobs.__file__).parent.parent))
    assert done.returncode == 0, done.stderr
    results = json.loads(done.stdout)["results"]
    assert [r["status"] for r in results] == ["REMOVED", "SKIPPED", "SKIPPED"]
    assert "show-only" in results[2]["reason"]


# --- IT-08 ------------------------------------------------------------------------------------------------

def flagged_worktree(tmp_path):
    f, p, cfg = setup(tmp_path)
    sha = commit(p, "work.txt", "unmerged work\n", "unmerged")
    (p / "data").mkdir()
    (p / "data/gold.json").write_text('{"irreplaceable": true}\n')
    (p / "a.txt").write_text("staged version\n")
    git(p, "add", "a.txt")
    (p / "a.txt").write_text("worktree version\n")
    (p / "notes.txt").write_text("untracked notes\n")
    return f, p, cfg, sha


def item(p, **kw):
    return {"category": "worktrees", "id": str(p), "path": str(p), "name": p.name, **kw}


def reviewed(cfg, tmp_path, p, **kw):
    """The item as the pane sends it once the name is typed: with the unproven list (and digest) it showed."""
    [shown] = proof.prove(cfg, [{"category": "worktrees", "path": str(p)}], tmp_path / "out")
    summary = proof.summary(shown)
    return item(p, confirm=p.name, unproven=summary["unproven"], unproven_digest=summary.get("digest"), **kw)


def test_it08_flagged_needs_the_typed_name_and_goes_alone(tmp_path):
    f, p, cfg, _ = flagged_worktree(tmp_path)
    q = pf.worktree(f, "y")
    [no_confirm] = delete.remove(cfg, [item(p)], tmp_path / "out", tmp_path / "state")
    [wrong] = delete.remove(cfg, [item(p, confirm="app-y")], tmp_path / "out", tmp_path / "state")
    batch = delete.remove(cfg, [reviewed(cfg, tmp_path, p), item(q)], tmp_path / "out", tmp_path / "state")
    assert no_confirm["status"] == wrong["status"] == batch[0]["status"] == "SKIPPED"
    assert "one at a time" in batch[0]["reason"] and p.is_dir()
    assert not (tmp_path / "state/backups").exists()


def test_it08_flagged_delete_backs_up_first_and_the_backup_restores(tmp_path):
    f, p, cfg, sha = flagged_worktree(tmp_path)
    [out] = delete.remove(cfg, [reviewed(cfg, tmp_path, p)], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "REMOVED", out
    assert not p.exists()
    backup = tmp_path / "state" / out["backup"]
    assert stat.S_IMODE(backup.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "state/backups").stat().st_mode) == 0o700
    fresh = tmp_path / "restore"
    git(tmp_path, "clone", "-q", str(f["origin"]), str(fresh))
    git(fresh, "fetch", "-q", str(backup / "commits.bundle"), "refs/heads/f/x:refs/heads/restored")
    assert git(fresh, "rev-parse", "restored") == sha
    files = tmp_path / "files"
    with tarfile.open(backup / "files.tar") as tar:
        tar.extractall(files)
    assert (files / "worktree/data/gold.json").read_text() == '{"irreplaceable": true}\n'
    assert (files / "worktree/a.txt").read_text() == "worktree version\n"
    assert (files / "worktree/notes.txt").read_text() == "untracked notes\n"
    assert (files / "index/a.txt").read_text() == "staged version\n"
    [line] = log_lines(tmp_path)
    assert line["path"] == str(p) and line["tip"] == sha and line["backup"] == out["backup"]


def test_it08_every_delete_writes_a_recovery_line_before_acting(tmp_path):
    f, p, cfg = setup(tmp_path)
    [out] = delete.remove(cfg, [item(p)], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "REMOVED"
    [line] = log_lines(tmp_path)
    assert line["repo"] == str(f["repo"]) and line["branch"] == "f/x" and line["proofs"]
    assert line["tip"] == git(f["repo"], "rev-parse", "origin/staging")


def test_it08_backups_older_than_30_days_are_purged(tmp_path):
    f, p, cfg = setup(tmp_path)
    old = tmp_path / "state/backups/2000-01-01/x"
    old.mkdir(parents=True)
    recent = tmp_path / f"state/backups/{delete.today()}/y"
    recent.mkdir(parents=True)
    delete.remove(cfg, [item(p)], tmp_path / "out", tmp_path / "state")
    assert not old.parent.exists() and recent.exists()


def test_never_force_twice_and_never_branch_D():
    for name in ("proof.py", "delete.py"):
        text = (jobs.Path(jobs.__file__).parent / name).read_text()
        assert '"-D"' not in text and "branch -D" not in text and "'-D'" not in text, name
        assert text.count('"--force"') <= 1, name


# --- red-team round 1: each of these lost work on fd452c9 ------------------------------------------------

def test_safe02_dl1_entries_named_git_below_the_root_are_never_removed(tmp_path):
    import test_proof as tp
    for case in (tp.dotgit_folder_inside_a_tracked_folder, tp.nested_repo_inside_a_tracked_path,
                 tp.nested_repo_inside_a_noise_folder, tp.dotgit_folder_in_other_case,
                 tp.untracked_repo_whose_git_folder_is_renamed_in_other_case):
        f = pf.base_repo(tmp_path / case.__name__ / "r")
        target, _ = case(f)
        cfg = load_config(pf.config([f], tmp_path / case.__name__))
        [out] = delete.remove(cfg, [item(jobs.Path(target["path"]))], tmp_path / "out", tmp_path / "state")
        assert out["status"] == "SKIPPED", (case.__name__, out)
        assert any("nested git repository" in u["reason"] for u in out["unproven"]), (case.__name__, out)
        assert os.path.isdir(target["path"]), case.__name__


def test_rt06_dl1_a_nested_git_made_after_the_proof_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    result = proven(cfg, tmp_path, p)
    git(p, "init", "-q", "tools/inner")
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and (p / "tools/inner/.git").is_dir()


def test_safe02_dl2_zero_net_branches_are_never_removed(tmp_path):
    import test_proof as tp
    for case in (tp.work_committed_then_reverted, tp.ours_merge_of_a_deleted_side_branch,
                 tp.local_branch_committed_then_reverted, tp.local_branch_ours_merge):
        f = pf.base_repo(tmp_path / case.__name__ / "r")
        target, _ = case(f)
        cfg = load_config(pf.config([f], tmp_path / case.__name__))
        repo = f["repo"]
        everything = set(git(repo, "rev-list", "--all").split())
        it = item(jobs.Path(target["path"])) if target["category"] == "worktrees" else {
            "category": "local_branches", "id": target["branch"], "repo": target["repo"], "branch": target["branch"]}
        [out] = delete.remove(cfg, [it], tmp_path / "out", tmp_path / "state")
        assert out["status"] == "SKIPPED", (case.__name__, out)
        assert everything <= set(git(repo, "rev-list", "--all").split()), case.__name__


def test_rt06_dl2_a_prune_by_patch_and_tree_writes_the_rescue_ref_first(tmp_path):
    f, p, cfg = setup(tmp_path)
    tip = commit(p, "s.txt", "one\ntwo\n", "the work")
    pf.land_on_staging(f, {"s.txt": "one\ntwo\n"}, "Squashed (#9)")
    [out] = delete.remove(cfg, [item(p)], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "REMOVED" and "deleted" in out["branch"], out
    assert git(f["repo"], "rev-parse", f"refs/cleanup-rescue/{tip}") == tip


def block_rescue_refs(f):
    """An empty read-only refs/cleanup-rescue/ makes every rescue-ref write fail for real, while fetch and every
    other ref still work. Returns the folder, to make writable again."""
    common = git(f["repo"], "rev-parse", "--path-format=absolute", "--git-common-dir")
    folder = jobs.Path(common) / "refs/cleanup-rescue"
    folder.mkdir(exist_ok=True)
    folder.chmod(0o500)
    return folder


def test_rt06_m4_a_failed_rescue_ref_write_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path, branch=False)
    q = pf.worktree(f, "y")
    commit(q, "s.txt", "one\n", "the work")
    pf.land_on_staging(f, {"s.txt": "one\n"}, "Squashed (#9)")
    blocked = block_rescue_refs(f)
    try:
        results = delete.remove(cfg, [item(p), item(q)], tmp_path / "out", tmp_path / "state")
    finally:
        blocked.chmod(0o700)
    assert [r["status"] for r in results] == ["SKIPPED", "SKIPPED"], results
    assert all("rescue" in r["reason"] for r in results)
    assert p.is_dir() and q.is_dir() and "f/y" in git(f["repo"], "branch", "--format=%(refname:short)").split()


def test_rt06_dl3_two_concurrent_removes_never_both_count_each_other(tmp_path):
    f = pf.base_repo(tmp_path / "r")
    x, y = pf.worktree(f, "x"), pf.worktree(f, "y")
    for w in (x, y):
        (w / ".env").write_text("SECRET=only-in-these-two-worktrees\n")
    cfg_path = pf.config([f], tmp_path)
    scanners = str(jobs.Path(jobs.__file__).parent.parent)
    procs = []
    for w in (x, y):
        items = tmp_path / f"items-{w.name}.json"
        items.write_text(json.dumps([item(w)]))
        procs.append(subprocess.Popen([sys.executable, "-m", "cleanup_scan", "remove", "--config", str(cfg_path),
                                       "--items", str(items), "--out", str(tmp_path / "out"), "--state",
                                       str(tmp_path / "state")], cwd=scanners, stdout=subprocess.PIPE, text=True))
    statuses = [json.loads(proc.communicate()[0])["results"][0]["status"] for proc in procs]
    assert "SKIPPED" in statuses, statuses
    assert (x / ".env").exists() or (y / ".env").exists()


def test_rt06_dl3_a_copy_gone_between_proof_and_remove_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    q = pf.worktree(f, "y")
    for w in (p, q):
        (w / ".env").write_text("SECRET=same\n")
    result = proven(cfg, tmp_path, p)
    (q / ".env").unlink()
    out = act(cfg, tmp_path, result)
    assert out["status"] == "SKIPPED" and (p / ".env").exists(), out


def test_it08_dl4_bulk_local_data_cannot_be_deleted_from_the_pane(tmp_path):
    f, p, cfg = setup(tmp_path)
    (p / "data").mkdir()
    for i in range(proof.BULK_FILES + 1):
        (p / f"data/f{i}.bin").write_bytes(b"x")
    (p / "data/customers.sqlite").write_bytes(b"the only copy of the customer db")
    [out] = delete.remove(cfg, [reviewed(cfg, tmp_path, p)], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "SKIPPED" and "by hand" in out["reason"], out
    assert (p / "data/customers.sqlite").exists()


def test_it08_m1_a_confirm_is_bound_to_the_unproven_list_the_pane_showed(tmp_path):
    f, p, cfg = setup(tmp_path)
    (p / ".env").write_text("K=1\n")
    seen = reviewed(cfg, tmp_path, p)
    late = commit(p, "late.py", "new unpushed work\n", "work done after the scan")
    [out] = delete.remove(cfg, [seen], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "SKIPPED" and "changed since you reviewed it" in out["reason"], out
    assert p.is_dir() and git(f["repo"], "rev-parse", "f/x") == late
    for missing in ({"unproven": None, "unproven_digest": None}, {"unproven": [], "unproven_digest": "0"}):
        [out] = delete.remove(cfg, [{**reviewed(cfg, tmp_path, p), **missing}], tmp_path / "out", tmp_path / "state")
        assert out["status"] == "SKIPPED" and p.is_dir(), (missing, out)


def test_it08_m1_a_list_longer_than_the_pane_shows_is_bound_by_its_digest(tmp_path):
    f, p, cfg = setup(tmp_path)
    for i in range(proof.LISTED_MAX + 10):
        (p / f"notes-{i}.txt").write_text(f"{i}\n")
    seen = reviewed(cfg, tmp_path, p)
    assert len(seen["unproven"]) == proof.LISTED_MAX
    [out] = delete.remove(cfg, [seen], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "REMOVED", out
    with tarfile.open(tmp_path / "state" / out["backup"] / "files.tar") as tar:
        assert len([n for n in tar.getnames() if n.startswith("worktree/notes-")]) == proof.LISTED_MAX + 10


def test_it08_unmerged_stage_blobs_are_in_the_backup(tmp_path):
    f, p, cfg = setup(tmp_path)
    (p / "a.txt").write_text("stashed edit\n")
    git(p, "stash")
    commit(p, "a.txt", "committed edit\n", "conflicting work")
    subprocess.run(["git", "stash", "pop"], cwd=p, capture_output=True)
    assert git(p, "ls-files", "-u"), "the fixture needs a conflict"
    [out] = delete.remove(cfg, [reviewed(cfg, tmp_path, p)], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "REMOVED", out
    with tarfile.open(tmp_path / "state" / out["backup"] / "files.tar") as tar:
        blobs = {tar.extractfile(m).read() for m in tar.getmembers() if m.name.startswith("index/")}
    assert {b"stashed edit\n", b"committed edit\n", b"a\n"} <= blobs, blobs


# --- red-team round 2 --------------------------------------------------------------------------------------

def test_rt06_dl6_concurrent_removes_with_different_state_folders_never_both_count_each_other(tmp_path):
    scanners = str(jobs.Path(jobs.__file__).parent.parent)
    for run in range(10):
        root = tmp_path / f"run{run}"
        f = pf.base_repo(root / "r")
        x, y = pf.worktree(f, "x"), pf.worktree(f, "y")
        for w in (x, y):
            (w / ".env").write_text("SECRET=only-in-these-two-worktrees\n")
        cfg_path = pf.config([f], root)
        procs = []
        for w in (x, y):
            items = root / f"items-{w.name}.json"
            items.write_text(json.dumps([item(w)]))
            procs.append(subprocess.Popen([sys.executable, "-m", "cleanup_scan", "remove", "--config", str(cfg_path),
                                           "--items", str(items), "--out", str(root / f"out-{w.name}"), "--state",
                                           str(root / f"state-{w.name}")], cwd=scanners, stdout=subprocess.PIPE, text=True))
        statuses = [json.loads(proc.communicate()[0])["results"][0]["status"] for proc in procs]
        assert statuses != ["REMOVED", "REMOVED"], (run, statuses)
        assert (x / ".env").exists() or (y / ".env").exists(), run


def test_it08_m1_a_listed_file_changed_after_review_is_skipped(tmp_path):
    f, p, cfg = setup(tmp_path)
    (p / ".env").write_text("K=1\n")
    (p / "notes.txt").write_text("v1\n")
    seen = reviewed(cfg, tmp_path, p)
    import time
    time.sleep(0.01)
    (p / ".env").write_text("K=2, a new secret\n")
    (p / "notes.txt").write_text("v2 with more work\n")
    [out] = delete.remove(cfg, [seen], tmp_path / "out", tmp_path / "state")
    assert out["status"] == "SKIPPED" and "changed since you reviewed it" in out["reason"], out
    assert (p / ".env").read_text() == "K=2, a new secret\n"


def test_it08_a_state_folder_that_cannot_be_made_skips_every_item(tmp_path):
    f, p, cfg = setup(tmp_path)
    (tmp_path / "a-file").write_text("not a folder\n")
    results = delete.remove(cfg, [item(p)], tmp_path / "out", tmp_path / "a-file/state")
    assert [r["status"] for r in results] == ["SKIPPED"] and "state folder" in results[0]["reason"], results
    assert p.is_dir()


def test_lock_lookup_fails_closed_when_a_repo_git_folder_cannot_be_found(tmp_path, monkeypatch):
    f, p, cfg = setup(tmp_path)
    item = {"id": str(p), "category": "worktrees", "path": str(p)}
    assert delete._lock_files(cfg, [item])
    real_git = delete.git
    monkeypatch.setattr(delete, "git", lambda cwd, *a: (128, "", "fatal") if "--git-common-dir" in a else real_git(cwd, *a))
    with pytest.raises(OSError):
        delete._lock_files(cfg, [item])
    results = delete.remove(cfg, [item], out_dir=str(tmp_path / "out"), state_dir=str(tmp_path / "state"))
    assert [r["status"] for r in results] == ["SKIPPED"] and "git folder" in results[0]["reason"]
    assert p.is_dir()
