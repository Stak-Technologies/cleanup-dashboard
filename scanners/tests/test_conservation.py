"""SAFE-01 content conservation: snapshot every file (no noise filter), every index blob and every commit of every
worktree in the fixture matrix; run "delete all prune"; everything that is gone must still be reachable from
origin/<integration> or a surviving checkout, or sit under PROOF_NOISE."""
import hashlib
import json
import os

import proof_fixtures as pf
from conftest import write_config
from fixtures import commit, git

from cleanup_scan import delete, jobs, proof
from cleanup_scan.config import load_config


def blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def worktree_paths(repo):
    return [w["path"] for w in proof.worktree_entries(repo) if os.path.realpath(w["path"]) != os.path.realpath(repo)]


def snapshot(repo):
    # A symlink is a pointer, not content: deleting it leaves its target, which is checked where it lives.
    files, index = {}, {}
    for root in worktree_paths(repo):
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not (dirpath == root and d == ".git")]
            for name in filenames:
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root)
                if rel == ".git":
                    continue
                if not os.path.islink(full):
                    files[(root, rel)] = blob_id(open(full, "rb").read())
        rc, out, _ = proof.git(root, "ls-files", "-s", "-z")
        for rec in out.split("\0") if rc == 0 else []:
            if rec:
                meta, rel = rec.split("\t", 1)
                index[(root, rel)] = meta.split(" ")[1]
    commits = set(git(repo, "rev-list", "--all").split())
    commits |= {w["head"] for w in proof.worktree_entries(repo) if w["head"]}
    return files, index, commits


def extra_states(f):
    """Matrix states beyond the P1 fixture: prunable ones the proof must get right, and flagged ones."""
    repo = f["repo"]
    (repo / ".env").write_text("SECRET=same\n")
    p = pf.worktree(f, "env-same", start="staging")
    (p / ".env").write_text("SECRET=same\n")
    for rel in ("pkg/node_modules/y.js", ".next/c.bin", "node_modules/.bin/tool"):
        (p / rel).parent.mkdir(parents=True, exist_ok=True)
        (p / rel).write_text("regenerable\n")
    q = pf.worktree(f, "untracked-upstream", start="staging")
    (q / "x.txt").write_text("x\n")
    pf.land_on_staging(f, {"x.txt": "x\n"}, "x lands on staging")
    u = pf.worktree(f, "unique-db", start="staging")
    (u / "local.db").write_bytes(b"only here")
    m = pf.worktree(f, "staged-equal", start="staging")
    commit(repo, "y.txt", "y\n", "y on staging")
    git(repo, "push", "-q", "origin", "staging")
    git(repo, "fetch", "-q", "origin")
    (m / "y.txt").write_text("y\n")
    git(m, "add", "y.txt")


def test_safe01_delete_all_prune_conserves_every_file_blob_and_commit(tmp_path):
    import fixtures
    facts = fixtures.build_repo(tmp_path / "rw")
    f = {**facts, "gh": tmp_path / "unused.json", "prs": []}
    (f["repo"] / ".gitignore").write_text(pf.IGNORES)
    git(f["repo"], "add", ".gitignore")
    git(f["repo"], "commit", "-qm", "wider ignores")
    git(f["repo"], "push", "-q", "origin", "staging")
    extra_states(f)
    repo = facts["repo"]
    config_path, out = write_config(tmp_path, facts), tmp_path / "out"
    cfg = load_config(config_path)
    before_files, before_index, before_commits = snapshot(repo)
    assert jobs.run_scan("worktrees", config_path, out) == 0
    rows = json.loads((out / "worktrees.json").read_text())["items"]
    prune = [r for r in rows if r["facts"]["proof"]["verdict"] == "prune"]
    results = delete.remove(cfg, prune, out, tmp_path / "state")
    removed = [r for r in results if r["status"] == "REMOVED"]
    assert len(removed) >= 8, results
    assert any(r["path"].endswith("unique-db") for r in rows if r["facts"]["proof"]["verdict"] == "flag")

    integration = ["origin/staging", "origin/main"]
    reachable = set(git(repo, "rev-list", "--objects", *integration).split())
    survivors = [str(repo)] + [p for p in worktree_paths(repo) if os.path.isdir(p)]
    surviving_blobs = set()
    for root in survivors:
        rc, out_ls, _ = proof.git(root, "ls-files", "-s", "-z")
        surviving_blobs |= {rec.split(" ")[1] for rec in out_ls.split("\0") if rec}

    def survives(root, rel, blob):
        if os.path.isdir(root) and os.path.isfile(os.path.join(root, rel)) and not os.path.islink(os.path.join(root, rel)):
            if blob_id(open(os.path.join(root, rel), "rb").read()) == blob:
                return "still there"
        if proof.under_noise(rel):
            return "regenerable"
        if blob in reachable:
            return "in origin integration"
        for other in survivors:
            copy = os.path.join(other, rel)
            if os.path.isfile(copy) and not os.path.islink(copy) and blob_id(open(copy, "rb").read()) == blob:
                return "copy in a surviving checkout"
        return None

    lost = [(root, rel) for (root, rel), blob in before_files.items() if not survives(root, rel, blob)]
    assert not lost, lost
    lost_index = [(root, rel) for (root, rel), blob in before_index.items()
                  if blob not in reachable and blob not in surviving_blobs and not survives(root, rel, blob)]
    assert not lost_index, lost_index
    after_commits = set(git(repo, "rev-list", "--all").split())
    for sha in before_commits - after_commits:
        in_integration = any(proof.git(repo, "merge-base", "--is-ancestor", sha, ref)[0] == 0
                             or proof._merge_tree_is_noop(repo, ref, git(repo, "rev-parse", ref), sha)
                             for ref in integration)
        assert in_integration, f"commit {sha} is gone and its content is not on an integration branch"
    assert {r["path"] for r in prune if not os.path.exists(r["path"])}, "nothing was deleted, so nothing was tested"
