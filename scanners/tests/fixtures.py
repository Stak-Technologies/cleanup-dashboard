"""Real git repos in named states for the scanner tests (no mocks of our own code).

Commit dates are pinned so every sha, and so every golden, is the same on every run.
"""
import json
import os
import subprocess
from pathlib import Path

FIXED_DATE = "2026-01-01T00:00:00Z"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_AUTHOR_DATE": FIXED_DATE,
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_COMMITTER_DATE": FIXED_DATE,
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
}

STATES = ["merged", "squashed", "ahead-pushed", "ahead-local", "dirty", "unique-ignored", "noise-only",
          "symlinked-into", "linker", "detached-pushed", "husk", "merge-commit-ahead"]


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env={**os.environ, **GIT_ENV})
    assert done.returncode == 0, f"git {' '.join(args)} in {cwd}: {done.stderr}"
    return done.stdout.strip()


def commit(cwd, name, text, message):
    path = Path(cwd) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-qm", message)
    return git(cwd, "rev-parse", "HEAD")


def build_repo(root):
    """Bare origin + canonical clone `app` with worktrees `app-<state>` beside it. Returns facts."""
    Path(root).mkdir(parents=True, exist_ok=True)
    root = Path(root).resolve()
    origin, repo = root / "origin.git", root / "app"
    git(root, "init", "-q", "--bare", "-b", "staging", str(origin))
    git(root, "clone", "-q", str(origin), str(repo))
    (repo / ".gitignore").write_text("node_modules/\n.next/\ndata/\n")
    git(repo, "add", ".gitignore")
    commit(repo, "a.txt", "a\n", "base")
    git(repo, "push", "-q", "origin", "staging")
    git(repo, "push", "-q", "origin", "staging:main")
    wt = {s: root / f"app-{s}" for s in STATES}
    shas = {}

    git(repo, "worktree", "add", "-q", "-b", "f/merged", str(wt["merged"]))
    shas["merged"] = commit(wt["merged"], "merged.txt", "m\n", "merged work")
    git(repo, "merge", "-q", "--ff-only", "f/merged")

    git(repo, "worktree", "add", "-q", "-b", "f/squashed", str(wt["squashed"]))
    commit(wt["squashed"], "sq.txt", "one\n", "squash part 1")
    shas["squashed"] = commit(wt["squashed"], "sq.txt", "one\ntwo\n", "squash part 2")
    git(wt["squashed"], "push", "-q", "origin", "f/squashed")
    commit(repo, "sq.txt", "one\ntwo\n", "Squashed PR (#7)")
    git(repo, "push", "-q", "origin", "staging")

    git(repo, "worktree", "add", "-q", "-b", "f/ahead-pushed", str(wt["ahead-pushed"]))
    shas["ahead-pushed"] = commit(wt["ahead-pushed"], "ap.txt", "ap\n", "pushed but unmerged")
    git(wt["ahead-pushed"], "push", "-q", "origin", "f/ahead-pushed")

    git(repo, "worktree", "add", "-q", "-b", "f/ahead-local", str(wt["ahead-local"]))
    shas["ahead-local"] = commit(wt["ahead-local"], "al.txt", "al\n", "local only work")

    git(repo, "worktree", "add", "-q", "-b", "f/dirty", str(wt["dirty"]))
    (wt["dirty"] / "a.txt").write_text("edited\n")

    git(repo, "worktree", "add", "-q", "-b", "f/unique-ignored", str(wt["unique-ignored"]))
    (wt["unique-ignored"] / "data").mkdir()
    (wt["unique-ignored"] / "data/gold.json").write_text('{"irreplaceable": true}\n')

    git(repo, "worktree", "add", "-q", "-b", "f/noise-only", str(wt["noise-only"]))
    for rel in ("node_modules/x/index.js", ".next/cache.bin"):
        (wt["noise-only"] / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt["noise-only"] / rel).write_text("noise\n")

    git(repo, "worktree", "add", "-q", "-b", "f/symlinked-into", str(wt["symlinked-into"]))
    git(repo, "worktree", "add", "-q", "-b", "f/linker", str(wt["linker"]))
    (wt["linker"] / "shared-a").symlink_to(wt["symlinked-into"] / "a.txt")

    git(repo, "worktree", "add", "-q", "--detach", str(wt["detached-pushed"]), "f/ahead-pushed")

    git(repo, "worktree", "add", "-q", "-b", "f/husk", str(wt["husk"]))
    (wt["husk"] / ".git").unlink()

    git(repo, "worktree", "add", "-q", "-b", "f/merge-commit-ahead", str(wt["merge-commit-ahead"]), "staging~1")
    git(wt["merge-commit-ahead"], "merge", "-q", "--no-ff", "-m", "Merge staging into stale branch", "staging")
    shas["merge-commit-ahead"] = git(wt["merge-commit-ahead"], "rev-parse", "HEAD")

    git(repo, "branch", "-q", "f/stale-local", "staging~1")
    git(repo, "branch", "-q", "f/orphan-local", "staging")
    git(repo, "branch", "-q", "f/pushed-only", "staging")
    git(repo, "branch", "-q", "f/gone", "staging")
    for branch, name in (("f/orphan-local", "ol.txt"), ("f/pushed-only", "po.txt"), ("f/gone", "g.txt")):
        tree = git(repo, "rev-parse", f"{branch}^{{tree}}")
        sha = git(repo, "commit-tree", tree, "-p", branch, "-m", f"work on {branch}")
        git(repo, "update-ref", f"refs/heads/{branch}", sha)
        shas[branch] = sha
    git(repo, "push", "-q", "origin", "f/pushed-only", "f/gone")
    git(repo, "fetch", "-q", "origin")
    git(origin, "update-ref", "-d", "refs/heads/f/gone")
    git(repo, "push", "-q", "origin", "staging")
    git(repo, "fetch", "-q", "origin")
    shas["staging"] = git(repo, "rev-parse", "origin/staging")
    return {"root": root, "origin": origin, "repo": repo, "worktrees": wt, "shas": shas}


def short_tmux_dir():
    """tmux sockets need a short path; pytest's tmp_path is too long on macOS."""
    import tempfile
    return Path(tempfile.mkdtemp(prefix=f"cdtest-{os.getpid()}-", dir="/tmp"))


def gh_fixture(facts, path):
    """`gh pr list --json` rows for the fixture repo, in the shape of tests/fixtures/gh-pr-list.json."""
    s = facts["shas"]
    rows = [
        {"number": 7, "headRefName": "f/squashed", "headRefOid": s["squashed"], "baseRefName": "staging",
         "state": "MERGED", "mergedAt": "2026-01-02T00:00:00Z"},
        {"number": 8, "headRefName": "f/ahead-pushed", "headRefOid": s["ahead-pushed"], "baseRefName": "plan-x/main",
         "state": "MERGED", "mergedAt": "2026-01-02T00:00:00Z"},
        {"number": 9, "headRefName": "f/ahead-local", "headRefOid": "0" * 40, "baseRefName": "staging",
         "state": "OPEN", "mergedAt": None},
    ]
    Path(path).write_text(json.dumps(rows))
    return path
