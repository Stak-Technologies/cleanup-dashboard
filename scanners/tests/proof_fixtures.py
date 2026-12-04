"""Small real repos for the delete-proof tests: a bare origin with `staging` and `main`, a canonical clone,
and worktrees added one per case."""
import json
from pathlib import Path

from fixtures import commit, git

IGNORES = "node_modules/\n.next/\n__pycache__/\ndata/\nbuild/\n*.db\n.env\n.claude/\nconfig/.env\n"


def base_repo(root, name="app"):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    origin, repo = root / f"{name}-origin.git", root / name
    git(root, "init", "-q", "--bare", "-b", "staging", str(origin))
    git(root, "clone", "-q", str(origin), str(repo))
    (repo / ".gitignore").write_text(IGNORES)
    git(repo, "add", ".gitignore")
    commit(repo, "a.txt", "a\n", "base")
    git(repo, "push", "-q", "origin", "staging", "staging:main")
    git(repo, "fetch", "-q", "origin")
    return {"root": root, "origin": origin, "repo": repo, "gh": root / f"{name}-gh.json", "prs": []}


def worktree(facts, name, start="origin/staging", branch=True):
    path = facts["root"] / f"{facts['repo'].name}-{name}"
    if branch:
        git(facts["repo"], "worktree", "add", "-q", "-b", f"f/{name}", str(path), start)
    else:
        git(facts["repo"], "worktree", "add", "-q", "--detach", str(path), start)
    return path


def land_on_staging(facts, files, message):
    """Commit `files` ({path: text}) on origin/staging from the canonical checkout, as a squash merge would."""
    repo = facts["repo"]
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
        git(repo, "add", rel)
    git(repo, "commit", "-qm", message)
    git(repo, "push", "-q", "origin", "staging")
    git(repo, "fetch", "-q", "origin")
    return git(repo, "rev-parse", "HEAD")


def add_pr(facts, number, head_name, head_oid, base, state="MERGED"):
    facts["prs"].append({"number": number, "headRefName": head_name, "headRefOid": head_oid, "baseRefName": base,
                         "state": state, "mergedAt": "2026-01-02T00:00:00Z" if state == "MERGED" else None})
    write_gh(facts)


def write_gh(facts, filler=0):
    rows = list(facts["prs"]) + [
        {"number": 10_000 + i, "headRefName": f"x/{i}", "headRefOid": f"{i:040x}", "baseRefName": "staging",
         "state": "CLOSED", "mergedAt": None} for i in range(filler)]
    facts["gh"].write_text(json.dumps(rows))


def config(facts_list, tmp, **extra):
    """Config for one or more fixture repos; gh output is a recorded file per repo (mock-justification: GitHub API,
    not our code). gh is run with the repo as cwd, so the command picks the file beside that repo."""
    for facts in facts_list:
        if not facts["gh"].exists():
            write_gh(facts)
    script = 'cat "../$(basename "$PWD")-gh.json"'
    cfg = {"repos": [str(f["repo"]) for f in facts_list], "gh_command": ["sh", "-c", script, "gh"], "summary_command": ["false"], **extra}
    path = Path(tmp) / "config.json"
    path.write_text(json.dumps(cfg))
    return path
