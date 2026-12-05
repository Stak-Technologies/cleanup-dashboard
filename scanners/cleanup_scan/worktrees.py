"""Worktree facts per repo (lifted from worktree-prune-audit scan_worktrees.py; read-only).

The skill keeps its own repo list and CLI; this module holds the scanning functions.
"""
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

# Auto-generated / bot-owned files that show up as "dirty" but aren't real
# uncommitted work. Extend this list if your repos have their own noise
# patterns (e.g. a generated changelog, a lockfile churn bot touches).
DIRTY_NOISE_PATTERNS = [
    r"changelog\.generated\.",
]


def run(cmd, cwd=None, check=False):
    """Run a command, return (returncode, stdout_stripped). Never raises on
    a non-zero exit unless check=True — most of the checks here are
    "does this git invariant hold", where a non-zero exit IS the answer,
    not an error."""
    try:
        result = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, check=check
        )
    except FileNotFoundError:
        # cwd vanished (worktree dir swept, e.g. under /tmp) — treat as failure
        return 127, ""
    return result.returncode, result.stdout.strip()


def worktree_list(repo):
    """Parse `git worktree list --porcelain` into a list of
    {path, head, branch (or None if detached)}."""
    rc, out = run(["git", "worktree", "list", "--porcelain"], cwd=repo)
    if rc != 0:
        print(f"WARN: `git worktree list` failed in {repo}: {out}", file=sys.stderr)
        return []
    entries = []
    cur = {}
    for line in out.splitlines():
        if line.startswith("worktree "):
            if cur:
                entries.append(cur)
            cur = {"path": line[len("worktree "):]}
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):]
        elif line.startswith("branch "):
            ref = line[len("branch "):]
            cur["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        elif line == "detached":
            cur["branch"] = None
    if cur:
        entries.append(cur)
    return entries


def resolve_trunk(repo, trunk_hint):
    """Prefer origin/<trunk_hint>; fall back to origin/main; error out
    if neither exists (better than silently comparing against the wrong
    branch)."""
    for candidate in [trunk_hint, "main"]:
        ref = f"origin/{candidate}"
        rc, _ = run(["git", "rev-parse", "--verify", ref], cwd=repo)
        if rc == 0:
            return ref
    return None


def dirty_count(path):
    rc, out = run(["git", "status", "--porcelain"], cwd=path)
    if rc != 0:
        return None
    lines = [l for l in out.splitlines() if l.strip()]
    noise = re.compile("|".join(DIRTY_NOISE_PATTERNS)) if DIRTY_NOISE_PATTERNS else None
    if noise:
        lines = [l for l in lines if not noise.search(l)]
    return len(lines)


# Ignored paths that are regenerable build output — not irreplaceable data.
REGENERABLE = re.compile(
    r"(^|/)(node_modules|\.next|__pycache__|\.venv|venv|\.pytest_cache|\.mypy_cache|"
    r"\.ruff_cache|dist|build|coverage|\.turbo|\.cache|test-results|playwright-report|\.hypothesis|\.next[^/]*|\.agents|\.codex|\.logs|\.eslintcache|smoke-screenshots|playwright|multi-bin|change_orders|\.claude)(/|$)|tsbuildinfo$|\.generated\.ts$|\.DS_Store$|\.pyc$"
)


def _du_kb(path):
    rc, out = run(["du", "-sk", path])
    try:
        return int(out.split()[0]) if rc == 0 else None
    except (ValueError, IndexError):
        return None


def local_only_data(path):
    """Gitignored / untracked content that git does NOT protect: removing the
    worktree destroys it. Also records ignored symlinks and where they point,
    so a sibling worktree depending on this one's data is detectable."""
    rc, out = run(["git", "status", "--porcelain", "--ignored"], cwd=path)
    if rc != 0:
        return None
    items = []
    for line in out.splitlines():
        if not line.startswith(("!! ", "?? ")):
            continue
        rel = line[3:].strip().rstrip("/")
        if REGENERABLE.search(rel) or rel.startswith(".env"):
            continue
        full = Path(path) / rel
        item = {"path": rel, "kind": "ignored" if line[:2] == "!!" else "untracked"}
        if full.is_symlink():
            item["symlink_to"] = str(full.resolve())
        else:
            item["kb"] = _du_kb(str(full))
        items.append(item)
    return items


def mtime_str(path):
    try:
        ts = Path(path).stat().st_mtime
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except OSError:
        return None


def is_ancestor(repo, ref, trunk):
    rc, _ = run(["git", "merge-base", "--is-ancestor", ref, trunk], cwd=repo)
    return rc == 0


def merged_pr(repo, branch):
    """Most-recently-merged PR from this branch, or None. Includes
    baseRefName so the caller can tell "merged to trunk" (prune-safe) apart
    from "merged to some other plan/feature branch" (content preserved
    elsewhere IF that branch is still alive — the model decides that part)."""
    rc, out = run(
        [
            "gh", "pr", "list", "--head", branch, "--state", "merged",
            "--json", "number,mergedAt,baseRefName,title",
        ],
        cwd=repo,
    )
    if rc != 0 or not out:
        return None
    try:
        prs = json.loads(out)
    except json.JSONDecodeError:
        return None
    if not prs:
        return None
    prs.sort(key=lambda p: p.get("mergedAt") or "", reverse=True)
    return prs[0]


def open_pr(repo, branch):
    rc, out = run(
        ["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number,title"],
        cwd=repo,
    )
    if rc != 0 or not out:
        return None
    try:
        prs = json.loads(out)
    except json.JSONDecodeError:
        return None
    return prs[0] if prs else None


def recent_log(repo, ref, n=8):
    rc, out = run(["git", "log", "--oneline", f"-{n}", ref], cwd=repo)
    if rc != 0:
        return []
    return out.splitlines()


LAST_COMMIT_CLIP = 80


def last_commit_subject(log_lines):
    """Subject of the newest non-merge commit in a `git log --oneline` list, clipped; None when all are merges."""
    for line in log_lines or []:
        subject = line.split(" ", 1)[1] if " " in line else line
        if not subject.startswith("Merge"):
            return subject if len(subject) <= LAST_COMMIT_CLIP else subject[:LAST_COMMIT_CLIP - 1] + "…"
    return None


def gh_available(repo):
    rc, _ = run(["gh", "auth", "status"], cwd=repo)
    return rc == 0


def scan_repo(repo, trunk_hint):
    repo = str(Path(repo).expanduser().resolve())
    trunk = resolve_trunk(repo, trunk_hint)
    gh_ok = gh_available(repo)
    out = {
        "repo": repo,
        "trunk": trunk,
        "gh_authenticated": gh_ok,
        "worktrees": [],
    }
    if trunk is None:
        out["error"] = (
            f"Could not resolve a trunk branch (tried origin/{trunk_hint} and "
            "origin/main) — fix the --trunk flag or check the remote."
        )
        return out

    for wt in worktree_list(repo):
        path = wt["path"]
        branch = wt.get("branch")
        head = wt.get("head")
        is_canonical = Path(path).resolve() == Path(repo).resolve()
        record = {
            "path": path,
            "name": Path(path).name,
            "branch": branch,
            "detached_sha": None if branch else (head[:8] if head else None),
            "is_canonical_checkout": is_canonical,
            "dirty_files": dirty_count(path),
            "mtime": mtime_str(path),
            "size_kb": _du_kb(path),  # disk freed by `git worktree remove` (symlinks not followed)
            "local_only_data": local_only_data(path),
        }

        ref_for_ancestor = branch if branch else head
        record["ancestor_of_trunk"] = (
            is_ancestor(repo, ref_for_ancestor, trunk) if ref_for_ancestor else None
        )

        if not record["ancestor_of_trunk"] and branch and gh_ok:
            m = merged_pr(repo, branch)
            record["merged_pr"] = m
            if not m:
                record["open_pr"] = open_pr(repo, branch)
        elif not gh_ok:
            record["gh_unavailable_note"] = (
                "gh not authenticated in this repo — merge status via PR could "
                "not be checked; ancestor-check result is all you have. Say so "
                "in the audit rather than guessing."
            )

        # Recent history — the model turns this into the one-line "what did
        # this build" description; fetched here so the model doesn't need a
        # separate `git log` call per worktree.
        if ref_for_ancestor:
            record["recent_log"] = recent_log(repo, ref_for_ancestor, n=8)

        # For detached HEADs not resolved as an ancestor: give the model a
        # head start on the patch-identity check by surfacing the top
        # commit's subject line, so it can decide whether to search staging
        # for a matching message and compare patch-ids. Doing the patch-id
        # comparison itself here would be over-mechanizing a step that
        # benefits from judgment (e.g. recognizing "this is just an old
        # checkpoint of another live branch's history").
        if branch is None and head and not record["ancestor_of_trunk"]:
            log = record.get("recent_log") or []
            record["top_commit_subject"] = (
                log[0].split(" ", 1)[1] if log and " " in log[0] else None
            )

        if not is_canonical:
            out["worktrees"].append(record)

    # Cross-worktree dependencies: a symlink in worktree A that points INTO
    # worktree B means B holds data A needs. Mark B so it can never be a prune.
    paths = {w["path"]: w for w in out["worktrees"]}
    for w in out["worktrees"]:
        for item in w.get("local_only_data") or []:
            tgt = item.get("symlink_to")
            if not tgt:
                continue
            for p2, w2 in paths.items():
                if p2 != w["path"] and (tgt == p2 or tgt.startswith(p2 + "/")):
                    w2.setdefault("depended_on_by", []).append(
                        {"worktree": w["name"], "via": item["path"], "target": tgt}
                    )
    for w in out["worktrees"]:
        w["holds_unprotected_data"] = bool(
            [i for i in (w.get("local_only_data") or []) if "symlink_to" not in i and (i.get("kb") or 0) >= 16]
        ) or bool(w.get("depended_on_by"))

    return out


def _git_dir(path):
    dot_git = Path(path) / ".git"
    try:
        text = dot_git.read_text().strip()
    except IsADirectoryError:
        return dot_git
    except OSError:
        return None
    return Path(text[len("gitdir: "):]) if text.startswith("gitdir: ") else None


def _mtime(path):
    try:
        return Path(path).stat().st_mtime
    except (OSError, TypeError):
        return None


def worktree_fingerprint(wt):
    git_dir = _git_dir(wt["path"])
    return {"head": wt.get("head"), "branch": wt.get("branch"),
            "index": _mtime(git_dir / "index") if git_dir else None, "folder": _mtime(wt["path"])}


# The pane reads this output through an engine read capped at 4 MiB; full ignored-file lists once made it 12 MB.
FACT_LIST_CAP = 20


def scan_category(config, out_dir, progress):
    """Pane scan: every non-canonical worktree of the configured repos with its legacy verdict."""
    import datetime

    from concurrent.futures import ThreadPoolExecutor

    from . import gh, proof, summary, verdict
    from .cache import Cached, fingerprint

    noise = verdict.compile_noise(config["noise"]["extra"])
    cached = Cached(Path(out_dir) / "worktrees.cache.json")
    repos_out, items = [], []
    plan = [(r, worktree_list(r["path"])) for r in config["repos"] if Path(r["path"]).is_dir()]
    gh.prefetch(config, out_dir)
    with ThreadPoolExecutor(max_workers=8) as pool:
        provers = dict(zip([r["path"] for r, _ in plan], pool.map(lambda r: proof.Repo(
            r["path"], r["integration_branches"], config, out_dir, fetch_fresh_secs=None, gh_ttl=gh.TTL_SECS), [r for r, _ in plan])))
    env = proof.Environment(provers.values())
    # Each worktree counts twice, facts then proof, so the pane sees the proof phase move rather than call it stalled.
    progress.total(2 * sum(len(wts) for _, wts in plan))
    today = datetime.date.today()
    evidences = []
    for repo_cfg, wts in plan:
        repo = repo_cfg["path"]
        trunk = resolve_trunk(repo, repo_cfg["integration_branches"][0])
        repo_out = {"repo": repo, "trunk": trunk}
        repos_out.append(repo_out)
        if trunk is None:
            repo_out["error"] = f"no origin/{repo_cfg['integration_branches'][0]} or origin/main"
            progress.step(2 * len(wts))
            continue
        prs = gh.pr_list(repo, config["gh_command"], out_dir)
        repo_out["gh_error"] = prs.get("error")
        heads = gh.by_head(prs.get("prs"))
        wanted = []
        for wt in wts:
            path = wt["path"]
            if Path(path).resolve() == Path(repo).resolve():
                progress.step(2)
                continue

            def facts(wt=wt, path=path):
                branch, head = wt.get("branch"), wt.get("head")
                ref = branch if branch else head
                return {
                    "path": path, "name": Path(path).name, "branch": branch, "head": head,
                    "detached_sha": None if branch else (head[:8] if head else None),
                    "dirty_files": dirty_count(path), "mtime": mtime_str(path), "mtime_ts": _mtime(path),
                    "size_kb": _du_kb(path), "local_only_data": local_only_data(path),
                    "recent_log": recent_log(repo, ref, n=8) if ref else [],
                    # A worktree folder that is gone (a deleted temp dir) has nothing on disk to inspect.
                    "inspected": list(verdict.inspect(path, repo, noise)) if Path(path).is_dir() else [[], []],
                    "missing": not Path(path).is_dir(),
                }

            fp = fingerprint(**worktree_fingerprint(wt), noise=config["noise"]["extra"])
            wanted.append((repo + "\0" + path, fp, facts))
        records = [dict(r) for r in cached.get_many(wanted, on_done=progress.step)]
        # The one trunk-dependent fact is cheap, so it is taken fresh and a trunk move reuses every cached fact.
        with ThreadPoolExecutor(max_workers=8) as pool:
            ancestry = list(pool.map(lambda w: is_ancestor(repo, w["branch"] or w["head"], trunk)
                                     if w["branch"] or w["head"] else None, records))
        for record, ancestor in zip(records, ancestry):
            record["ancestor_of_trunk"] = ancestor
            pr = heads.get(record["branch"] or "", {})
            record["merged_pr"], record["open_pr"] = pr.get("merged"), pr.get("open")
        for w in records:
            for item in w.get("local_only_data") or []:
                tgt = item.get("symlink_to")
                for w2 in records:
                    if tgt and w2 is not w and (tgt == w2["path"] or tgt.startswith(w2["path"] + "/")):
                        w2.setdefault("depended_on_by", []).append(
                            {"worktree": w["name"], "via": item["path"], "target": tgt})
        _, remote_refs = run(["git", "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes"], cwd=repo)
        remotes_fp = fingerprint(refs=remote_refs)
        prover = provers[repo]
        contents = _proof_contents(cached, prover, records, wanted, progress)
        for w, content in zip(records, contents):
            w["proof"] = proof.summary(proof.prove_worktree(prover, env, w["path"], [proof.norm(w["path"])], content))
        # classify runs cherry and `branch -r --contains`, slow on repos with many remote branches.
        verdicts = cached.get_many([(key + "\0verdict", fingerprint(
            item=fp, remotes=remotes_fp, trunk=trunk, ancestor=w["ancestor_of_trunk"], age=verdict.age_bucket(w, today),
            depended_on_by=w.get("depended_on_by"), merged=w["merged_pr"], open=w["open_pr"]),
            lambda w=w: list(verdict.classify(w, repo, trunk, today, noise, inspected=tuple(w["inspected"]))))
            for w, (key, fp, _) in zip(records, wanted)], count=False)
        for w, (verdict_name, evidence) in zip(records, verdicts):
            if w.get("missing"):
                evidence = "folder is gone; git still lists it (git worktree prune clears it). " + evidence
            items.append({
                "id": w["path"], "category": "worktrees", "repo": repo, "name": w["name"], "path": w["path"],
                "branch": w["branch"], "head": w["head"], "size_kb": w["size_kb"], "mtime": w["mtime_ts"],
                "verdict": verdict_name, "evidence": verdict.plain(evidence),
                "facts": {"last_commit": last_commit_subject(w["recent_log"]),
                          "ancestor_of_trunk": w["ancestor_of_trunk"], "dirty": w["inspected"][0],
                          "unique_ignored": w["inspected"][1][:FACT_LIST_CAP],
                          "unique_ignored_count": len(w["inspected"][1]), "depended_on_by": w.get("depended_on_by", []),
                          "merged_pr": w["merged_pr"], "open_pr": w["open_pr"], "trunk": trunk,
                          "missing": w.get("missing", False), "proof": w["proof"]},
            })
            pr = w["merged_pr"] or w["open_pr"] or {}
            subjects = [line.split(" ", 1)[1] if " " in line else line for line in w["recent_log"]]
            evidences.append(summary.evidence_for(w["name"], w["branch"], pr.get("title"), subjects))
    cached.save()
    sentences = summary.summarize(config["summary_command"], out_dir, evidences)
    for item, evidence in zip(items, evidences):
        item["facts"]["work_summary"] = sentences.get(summary.key_of(evidence))
    return {"repos": repos_out, "items": items, "stats": cached.stats()}


def _proof_contents(cached, prover, records, wanted, progress):
    """`proof.prove_content` per record (None where the folder or its `.git` link is gone). Check A is cached on the
    tip, the integration refs and the PRs; `proof.local_state` takes the worktree's inventory fresh each scan and reuses only check D's file comparison."""
    from concurrent.futures import ThreadPoolExecutor

    from . import proof
    from .cache import fingerprint

    entries = [prover.entry(w["path"]) if Path(w["path"], ".git").exists() else None for w in records]
    live = [i for i, entry in enumerate(entries) if entry]
    commits = dict(zip(live, cached.get_many([
        (wanted[i][0] + "\0commits", fingerprint(**proof.commit_inputs(prover, entries[i]["head"])),
         lambda i=i: list(proof.check_commits(prover, entries[i]["head"]))) for i in live], count=False)))
    progress.step(len(records) - len(live))
    checkouts = proof.other_checkouts(prover.path, prover.worktrees, [])
    step_lock = threading.Lock()

    def local_of(i):
        key = wanted[i][0] + "\0data"
        state = proof.local_state(prover, records[i]["path"], [proof.norm(records[i]["path"])], cached.peek(key))
        with step_lock:
            progress.step()
        return state

    with ThreadPoolExecutor(max_workers=8) as pool:
        local = dict(zip(live, pool.map(local_of, live)))
    for i, state in local.items():
        if state["data"] is not None:
            cached.put(wanted[i][0] + "\0data", state["data"])
    def content_of(i):
        if i not in local:
            return None
        try:
            return proof.prove_content(prover, records[i]["path"], [proof.norm(records[i]["path"])],
                                       commits=commits[i], local=local[i])
        except OSError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(content_of, range(len(records))))


SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", "Library"}


def find_repos(roots, max_depth=4, min_worktrees=2):
    """Canonical checkouts (a `.git` folder) under `roots` with at least `min_worktrees` worktrees."""
    found = []
    for root in roots:
        root = Path(root).expanduser()
        base_depth = len(root.parts)
        for dirpath, dirnames, _ in os.walk(root):
            if (Path(dirpath) / ".git").is_dir():
                count = len(worktree_list(dirpath))
                if count >= min_worktrees:
                    found.append({"path": str(Path(dirpath).resolve()), "worktrees": count})
                dirnames[:] = []
                continue
            if len(Path(dirpath).parts) - base_depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
    return sorted({r["path"]: r for r in found}.values(), key=lambda r: r["path"])
