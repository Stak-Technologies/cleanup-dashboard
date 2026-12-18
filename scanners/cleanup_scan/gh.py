"""One `gh pr list` per repo (model-review-checks 3.5), parsed against the recorded contract."""
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

from .cache import write_json_atomic

FIELDS = "number,headRefName,headRefOid,baseRefName,state,mergedAt,title"
LIMIT = 4000
STATES = ("OPEN", "MERGED", "CLOSED")
TTL_SECS = 600


def parse_prs(text):
    """Rows of `gh pr list --json FIELDS`; ValueError naming the first field that breaks the contract."""
    rows = json.loads(text)
    if not isinstance(rows, list):
        raise ValueError("gh pr list output is not a list")
    for i, row in enumerate(rows):
        checks = {
            "number": isinstance(row.get("number"), int),
            "headRefName": isinstance(row.get("headRefName"), str),
            "headRefOid": isinstance(row.get("headRefOid"), str) and bool(re.fullmatch(r"[0-9a-f]{40}", row["headRefOid"])),
            "baseRefName": isinstance(row.get("baseRefName"), str),
            "state": row.get("state") in STATES,
            "mergedAt": row.get("mergedAt") is None or isinstance(row.get("mergedAt"), str),
            "title": row.get("title") is None or isinstance(row.get("title"), str),
        }
        bad = [k for k, ok in checks.items() if not ok]
        if bad:
            raise ValueError(f"gh pr list row {i}: bad {bad[0]}")
    return rows


def cache_file(out_dir, repo):
    return Path(out_dir) / "gh" / (hashlib.sha256(repo.encode()).hexdigest()[:16] + ".json")


def read_cached(out_dir, repo):
    """The last fetched list for `repo` ({at, prs, complete, error}) or None; never runs gh."""
    try:
        return json.loads(cache_file(out_dir, repo).read_text())
    except (OSError, ValueError):
        return None


def pr_list(repo, gh_command, out_dir, ttl=TTL_SECS):
    """{at, prs, complete, error}. prs is None when gh failed; complete is False at the row limit."""
    cached = read_cached(out_dir, repo)
    if cached and time.time() - cached.get("at", 0) < ttl and cached.get("prs") is not None:
        return cached
    argv = list(gh_command) + ["pr", "list", "--state", "all", "--limit", str(LIMIT), "--json", FIELDS]
    try:
        done = subprocess.run(argv, cwd=repo, capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout).strip()[:200] or f"exit {done.returncode}")
        prs = parse_prs(done.stdout)
        result = {"at": time.time(), "prs": prs, "complete": len(prs) < LIMIT, "error": None}
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as err:
        result = {"at": time.time(), "prs": None, "complete": False, "error": f"gh unavailable: {err}"}
    write_json_atomic(cache_file(out_dir, repo), result)
    return result


def by_head(prs):
    """headRefName -> {'merged': newest merged PR, 'open': an open PR}."""
    out = {}
    for pr in sorted(prs or [], key=lambda p: p.get("mergedAt") or ""):
        if pr["state"] == "MERGED":
            out.setdefault(pr["headRefName"], {})["merged"] = pr
        elif pr["state"] == "OPEN":
            out.setdefault(pr["headRefName"], {}).setdefault("open", pr)
    return out


def prefetch(config, out_dir):
    """Refresh every configured repo's list at once (each is one slow network call)."""
    from concurrent.futures import ThreadPoolExecutor

    repos = [r["path"] for r in config["repos"] if Path(r["path"]).is_dir()]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda repo: pr_list(repo, config["gh_command"], out_dir), repos))
