"""The pane's delete path (04-p2-safe-delete.md, "Doing the delete"). Every item is re-proven at click time and
pinned right before acting; anything that disagrees is SKIPPED with the reason. Branches go by compare-and-delete
on the proven sha. Plan folders go to the macOS Trash. Flagged items go one at a time, after a typed confirm and a
backup. The legacy review-markdown remover (legacy_remove.py) is a separate path and is never called from here."""
import contextlib
import datetime
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

from . import gh, plans, proof, tmux
from .proof import git, inside, norm

BACKUP_DAYS = 30
TRASH = "/usr/bin/trash"
HARD_CHECKS = ("E", "F")
LOCK_WAIT_SECS = 30


def today():
    return datetime.date.today().isoformat()


def _private_dir(path):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def log(state_dir, record):
    """Appended before the action it records, so a crash mid-delete still leaves the line."""
    _private_dir(state_dir)
    path = Path(state_dir) / "recovery.log"
    with open(path, "a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **record}) + "\n")
    os.chmod(path, 0o600)


def purge_old_backups(state_dir, days=BACKUP_DAYS):
    root = Path(state_dir) / "backups"
    cutoff = datetime.date.today() - datetime.timedelta(days=days)
    for day in root.iterdir() if root.is_dir() else []:
        try:
            stamp = datetime.date.fromisoformat(day.name)
        except ValueError:
            continue
        if stamp < cutoff:
            shutil.rmtree(day)


def _backup_dir(state_dir, name):
    for parent in (Path(state_dir), Path(state_dir) / "backups", Path(state_dir) / "backups" / today()):
        _private_dir(parent)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name) or "item"
    target, n = Path(state_dir) / "backups" / today() / safe, 1
    while target.exists():
        n += 1
        target = target.with_name(f"{safe}-{n}")
    return _private_dir(target)


def _bundle(repo, ref, tip, integration_shas, dest):
    """`git bundle` of the commits of `ref` not on any integration branch; None when there are none."""
    nots = [f"^{sha}" for sha in integration_shas]
    rc, count, _ = git(repo, "rev-list", "--count", tip, *nots)
    if rc != 0 or count.strip() == "0":
        return None
    path = Path(dest) / "commits.bundle"
    rc, _, err = git(repo, "bundle", "create", "--quiet", str(path), ref, *(["--not", *integration_shas] if integration_shas else []))
    if rc != 0:
        raise RuntimeError(f"git bundle failed: {err.strip()}")
    return path


def _tar_unproven(repo, worktree, unproven, dest):
    """files.tar: worktree/<path> for every unproven file or folder on disk, index/<path> for its staged blob."""
    path = Path(dest) / "files.tar"
    with tarfile.open(path, "w") as tar:
        for u in unproven:
            rel = u.get("path")
            if not rel or os.path.isabs(rel):
                continue
            full = os.path.join(worktree, rel.rstrip("/"))
            if os.path.lexists(full):
                tar.add(full, arcname=f"worktree/{rel.rstrip('/')}", recursive=True)
            blobs = {f"index/{rel}": u["index_blob"]} if u.get("index_blob") else {}
            blobs.update({f"index/{rel}~stage{stage}": sha for stage, sha in (u.get("stage_blobs") or {}).items()})
            for name, sha in blobs.items():
                rc, blob, _ = git(repo, "cat-file", "blob", sha, text=False)
                if rc == 0:
                    info = tarfile.TarInfo(name)
                    info.size = len(blob)
                    tar.addfile(info, io.BytesIO(blob))
    return path


def _skip(result, reason, **extra):
    return {"status": "SKIPPED", "reason": reason, **extra}


def _guard_flagged(result, name, confirm, alone, shown=None):
    """None when a flagged item may go, else the reason it may not. `shown` is (unproven list, digest) as the pane
    displayed them. A tmux row has no proof: its empty unproven list always matches."""
    hard = [u["reason"] for u in result["unproven"] if u["check"] in HARD_CHECKS or u.get("hard")]
    if hard:
        return "cannot be deleted: " + "; ".join(hard)
    if not alone:
        return "flagged items are deleted one at a time"
    if confirm != name:
        return f"flagged: type its name ({name}) to confirm"
    return _unreviewed(result["unproven"], shown)


def _unreviewed(unproven, shown):
    """Why the fresh unproven list is not what the user confirmed, or None. It may shrink; it may not grow."""
    shown_list, shown_digest = shown or (None, None)
    if shown_digest and shown_digest == proof.unproven_digest(unproven):
        return None
    seen = [proof.unproven_key(u) for u in shown_list or []]
    new = [u for u in unproven if proof.unproven_key(u) not in seen]
    if not new:
        return None
    more = f" (+{len(new) - 1} more)" if len(new) > 1 else ""
    first = new[0].get("sha", "")[:8] or new[0].get("path") or new[0]["reason"]
    return f"changed since you reviewed it: {first}{more} is not on the list you confirmed; scan again and review it"


def _branch_guard(repo, cfg_repo, branch, entries):
    """None when `branch` may be deleted, else why it is kept."""
    if branch in cfg_repo["integration_branches"]:
        return "integration branch"
    rc, head, _ = git(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if rc == 0 and head.strip() == f"origin/{branch}":
        return "the remote's default branch"
    for e in entries:
        if e["branch"] == branch:
            return f"checked out in {e['path']}"
    return _returning_to(repo, branch)


def _returning_to(repo, branch):
    """A worktree mid-rebase or mid-bisect shows as detached, yet will return to `branch` when it finishes."""
    _, common, _ = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    base = Path(common.strip())
    git_dirs = [base] + (sorted((base / "worktrees").iterdir()) if (base / "worktrees").is_dir() else [])
    for git_dir in git_dirs:
        for name, doing in (("rebase-merge/head-name", "rebasing"), ("rebase-apply/head-name", "rebasing"),
                            ("BISECT_START", "bisecting")):
            try:
                text = (git_dir / name).read_text().strip()
            except OSError:
                continue
            if text in (f"refs/heads/{branch}", branch):
                return f"a worktree is {doing} it ({git_dir.name})"
    return None


def _rescue(repo, tip):
    """None once refs/cleanup-rescue/<tip> holds the commit, else why it could not be written."""
    rc, _, err = git(repo, "update-ref", f"refs/cleanup-rescue/{tip}", tip)
    return None if rc == 0 else f"could not write the rescue ref refs/cleanup-rescue/{tip[:8]}: {err.strip()[:160]}"


def _delete_branch(repo, cfg_repo, branch, tip):
    """(deleted?, note). Compare-and-delete: git refuses if the branch moved off the proven sha."""
    why = _branch_guard(repo, cfg_repo, branch, proof.worktree_entries(repo))
    if why:
        return False, f"branch {branch} kept: {why}"
    rc, _, err = git(repo, "update-ref", "-d", f"refs/heads/{branch}", tip)
    if rc != 0:
        return False, f"branch {branch} kept: it moved since the proof ({err.strip()[:120]})"
    return True, f"branch {branch} deleted"


def _cfg_repo(config, repo):
    return next(c for c in config["repos"] if norm(c["path"]) == norm(repo))


def act(config, result, state_dir, confirm=None, alone=True, name=None, shown=None):
    """Delete one proven item, pinning it first. `result` is a fresh proof.prove() result; `shown` is the
    (unproven list, digest) the user confirmed a flagged item on."""
    if result.get("category") == "local_branches":
        return _act_branch(config, result, state_dir, confirm, alone, shown)
    path, repo = result.get("path"), result.get("repo")
    name = name or (os.path.basename(path.rstrip("/")) if path else "")
    if not repo:
        return _skip(result, "; ".join(u["reason"] for u in result["unproven"]))
    backup = None
    if result["verdict"] == "flag":
        why = _guard_flagged(result, name, confirm, alone, shown)
        if why:
            return _skip(result, why, unproven=result["unproven"])
    if result.get("husk"):
        return _act_husk(result, state_dir, name)
    tip = result["tip"]
    if result.get("detached") or result.get("rescue"):
        why = _rescue(repo, tip)
        if why:
            return _skip(result, why)
    if result["verdict"] == "flag":
        dest = _backup_dir(state_dir, name)
        ref = f"refs/heads/{result['branch']}" if result["branch"] else f"refs/cleanup-rescue/{tip}"
        integration = [sha for sha in _integration_shas(repo, result["integration"])]
        _bundle(repo, ref, tip, integration, dest)
        _tar_unproven(repo, path, result["unproven"], dest)
        backup = str(dest.relative_to(state_dir))
    moved = _pin_moved(path, result)
    if moved:
        return _skip(result, moved, backup=backup)
    log(state_dir, {"action": "worktree remove", "repo": repo, "path": path, "branch": result["branch"], "tip": tip,
                    "proofs": result["proofs"], "unproven": result["unproven"], "backup": backup})
    rc, _, err = git(repo, "worktree", "remove", path)
    if rc != 0 and "modified or untracked" in err:
        moved = _pin_moved(path, result)
        if moved:
            return _skip(result, moved, backup=backup)
        # Allowed only here: what is left is exactly what the proof covered (or backed up), re-pinned just now.
        rc, _, err = git(repo, "worktree", "remove", "--force", path)
    if rc != 0:
        return _skip(result, f"git refused to remove it (a defect, please report): {err.strip()[:200]}", backup=backup)
    out = {"status": "REMOVED", "reason": "; ".join(result["proofs"]) if result["verdict"] == "prune"
           else "flagged, deleted after confirm; backup kept 30 days", "backup": backup, "branch": None}
    if result["branch"]:
        _, out["branch"] = _delete_branch(repo, _cfg_repo(config, repo), result["branch"], tip)
    return out


def _integration_shas(repo, refs):
    shas = []
    for ref in refs:
        rc, sha, _ = git(repo, "rev-parse", "--verify", "--quiet", ref)
        if rc == 0:
            shas.append(sha.strip())
    return shas


def _pin_moved(path, result):
    """Why the worktree no longer matches its proof, or None. The copies check D relied on are compared again: a
    checkout holding one may have been deleted or changed since."""
    rc, head, _ = git(path, "rev-parse", "HEAD")
    if rc != 0 or head.strip() != result["tip"]:
        return "HEAD moved since the proof"
    inv, err = proof.inventory(path)
    if inv is None or proof.pin_of(path, inv, result["tip"]) != result["pin"]:
        return "files changed since the proof"
    unique = {u.get("path") for u in result["unproven"] if u["check"] == "D"}
    others = proof.other_checkouts(result["repo"], proof.worktree_entries(result["repo"]), result["batch_roots"])
    for rel in inv["candidates"]:
        full = os.path.join(path, rel)
        if rel not in unique and not os.path.islink(full) and not proof.surviving_copy(full, rel, result["batch_roots"], others):
            return f"the copy of {rel} that proved it is gone or changed"
    return None


def _act_husk(result, state_dir, name):
    """git's record goes to the backup folder (that is what `git worktree prune` deletes); the folder stays."""
    tip, repo = result["tip"], result["repo"]
    if result.get("detached") and tip:
        why = _rescue(repo, tip)
        if why:
            return _skip(result, why)
    dest = _backup_dir(state_dir, name + ".gitrecord")
    log(state_dir, {"action": "worktree record removed", "repo": repo, "path": result["path"],
                    "branch": result["branch"], "tip": tip, "proofs": result["proofs"], "backup": str(dest.relative_to(state_dir))})
    shutil.move(result["admin"], str(dest / "record"))
    return {"status": "REMOVED", "reason": result["proofs"][0] if result["proofs"] else "", "branch": None,
            "backup": str(dest.relative_to(state_dir))}


def _act_branch(config, result, state_dir, confirm, alone, shown):
    repo, branch, tip = result["repo"], result["branch"], result["tip"]
    why = _branch_guard(repo, _cfg_repo(config, repo), branch, proof.worktree_entries(repo))
    if why:
        return _skip(result, f"branch kept: {why}")
    backup = None
    if result["verdict"] == "flag":
        why = _guard_flagged(result, branch, confirm, alone, shown)
        if why or tip is None:
            return _skip(result, why or "branch not found", unproven=result["unproven"])
        dest = _backup_dir(state_dir, branch)
        _bundle(repo, f"refs/heads/{branch}", tip, _integration_shas(repo, result["integration"]), dest)
        backup = str(dest.relative_to(state_dir))
    if result.get("rescue"):
        why = _rescue(repo, tip)
        if why:
            return _skip(result, why, backup=backup)
    log(state_dir, {"action": "branch delete", "repo": repo, "branch": branch, "tip": tip, "proofs": result["proofs"],
                    "unproven": result["unproven"], "backup": backup})
    deleted, note = _delete_branch(repo, _cfg_repo(config, repo), branch, tip)
    if not deleted:
        return _skip(result, note, backup=backup)
    return {"status": "REMOVED", "reason": "; ".join(result["proofs"]) or "flagged, deleted after confirm",
            "branch": note, "backup": backup}


# --- plan folders ----------------------------------------------------------------------------------------

def plan_delete_targets(plan_root, plan_dir, pick, gate):
    """{targets, refused}: what a plan delete would move to the Trash. `pick` is a folder inside the plan, or
    None for the whole plan. Either needs `gate` open (a sub-folder's gate leaves out open PRs). Top-level *.md
    files are never targets."""
    root, plan = norm(plan_root or "/nonexistent"), norm(plan_dir)
    if not inside(plan, root) or plan == root:
        return {"targets": [], "refused": "not a plan folder under the plan root"}
    if not gate["allowed"]:
        return {"targets": [], "refused": "; ".join(gate["blockers"])}
    if pick:
        full = os.path.join(plan_dir, pick)
        real = norm(full)
        if not inside(real, plan) or real == plan:
            return {"targets": [], "refused": "outside the plan folder"}
        if os.path.dirname(real) == plan and real.endswith(".md"):
            return {"targets": [], "refused": "plan markdown at the top of a plan is never removed"}
        if os.path.islink(full) or not os.path.isdir(full):
            return {"targets": [], "refused": "not a folder"}
        return {"targets": [full], "refused": None}
    targets = sorted(os.path.join(plan_dir, e) for e in os.listdir(plan_dir) if not e.lower().endswith(".md"))
    return {"targets": targets, "refused": None if targets else "nothing but plan markdown left"}


def plan_gate(config, plan_dir, out_dir, open_prs=True):
    """The facts gate, taken fresh. A sub-folder delete passes `open_prs=False`: a PR does not use a plan's
    session output, but a live lane or a recorded worktree may."""
    plan_dir = Path(plan_dir)
    lists = {r["path"]: gh.pr_list(r["path"], config["gh_command"], out_dir, ttl=0) for r in config["repos"]} if open_prs else {}
    facts = {
        "worktrees": [{"path": p, "exists": Path(p).exists()} for p in sorted(plans.recorded(plan_dir, "worktree"))],
        "live_lanes": [lane for lane in plans.plan_lanes(plan_dir, config["tmux"]["lane_state_dir"])
                       if lane in plans.tmux_sessions()],
        "open_prs": plans._open_prs(plan_dir, config, lists) if open_prs else [],
        "status": plans.plan_status(plan_dir), "status_text": plans.free_text_status(plan_dir),
    }
    return plans.facts_gate(facts)


def delete_plan(config, item, out_dir, state_dir):
    plan_dir, pick = item.get("path") or item.get("id"), item.get("sub")
    gate = plan_gate(config, plan_dir, out_dir, open_prs=not pick)
    found = plan_delete_targets(config["plan_root"], plan_dir, pick, gate)
    if found["refused"]:
        return {"status": "SKIPPED", "reason": found["refused"]}
    log(state_dir, {"action": "plan folder to Trash", "plan": plan_dir, "targets": found["targets"]})
    for target in found["targets"]:
        done = subprocess.run([TRASH, target], capture_output=True, text=True)
        if done.returncode != 0 or os.path.lexists(target):
            return {"status": "SKIPPED", "reason": f"the Trash refused {target}: {(done.stderr or done.stdout).strip()[:200]}"}
    return {"status": "REMOVED", "reason": f"moved {len(found['targets'])} item(s) to the Trash (frees no space until "
                                           f"the Trash is emptied); plan markdown kept"}


# --- tmux ------------------------------------------------------------------------------------------------

def kill_tmux(config, item, rows, state_dir, alone):
    """`rows` is a fresh tmux.collect() (its two CPU samples are the idle check)."""
    name = item.get("name") or item.get("id")
    by_name = {r["name"]: r for r in rows}
    row = by_name.get(name)
    if row is None:
        return {"status": "SKIPPED", "reason": "no longer running"}
    if name in config["tmux"]["infra"]:
        return {"status": "SKIPPED", "reason": f"infrastructure session: {config['tmux']['infra'][name]}"}
    if row["verdict"] == "keep":
        return {"status": "SKIPPED", "reason": row["why"]}
    if row["verdict"] == "flag":
        why = _guard_flagged({"unproven": []}, name, item.get("confirm"), alone)
        if why:
            return {"status": "SKIPPED", "reason": why + f" ({row['why']})"}
    order = tmux.kill_order(row, set(by_name))
    for s in order:
        r = by_name[s]
        if r["attached"]:
            return {"status": "SKIPPED", "reason": f"{s}: a human is attached"}
        if r["cpu_delta"] > 1.0:
            return {"status": "SKIPPED", "reason": f"{s}: working right now (cpu +{r['cpu_delta']}s)"}
    log(state_dir, {"action": "tmux kill", "sessions": order, "why": row["why"]})
    for s in order:
        done = subprocess.run(["tmux", "kill-session", "-t", f"={s}"], capture_output=True, text=True)
        if done.returncode != 0:
            return {"status": "SKIPPED", "reason": f"tmux refused to kill {s}: {done.stderr.strip()[:200]}", "killed": order[:order.index(s)]}
    return {"status": "REMOVED", "reason": f"killed {' -> '.join(order)}", "killed": order}


# --- entry -----------------------------------------------------------------------------------------------

def remove(config, items, out_dir, state_dir, session_cwd=None, lock_wait_secs=LOCK_WAIT_SECS):
    """Per item, in order: {id, status: REMOVED | SKIPPED, reason, ...}. Two removes at once would each count the
    other's worktree as the surviving copy of a file (red-team DL-3, DL-6), so a remove holds a lock on every repo
    (and plan root) it touches, whatever state folder each one uses."""
    def skip_all(reason):
        return [{"id": i.get("id"), "category": i.get("category"), "status": "SKIPPED", "reason": reason} for i in items]
    try:
        _private_dir(state_dir)
    except OSError as err:
        return skip_all(f"the state folder {state_dir} could not be made: {err}")
    with contextlib.ExitStack() as held:
        deadline = time.monotonic() + lock_wait_secs
        try:
            lock_paths = _lock_files(config, items)
        except OSError as err:
            return skip_all(str(err))
        for path in lock_paths:
            try:
                lock = held.enter_context(open(path, "w"))
            except OSError as err:
                return skip_all(f"could not open the delete lock {path}: {err}")
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        return skip_all("another delete is running; try again when it finishes")
                    time.sleep(0.2)
        return _remove_locked(config, items, out_dir, state_dir, session_cwd)


def _lock_files(config, items):
    """One lock file per repo (in its common git dir) and per plan root the items touch, sorted so two removes
    always take them in the same order."""
    paths, owners = set(), {}
    for i in items:
        category = i.get("category")
        if category in ("worktrees", "local_branches"):
            target = {"category": category, "path": i.get("path") or i.get("id"), "repo": i.get("repo") if category == "local_branches" else None}
            c = proof.repo_for(config, target, owners)
            if c and os.path.isdir(c["path"]):
                rc, common, _ = git(c["path"], "rev-parse", "--path-format=absolute", "--git-common-dir")
                if rc != 0:
                    raise OSError(f"could not find the git folder of {c['path']} to lock it")
                paths.add(os.path.join(common.strip(), "cleanup-dashboard-remove.lock"))
        elif category == "plans" and config.get("plan_root") and os.path.isdir(config["plan_root"]):
            paths.add(_plan_root_lock(config["plan_root"]))
    return sorted(paths)


def _plan_root_lock(plan_root):
    # Not in the plan root (loose files are not allowed there) and not under ~/Library/Caches, which the system
    # may purge while a lock is held.
    lock_dir = os.path.expanduser("~/Library/Application Support/cleanup-dashboard/locks")
    os.makedirs(lock_dir, mode=0o700, exist_ok=True)
    return os.path.join(lock_dir, "plans-" + hashlib.sha256(norm(plan_root).encode()).hexdigest()[:16] + ".lock")


def _remove_locked(config, items, out_dir, state_dir, session_cwd):
    purge_old_backups(state_dir)
    alone = len(items) == 1
    batch = [{"category": "worktrees", "path": i.get("path") or i.get("id")} for i in items if i.get("category") == "worktrees"]
    repos, tmux_rows, results = {}, None, []
    for item in items:
        category = item.get("category")
        try:
            if category in ("worktrees", "local_branches"):
                target = ({"category": "worktrees", "path": item.get("path") or item.get("id")} if category == "worktrees"
                          else {"category": "local_branches", "repo": item.get("repo"), "branch": item.get("branch") or item.get("name")})
                [fresh] = proof.prove(config, [target], out_dir, session_cwd, fetch_fresh_secs=0, gh_ttl=0,
                                      repos=repos, batch=batch)
                out = act(config, fresh, state_dir, item.get("confirm"), alone, item.get("name"),
                          (item.get("unproven"), item.get("unproven_digest")))
                out.setdefault("proof", proof.summary(fresh))
            elif category == "plans":
                out = delete_plan(config, item, out_dir, state_dir)
            elif category == "tmux":
                if tmux_rows is None:
                    t = config["tmux"]
                    tmux_rows = tmux.collect(t["sample_secs"], t["idle_min"], t["infra"], t["lane_state_dir"],
                                             t["lane_sh"], t["checkpoint_dir"])
                out = kill_tmux(config, item, tmux_rows, state_dir, alone)
            elif category == "remote_branches":
                out = {"status": "SKIPPED", "reason": "remote branches are show-only: delete them with git push --delete"}
            else:
                out = {"status": "SKIPPED", "reason": f"unknown category {category!r}"}
        except Exception as err:  # one item's failure must not stop or hide the others' results
            out = {"status": "SKIPPED", "reason": f"error: {type(err).__name__}: {err}"}
        results.append({"id": item.get("id"), "category": category, **out})
    return results
