"""Local and remote branches per repo, with the facts a branch verdict needs (read-only)."""
import subprocess
from pathlib import Path

from . import gh, proof
from .cache import Cached, fingerprint
from .worktrees import run, worktree_list

CHERRY_TIMEOUT_SECS = 10


def classify_branch(f):
    """(verdict, evidence) from gathered facts, or None when the branch is never a row
    (an integration branch, or the branch the canonical checkout is on)."""
    if f["is_integration"] or f["is_current"]:
        return None
    if f["kind"] == "remote" and f.get("remote_exists") is False:
        return "flag", "stale remote ref: origin no longer has this branch (git fetch --prune drops the ref)"
    if f.get("checked_out_in"):
        return "keep", f"checked out in {f['checked_out_in']}"
    if f["merged_into"]:
        return "prune", f"tip is an ancestor of origin/{f['merged_into'][0]}"
    pr = f.get("pr") or {}
    if pr.get("state") == "MERGED" and pr.get("headRefOid") == f["tip"] and pr.get("baseRefName") in f["integration"]:
        return "prune", f"PR #{pr['number']} merged into {pr['baseRefName']} at this exact tip"
    if f.get("cherry") == "equivalent":
        return "prune", f"every commit has an identical patch already on origin/{f['integration'][0]}"
    ahead = f.get("ahead")
    bits = [f"{ahead} commits not on origin/{f['integration'][0]}" if ahead is not None else "not on any integration branch"]
    if pr.get("state") == "OPEN":
        return "keep", "; ".join(bits + [f"open PR #{pr['number']}"])
    if pr.get("state") == "MERGED":
        bits.append(f"PR #{pr['number']} merged into {pr['baseRefName']} (not an integration branch)"
                    if pr.get("baseRefName") not in f["integration"] else
                    f"PR #{pr['number']} merged from an older tip")
    if f["kind"] == "local":
        bits.append("pushed" if f.get("pushed") else "local-only, never pushed")
    return "flag", "; ".join(bits)


def _refs(repo):
    rc, out = run(["git", "for-each-ref", "--format=%(refname)%00%(objectname)%00%(committerdate:unix)",
                   "refs/heads", "refs/remotes/origin"], cwd=repo)
    refs = []
    for line in out.splitlines() if rc == 0 else []:
        name, sha, when = line.split("\0")
        refs.append((name, sha, int(when) if when.isdigit() else None))
    return refs


def _merged_set(repo, target):
    rc, out = run(["git", "for-each-ref", f"--merged={target}", "--format=%(refname)",
                   "refs/heads", "refs/remotes/origin"], cwd=repo)
    return set(out.splitlines()) if rc == 0 else set()


def _remote_heads(repo):
    try:
        done = subprocess.run(["git", "ls-remote", "--heads", "origin"], cwd=repo, capture_output=True,
                              text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        return None
    return {line.split("\trefs/heads/", 1)[1] for line in done.stdout.splitlines() if "\trefs/heads/" in line}


def _cherry(repo, trunk_ref, tip):
    """('equivalent' | 'unique' | None, commits ahead or None)."""
    try:
        done = subprocess.run(["git", "cherry", trunk_ref, tip], cwd=repo, capture_output=True, text=True,
                              timeout=CHERRY_TIMEOUT_SECS)
    except subprocess.TimeoutExpired:
        return {"cherry": None, "ahead": None}
    if done.returncode != 0:
        return {"cherry": None, "ahead": None}
    marks = [line[:1] for line in done.stdout.splitlines()]
    return {"cherry": "equivalent" if marks and "+" not in marks else "unique", "ahead": len(marks)}


def _is_ancestor(repo, a, b):
    return run(["git", "merge-base", "--is-ancestor", a, b], cwd=repo)[0] == 0


def repo_branches(repo, integration, gh_command, out_dir, cached, progress, remote_names, prover=None):
    refs = _refs(repo)
    shas = {name: sha for name, sha, _ in refs}
    present = [b for b in integration if f"refs/remotes/origin/{b}" in shas]
    merged = {b: _merged_set(repo, f"origin/{b}") for b in present}
    checkouts, current = {}, None
    for wt in worktree_list(repo):
        if wt.get("branch"):
            checkouts[wt["branch"]] = wt["path"]
            if Path(wt["path"]).resolve() == Path(repo).resolve():
                current = wt["branch"]
    prs = gh.pr_list(repo, gh_command, out_dir)
    by_tip = {}
    for pr in prs.get("prs") or []:
        if pr["state"] != "CLOSED":
            by_tip.setdefault(pr["headRefOid"], pr)
    heads = gh.by_head(prs.get("prs"))
    trunk_ref = f"origin/{present[0]}" if present else None
    trunk_tip = shas.get(f"refs/remotes/origin/{present[0]}") if present else None
    items = []
    progress.total(progress.m + len(refs))
    for ref, tip, when in refs:
        progress.step()
        if ref.startswith("refs/heads/"):
            kind, name = "local", ref[len("refs/heads/"):]
        else:
            kind, name = "remote", ref[len("refs/remotes/origin/"):]
            if name == "HEAD":
                continue
        slot = heads.get(name, {})
        pr = by_tip.get(tip) or slot.get("open") or slot.get("merged")
        remote_tip = shas.get(f"refs/remotes/origin/{name}")
        facts = {
            "kind": kind, "name": name, "tip": tip, "integration": list(integration),
            "is_integration": name in integration, "is_current": kind == "local" and name == current,
            "checked_out_in": checkouts.get(name) if kind == "local" else None,
            "merged_into": [b for b in present if ref in merged[b]],
            "pr": pr, "remote_exists": (name in remote_names) if kind == "remote" and remote_names is not None else None,
        }
        if facts["is_integration"] or facts["is_current"]:
            continue
        if not facts["merged_into"]:
            def slow_facts(tip=tip, kind=kind, remote_tip=remote_tip):
                found = _cherry(repo, trunk_ref, tip) if trunk_ref else {"cherry": None, "ahead": None}
                if kind == "local":
                    found["pushed"] = bool(remote_tip) and (remote_tip == tip or _is_ancestor(repo, tip, remote_tip))
                return found
            facts.update(cached.get(f"{repo}\0{kind}\0{tip}", fingerprint(tip=tip, trunk=trunk_tip, remote=remote_tip),
                                    slow_facts))
        elif kind == "local":
            facts["pushed"] = remote_tip == tip
        result = classify_branch(facts)
        if result is None:
            continue
        verdict, evidence = result
        # A kept branch (checked out somewhere, or an open PR) is never offered for deletion, so it gets no proof.
        if kind == "local" and prover is not None and verdict != "keep":
            prs_here = [p for p in prover.prs or [] if p["headRefOid"] == tip]
            facts["proof"] = cached.get(f"{repo}\0proof\0{tip}", fingerprint(
                tip=tip, refs=prover.refs, fetch=prover.fetch_error, prs=[prover.prs_complete, prs_here],
                rules=proof.PROOF_RULES),
                lambda tip=tip: _branch_proof(prover, tip), count=False)
        items.append({"id": f"{repo}\0{ref}", "category": f"{kind}_branches", "repo": repo, "name": name,
                      "path": None, "branch": name, "head": tip, "size_kb": None, "mtime": when,
                      "verdict": verdict, "evidence": evidence, "facts": facts})
    note = {"repo": repo, "trunk": trunk_ref, "gh_error": prs.get("error"), "gh_complete": prs.get("complete"),
            "remote_checked": remote_names is not None}
    return items, note


def _branch_proof(prover, tip):
    line, unproven, _ = proof.check_commits(prover, tip)
    return proof.summary({"verdict": "flag" if unproven else "prune", "proofs": [line] if line else [],
                          "unproven": unproven})


def scan_category(config, out_dir, progress):
    from concurrent.futures import ThreadPoolExecutor

    cached = Cached(Path(out_dir) / "branches.cache.json")
    items, repos_out = [], []
    progress.total(0)
    gh.prefetch(config, out_dir)
    present = [r["path"] for r in config["repos"] if Path(r["path"]).is_dir()]
    by_path = {r["path"]: r for r in config["repos"]}
    with ThreadPoolExecutor(max_workers=8) as pool:
        remote_heads = dict(zip(present, pool.map(_remote_heads, present)))
        provers = dict(zip(present, pool.map(lambda p: proof.Repo(
            p, by_path[p]["integration_branches"], config, out_dir, fetch_fresh_secs=None, gh_ttl=gh.TTL_SECS), present)))
    for repo_cfg in config["repos"]:
        if not Path(repo_cfg["path"]).is_dir():
            repos_out.append({"repo": repo_cfg["path"], "error": "repo folder not found"})
            continue
        found, note = repo_branches(repo_cfg["path"], repo_cfg["integration_branches"], config["gh_command"],
                                    out_dir, cached, progress, remote_heads[repo_cfg["path"]],
                                    provers[repo_cfg["path"]])
        items += found
        repos_out.append(note)
    cached.save()
    return {"repos": repos_out, "items": items, "stats": cached.stats()}
