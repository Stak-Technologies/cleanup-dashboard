"""Plan folders under the plan root: size, age, largest sub-folders, and the facts that gate a
whole-folder delete. The plan helpers here are shared with dev-plan's plan_cleanup.py."""
import json
import os
import re
from pathlib import Path

from . import gh
from .cache import Cached, fingerprint
from .worktrees import run

FINISHED = ("merged", "closed")


def du_kb(path):
    rc, out = run(["du", "-sk", str(path)])
    try:
        return int(out.split()[0]) if rc == 0 else 0
    except (ValueError, IndexError):
        return 0


def front_matter_repos(plan_dir):
    for name in ("00-context.md", "PLAN.md"):
        path = plan_dir / name
        if path.is_file():
            match = re.search(r"^repos:\s*\[([^\]]*)\]", path.read_text(), re.MULTILINE)
            if match:
                return [r.strip().strip("'\"") for r in match.group(1).split(",") if r.strip()]
    return []


def plan_status(plan_dir):
    """`status:` from a schema-2 plan's front matter; None for a legacy plan, which has no such gate."""
    for name in ("00-context.md", "PLAN.md"):
        path = plan_dir / name
        if path.is_file():
            text = path.read_text()
            if re.search(r"^schema:\s*2\s*$", text, re.MULTILINE):
                match = re.search(r"^status:\s*(\w+)", text, re.MULTILINE)
                return match.group(1) if match else "unknown"
    return None


def recorded(plan_dir, key):
    log = plan_dir / "sessions/execution-log.md"
    return set(re.findall(rf"\b{key}=(\S+)", log.read_text())) if log.is_file() else set()


def lane_records(lane_state_dir):
    """[(folder holding the lane's log, lane name)] from lane.sh's state files."""
    records = []
    lane_state_dir = Path(lane_state_dir) if lane_state_dir else None
    for state in sorted(lane_state_dir.glob("*.json")) if lane_state_dir and lane_state_dir.is_dir() else []:
        try:
            record = json.loads(state.read_text())
        except ValueError:
            continue
        records.append((str(Path(str(record.get("log", ""))).parent), record.get("session") or state.stem))
    return records


def plan_lanes(plan_dir, lane_state_dir, records=None):
    """tmux lane names whose lane.sh log lives in this plan's sessions folder."""
    sessions = str((plan_dir / "sessions").resolve())
    return [lane for folder, lane in (records if records is not None else lane_records(lane_state_dir)) if folder == sessions]


def tmux_sessions():
    rc, out = run(["tmux", "ls", "-F", "#S"])
    return set(out.splitlines()) if rc == 0 else set()


def free_text_status(plan_dir):
    """A human-written status line, shown as a hint only: it never gates anything."""
    for name in ("00-context.md", "PLAN.md", "README.md"):
        path = plan_dir / name
        if path.is_file():
            match = re.search(r"^\W*status\W*:\W*(.+)$", path.read_text()[:4000], re.MULTILINE | re.IGNORECASE)
            if match:
                return match.group(1).strip()[:80]
    return None


def facts_gate(facts):
    """Whether the whole folder may go: {allowed, blockers, hints}. Only facts gate it; a status,
    schema-2 or free text, is a hint."""
    blockers, hints = [], []
    for wt in facts.get("worktrees", []):
        if wt["exists"]:
            blockers.append(f"worktree still exists: {wt['path']}")
    for lane in facts.get("live_lanes", []):
        blockers.append(f"tmux lane still running: {lane}")
    if facts.get("open_prs") is None:
        blockers.append("open pull requests could not be checked")
    for pr in facts.get("open_prs") or []:
        blockers.append(f"open PR #{pr['number']} ({pr['headRefName']})")
    if facts.get("status"):
        hints.append(f"status: {facts['status']}")
    elif facts.get("status_text"):
        hints.append(f"status (free text): {facts['status_text']}")
    else:
        hints.append("no status recorded")
    return {"allowed": not blockers, "blockers": blockers, "hints": hints}


def plan_verdict(gate, status):
    if not gate["allowed"]:
        return "keep", "; ".join(gate["blockers"])
    if status in FINISHED:
        return "prune", f"status {status}; no worktree, live lane or open PR remains"
    return "flag", "no worktree, live lane or open PR remains; " + "; ".join(gate["hints"])


def _sizes(plan_dir):
    """du -k to depth 2: {relative path: kb}; '' is the whole folder."""
    rc, out = run(["du", "-k", "-d", "2", str(plan_dir)])
    sizes = {}
    for line in out.splitlines():
        kb, _, path = line.partition("\t")
        if kb.isdigit():
            sizes[os.path.relpath(path, plan_dir) if path != str(plan_dir) else ""] = int(kb)
    return sizes


def _shallow_mtimes(plan_dir):
    """mtime of the folder, its entries and the entries of sessions/: the cache key and the age shown
    (a change deeper down does not move them)."""
    stamps = {}
    for base in (plan_dir, plan_dir / "sessions"):
        try:
            stamps[str(base)] = base.stat().st_mtime
            for entry in os.scandir(base):
                stamps[entry.path] = entry.stat(follow_symlinks=False).st_mtime
        except OSError:
            continue
    return stamps


def _open_prs(plan_dir, config, lists):
    """Open PRs whose head branch carries one of the plan's recorded branch prefixes or its slug.
    None when any configured repo has no gh list to check."""
    prefixes = recorded(plan_dir, "branch_prefix") | {plan_dir.name}
    found = []
    for repo in config["repos"]:
        cached = lists[repo["path"]]
        if not cached or cached.get("prs") is None:
            return None
        found += [pr for pr in cached["prs"] if pr["state"] == "OPEN"
                  and any(pr["headRefName"] == p or pr["headRefName"].startswith(p + "/") for p in prefixes)]
    return found


def scan_category(config, out_dir, progress):
    root = config["plan_root"]
    if not root or not Path(root).is_dir():
        progress.total(0)
        return {"root": root, "error": "plan root not set or not found", "items": [], "stats": {"total": 0, "reused": 0}}
    cached = Cached(Path(out_dir) / "plans.cache.json")
    dirs = sorted(p for p in Path(root).iterdir() if p.is_dir() and not p.name.startswith("."))
    progress.total(len(dirs))
    sessions = tmux_sessions()
    lanes = lane_records(config["tmux"]["lane_state_dir"])
    lists = {r["path"]: gh.read_cached(out_dir, r["path"]) for r in config["repos"]}
    wanted = []
    for plan_dir in dirs:
        stamps = _shallow_mtimes(plan_dir)

        def measure(plan_dir=plan_dir, stamps=stamps):
            sizes = _sizes(plan_dir)
            subs = sorted(((rel, kb) for rel, kb in sizes.items() if rel), key=lambda x: -x[1])
            return {"size_kb": sizes.get("", 0), "mtime": max(stamps.values()) if stamps else None,
                    "largest": [{"path": rel, "size_kb": kb} for rel, kb in subs[:5]],
                    "status": plan_status(plan_dir), "status_text": free_text_status(plan_dir)}

        wanted.append((str(plan_dir), fingerprint(**stamps), measure))
    items = []
    for plan_dir, data in zip(dirs, cached.get_many(wanted, on_done=progress.step)):
        facts = {
            "worktrees": [{"path": p, "exists": Path(p).exists()} for p in sorted(recorded(plan_dir, "worktree"))],
            "live_lanes": [lane for lane in plan_lanes(plan_dir, None, lanes) if lane in sessions],
            "open_prs": _open_prs(plan_dir, config, lists),
            "status": data["status"], "status_text": data["status_text"],
        }
        gate = facts_gate(facts)
        verdict, evidence = plan_verdict(gate, data["status"])
        items.append({"id": str(plan_dir), "category": "plans", "repo": None, "name": plan_dir.name,
                      "path": str(plan_dir), "branch": None, "head": None, "size_kb": data["size_kb"],
                      "mtime": data["mtime"], "verdict": verdict, "evidence": evidence,
                      "facts": {**facts, "gate": gate, "largest": data["largest"]}})
    cached.save()
    items.sort(key=lambda i: -(i["size_kb"] or 0))
    return {"root": root, "items": items, "stats": cached.stats()}
