"""The delete proof (04-p2-safe-delete.md, checks A-F). Prune means proven: every commit, every changed or
untracked file and every data file of the item already exists somewhere that survives its deletion. Anything
not proven is flag, with the exact unproven things listed. This is the only verdict the pane's delete path uses;
the legacy skill verdicts in verdict.py are separate and never consulted here."""
import fcntl
import filecmp
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from . import gh
from .worktrees import worktree_list

# Folders that regenerate from source or a lockfile. Kept short on purpose: a name that sometimes holds
# hand-made files (.claude, playwright, build, dist, .cache, smoke-screenshots, change_orders) is not here.
PROOF_NOISE = ("node_modules", ".next", "__pycache__", ".gradle", ".venv", ".pytest_cache", ".mypy_cache",
               ".ruff_cache")
IN_PROGRESS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
               "sequencer")
STRICT_GIT = ["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "core.quotePath=false"]
FETCH_FRESH_SECS = 60
LISTED_MAX = 50
# Past this many ignored data files the comparison takes minutes per worktree (Android build/ folders), so the
# worktree is flagged as bulk local data instead of compared file by file (model-review-checks 3.14).
BULK_FILES = 20_000
# Part of every scan's proof fingerprint, so a cached proof made under older rules is never shown again.
PROOF_RULES = 4


def git(cwd, *args, text=True, input=None):
    try:
        done = subprocess.run(["git", *STRICT_GIT, *args], cwd=cwd, capture_output=True, text=text, input=input,
                              env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except (FileNotFoundError, NotADirectoryError):
        return 127, "" if text else b"", "folder not found"
    return done.returncode, done.stdout, (done.stderr if text else done.stderr.decode(errors="replace"))


def norm(path):
    return os.path.realpath(path).casefold()


def inside(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def is_dotgit(name):
    """On a case-insensitive disk git treats .GIT and .Git as .git, and hides them the same way."""
    return name.casefold() == ".git"


def under_noise(rel):
    return any(part in PROOF_NOISE for part in Path(rel).parts)


# --- per repo: fresh remote, integration refs, PR list ---------------------------------------------------

def fetch(repo, out_dir, fresh_secs=FETCH_FRESH_SECS):
    """`git fetch --prune` with an explicit refspec, so a narrow `remote.origin.fetch` cannot leave a stale
    origin/<branch> behind. A fetch from another process within FETCH_FRESH_SECS is reused; the lock keeps two
    concurrent scans from fighting over the same refs. Returns an error string or None."""
    lock_dir = Path(out_dir) / "fetch"
    lock_dir.mkdir(parents=True, exist_ok=True)
    stamp = lock_dir / (hashlib.sha256(repo.encode()).hexdigest()[:16] + ".json")
    with open(str(stamp) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            last = json.loads(stamp.read_text())
            if time.time() - last["at"] < fresh_secs and last["error"] is None:
                return None
        except (OSError, ValueError, KeyError):
            pass
        rc, _, err = git(repo, "fetch", "--prune", "--quiet", "origin", "+refs/heads/*:refs/remotes/origin/*")
        error = None if rc == 0 else f"could not refresh remote: {err.strip()[:200] or f'exit {rc}'}"
        stamp.write_text(json.dumps({"at": time.time(), "error": error}))
        return error


class Repo:
    def __init__(self, repo, integration, config, out_dir, fetch_fresh_secs=FETCH_FRESH_SECS, gh_ttl=0):
        """`fetch_fresh_secs=None` is the scan's read-only mode: no fetch; instead each origin/<branch> counts only
        if it equals the remote's live sha (ls-remote), so a stale ref can never vouch for anything."""
        self.path, self.integration, self.out_dir = repo, list(integration), out_dir
        self.refs, self.notes = {}, []
        live = None
        if fetch_fresh_secs is None:
            self.fetch_error, live = _live_heads(repo)
        else:
            self.fetch_error = fetch(repo, out_dir, fetch_fresh_secs)
        for name in self.integration:
            rc, out, _ = git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{name}^{{commit}}")
            if rc != 0:
                continue
            if live is not None and live.get(name) != out.strip():
                self.notes.append(f"origin/{name} differs from the remote; refresh to use it")
                continue
            self.refs[f"origin/{name}"] = out.strip()
        prs = gh.pr_list(repo, config["gh_command"], out_dir, ttl=gh_ttl)
        self.prs, self.prs_complete, self.prs_error = prs.get("prs"), prs.get("complete"), prs.get("error")
        self._trees = {}
        self.worktrees = worktree_entries(repo)

    def entry(self, path):
        return next((w for w in self.worktrees if norm(w["path"]) == norm(path)), None)

    def tree(self, ref):
        """{path: (mode, blob)} of the tree of `ref` (a sha, so a later fetch cannot change the answer)."""
        if ref not in self._trees:
            _, out, _ = git(self.path, "ls-tree", "-r", "-z", "--full-tree", ref)
            entries = {}
            for rec in out.split("\0"):
                if rec:
                    meta, path = rec.split("\t", 1)
                    mode, _, sha = meta.split(" ")
                    entries[path] = (mode, sha)
            self._trees[ref] = entries
        return self._trees[ref]

    def in_integration(self, rel, mode, blob):
        """The integration ref holding exactly this file, or None. `blob` None means 'absent'."""
        for ref, sha in self.refs.items():
            have = self.tree(sha).get(rel)
            if (have is None and blob is None) or (have is not None and have == (mode, blob)):
                return ref
        return None


def _live_heads(repo):
    try:
        done = subprocess.run(["git", "ls-remote", "--heads", "origin"], cwd=repo, capture_output=True, text=True,
                              timeout=60)
    except (OSError, subprocess.TimeoutExpired) as err:
        return f"could not reach the remote: {err}", None
    if done.returncode != 0:
        return f"could not reach the remote: {done.stderr.strip()[:200]}", None
    return None, {line.split("\trefs/heads/", 1)[1]: line.split("\t", 1)[0]
                  for line in done.stdout.splitlines() if "\trefs/heads/" in line}


# --- A: committed work is upstream -----------------------------------------------------------------------

def _merge_tree_is_noop(repo, ref, ref_sha, tip):
    """Merging tip into ref changes nothing. Tree objects go to a scratch object dir, never into the repo."""
    rc, common, _ = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    with tempfile.TemporaryDirectory(prefix="cleanup-proof-") as scratch:
        env = {**os.environ, "GIT_OBJECT_DIRECTORY": scratch,
               "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.path.join(common.strip(), "objects")}
        done = subprocess.run(["git", *STRICT_GIT, "merge-tree", "--write-tree", ref_sha, tip], cwd=repo,
                              capture_output=True, text=True, env=env)
    if done.returncode != 0:
        return False
    _, want, _ = git(repo, "rev-parse", f"{ref_sha}^{{tree}}")
    return done.stdout.split("\n", 1)[0].strip() == want.strip()


def _patch_identical(repo, ref_sha, tip):
    """Check A.2: no merge commit in I..T, and `git cherry` finds every commit's patch already in I."""
    rc, merges, _ = git(repo, "rev-list", "--merges", f"{ref_sha}..{tip}")
    if rc != 0 or merges.strip():
        return False
    rc, cherry, _ = git(repo, "cherry", ref_sha, tip)
    count_rc, count, _ = git(repo, "rev-list", "--count", f"{ref_sha}..{tip}")
    marks = [line[:1] for line in cherry.splitlines() if line]
    return rc == 0 and count_rc == 0 and "+" not in marks and marks.count("-") == int(count.strip() or -1)


def check_commits(r, tip):
    """(proof line or None, unproven list, rescue) for check A. `rescue` is True when the proof is A.2 + A.3, whose
    commits are not themselves on I: the delete then keeps them reachable under refs/cleanup-rescue/<T>."""
    if r.fetch_error:
        return None, [{"check": "fetch", "reason": r.fetch_error}], False
    if not r.refs:
        return None, [{"check": "A", "reason": "; ".join(r.notes) or
                       "no origin/" + " or origin/".join(r.integration) + " to compare with"}], False
    for ref, sha in r.refs.items():
        if git(r.path, "merge-base", "--is-ancestor", tip, sha)[0] == 0:
            return f"A: tip {tip[:8]} is an ancestor of {ref}", [], False
    if r.prs is not None and r.prs_complete:
        for pr in r.prs:
            if pr["state"] == "MERGED" and pr["headRefOid"] == tip and pr["baseRefName"] in r.integration:
                return f"A: PR #{pr['number']} was merged into {pr['baseRefName']} at exactly this tip", [], False
    # A.3 alone never proves: a revert or an `-s ours` merge leaves the tree unchanged while its commits exist
    # nowhere else (red-team DL-2). It counts only together with A.2.
    for ref, sha in r.refs.items():
        if _patch_identical(r.path, sha, tip) and _merge_tree_is_noop(r.path, ref, sha, tip):
            return (f"A: every commit of tip {tip[:8]} is patch-identical to one on {ref} and merging it changes "
                    f"nothing (content is already in {ref}); the commits are kept under refs/cleanup-rescue"), [], True
    closest = min(r.refs.items(), key=lambda kv: int(git(r.path, "rev-list", "--count", f"{kv[1]}..{tip}")[1] or 0))
    unproven = []
    _, log, _ = git(r.path, "log", "--format=%x00%H%x09%s", "--name-only", f"{closest[1]}..{tip}")
    for block in log.split("\0")[1:]:
        head, _, files = block.partition("\n")
        sha, _, subject = head.partition("\t")
        unproven.append({"check": "A", "sha": sha, "subject": subject, "files": [x for x in files.split("\n") if x],
                         "reason": f"commit not on {closest[0]}"})
    notes = []
    if r.prs is None:
        notes.append(f"merged PRs could not be checked ({r.prs_error})")
    elif not r.prs_complete:
        notes.append(f"the PR list hit its {gh.LIMIT}-row limit, so merged PRs could not be checked")
    for note in notes:
        unproven.append({"check": "A", "reason": note})
    return None, unproven or [{"check": "A", "reason": f"tip {tip[:8]} is not on {closest[0]}"}], False


# --- B-D: files ------------------------------------------------------------------------------------------

def _status(path):
    """Raw `git status` record list (porcelain v2, -z): untracked files one by one, ignored folders collapsed."""
    rc, out, err = git(path, "status", "--porcelain=v2", "-z", "-uall", "--ignored=matching")
    if rc != 0:
        return None, err.strip()
    recs, parts, i = [], out.split("\0"), 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if not rec:
            continue
        if rec[0] == "2":
            recs.append(("2", rec, parts[i]))
            i += 1
        else:
            recs.append((rec[0], rec, None))
    return recs, None


def _stat(full):
    try:
        st = os.lstat(full)
        return [st.st_size, st.st_mtime_ns, st.st_mode]
    except OSError:
        return None


def _stat_id(full):
    """Size and mtime: enough to tell that a listed file changed after it was reviewed, without hashing it."""
    return ":".join(map(str, (_stat(full) or [])[:2]))


def _hash_files(path, rels):
    if not rels:
        return {}
    rc, out, _ = git(path, "hash-object", "--no-filters", "--stdin-paths", input="\n".join(rels) + "\n")
    shas = out.split()
    return dict(zip(rels, shas)) if rc == 0 and len(shas) == len(rels) else {}


def _mode(full):
    st = os.lstat(full)
    if os.path.islink(full):
        return "120000"
    return "100755" if st.st_mode & 0o100 else "100644"


def _walk_ignored(root, rel_dir):
    """Every file under an ignored folder (links not followed)."""
    files = []
    for dirpath, dirnames, filenames in os.walk(os.path.join(root, rel_dir)):
        rel_base = os.path.relpath(dirpath, root)
        dirnames[:] = [d for d in dirnames if not is_dotgit(d) and not under_noise(os.path.join(rel_base, d))]
        files += [os.path.join(rel_base, name) for name in filenames if not is_dotgit(name)]
    return files


def _nested_git(root):
    """({folder: stat of its .git}, unreadable folders) for every folder below `root` that holds an entry named
    `.git` (in any case): a nested repo, a submodule checkout, or a plain folder of that name. git never lists such entries, so
    only a walk of the whole tree sees them, noise folders included (a clone under .venv/ can hold unpushed
    commits). Links are not followed."""
    found, unreadable = {}, []
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda err: unreadable.append(err.filename)):
        hits = [name for name in dirnames + filenames if is_dotgit(name)]
        if dirpath != root and hits:
            found[os.path.relpath(dirpath, root)] = _stat(os.path.join(dirpath, hits[0]))
        dirnames[:] = [d for d in dirnames if not is_dotgit(d)]
    return found, [os.path.relpath(u, root) for u in unreadable if u]


def inventory(path):
    """Every path checks B-D look at, read without hashing or comparing: the same call gives the proof its input
    and the delete its pin. None plus an error when git cannot read the worktree."""
    flags = []
    rc, out, _ = git(path, "ls-files", "-v", "-z")
    for rec in out.split("\0") if rc == 0 else []:
        if rec and (rec[0].islower() or rec[0] == "S"):
            flags.append((rec[2:], "skip-worktree" if rec[0] in "Ss" else "assume-unchanged"))
    recs, err = _status(path)
    if recs is None:
        return None, err
    _, staged, _ = git(path, "ls-files", "-s", "-z")
    index = {}
    for rec in staged.split("\0"):
        if rec:
            meta, rel = rec.split("\t", 1)
            mode, sha, stage = meta.split(" ")
            index.setdefault(rel, []).append((mode, sha, stage))
    inv = {"flags": flags, "recs": [rec for _, rec, _ in recs], "index": index, "changed": set(), "unmerged": [],
           "submodules": sorted(rel for rel, es in index.items() if any(m == "160000" for m, _, _ in es)),
           "untracked": [], "candidates": []}
    ignored_dirs, status_nested = [], []
    for kind, rec, orig in recs:
        if kind in "12":
            fields = rec.split(" ", 8 if kind == "1" else 9)
            inv["changed"].add(fields[-1])
            if orig:
                inv["changed"].add(orig)
        elif kind == "u":
            inv["unmerged"].append(rec.split(" ", 10)[-1])
        elif kind == "?" and rec.endswith("/"):
            status_nested.append(rec[2:].rstrip("/"))
        elif kind == "?":
            inv["untracked"].append(rec[2:])
        elif kind == "!":
            rel = rec[2:]
            if rel.endswith("/"):
                ignored_dirs.append(rel.rstrip("/"))
            elif not under_noise(rel):
                inv["candidates"].append(rel)
    for rel in ignored_dirs:
        if under_noise(rel) or os.path.islink(os.path.join(path, rel)):
            continue
        inv["candidates"] += _walk_ignored(path, rel)
    nested, inv["unreadable"] = _nested_git(path)
    # With -uall git shows a folder (trailing /) only when it treats it as a repository of its own.
    for rel in status_nested:
        nested.setdefault(rel, _stat(os.path.join(path, rel)))
    inv["nested"] = {rel: st for rel, st in nested.items() if rel not in inv["submodules"]}
    return inv, None


def pin_of(path, inv, head):
    """What must not change between the proof and the delete: HEAD, the status records, and size, mtime and mode
    of every file the proof looked at."""
    files = sorted(inv["changed"]) + inv["untracked"] + inv["candidates"]
    return pin_digest({"head": head, "status": inv["recs"], "flags": inv["flags"], "nested": inv["nested"],
                       "unreadable": inv["unreadable"], "files": {rel: _stat(os.path.join(path, rel)) for rel in files}})


def local_files(inv):
    """The part of an inventory that checks B-D read after it is taken; small enough to cache."""
    changed = sorted(inv["changed"])
    return {"flags": inv["flags"], "unmerged": inv["unmerged"], "submodules": inv["submodules"],
            "nested": inv["nested"], "unreadable": inv["unreadable"], "changed": changed,
            "untracked": inv["untracked"], "candidate_count": len(inv["candidates"]),
            "index": {rel: inv["index"][rel] for rel in changed + inv["unmerged"] if rel in inv["index"]}}


def check_files(r, path, inv, data_unproven):
    """(proof lines, unproven list) for checks B, C and D. `inv` is `local_files` of an inventory and
    `data_unproven` its `compare_data_files` list (None when there are too many files to compare)."""
    unproven = [{"check": "B", "path": rel, "reason": f"{why} bit set: git hides edits to it"} for rel, why in inv["flags"]]
    unproven += [{"check": "B", "path": rel, "reason": "unmerged (conflict) entry",
                  "stage_blobs": {stage: sha for _, sha, stage in inv["index"].get(rel, [])},
                  "content": _stat_id(os.path.join(path, rel))} for rel in inv["unmerged"]]
    unproven += [{"check": "D", "path": rel, "reason": "submodule: its own repo"} for rel in inv["submodules"]]
    unproven += [{"check": "D", "path": rel, "reason": "nested git repository (or a folder named .git)",
                  "content": ":".join(map(str, st or []))} for rel, st in inv["nested"].items()]
    unproven += [{"check": "D", "path": rel, "reason": "folder could not be read"} for rel in inv["unreadable"]]
    where = " or ".join(r.refs) or "origin"
    changed, untracked = sorted(inv["changed"]), inv["untracked"]
    plain = [rel for rel in changed + untracked
             if os.path.lexists(os.path.join(path, rel)) and not os.path.islink(os.path.join(path, rel))]
    hashes = _hash_files(path, plain)
    for rel in changed:
        full = os.path.join(path, rel)
        entries = inv["index"].get(rel, [])
        if len(entries) > 1:
            continue
        idx = (entries[0][0], entries[0][1]) if entries else (None, None)
        if os.path.islink(full):
            wt = ("120000", _link_blob(r, full))
        elif os.path.lexists(full):
            wt = (_mode(full), hashes.get(rel))
        else:
            wt = (None, None)
        idx_ok = r.in_integration(rel, *idx)
        wt_ok = r.in_integration(rel, *wt) if wt[1] or wt == (None, None) else None
        if not idx_ok or not wt_ok:
            side = "index and working copy" if not idx_ok and not wt_ok else "index" if not idx_ok else "working copy"
            what = "deleted, but" if wt == (None, None) else "changed;"
            unproven.append({"check": "B", "path": rel, "index_blob": idx[1], "content": f"{idx[1]}:{wt[1]}",
                             "reason": f"{what} {side} not the same as {where}"})
    for rel in untracked:
        full = os.path.join(path, rel)
        if os.path.islink(full) or not os.path.lexists(full):
            continue
        if not r.in_integration(rel, _mode(full), hashes.get(rel) or "?"):
            unproven.append({"check": "C", "path": rel, "content": hashes.get(rel),
                             "reason": f"untracked file not in {where}"})
    if inv["candidate_count"] > BULK_FILES:
        # hard: nothing lists these files one by one, so a backup of them could not be promised.
        unproven.append({"check": "D", "hard": True,
                         "reason": f"bulk local data: {inv['candidate_count']} ignored files outside the regenerable "
                                   f"list, too many to compare or back up one by one; delete it by hand if you are sure"})
    else:
        unproven += data_unproven
    failed = {u["check"] for u in unproven}
    proofs = []
    if "B" not in failed:
        proofs.append(f"B: {len(changed)} changed tracked file(s), each identical in index and on disk to {where}"
                      if changed else "B: no uncommitted changes to tracked files")
    if "C" not in failed:
        proofs.append(f"C: {len(untracked)} untracked file(s), each identical to the file in {where}"
                      if untracked else "C: no untracked files")
    if "D" not in failed:
        proofs.append(f"D: {inv['candidate_count']} ignored data file(s) have identical copies in a checkout that "
                      f"stays; everything else ignored is regenerable ({', '.join(PROOF_NOISE[:3])}, ...)")
    return proofs, unproven


def _link_blob(r, full):
    rc, out, _ = git(r.path, "hash-object", "--stdin", input=os.readlink(full))
    return out.strip() if rc == 0 else None


def other_checkouts(repo, entries, batch_roots):
    """The repo's checkouts on disk that are not being deleted in this batch: where a surviving copy may live."""
    return [w["path"] for w in [{"path": repo}] + entries
            if os.path.isdir(w["path"]) and not any(inside(norm(w["path"]), b) for b in batch_roots)]


def compare_data_files(path, candidates, batch_roots, other_checkouts):
    """Check D's file comparison: (unproven list, {rel: the checkout whose identical copy proved it})."""
    unproven, sources = [], {}
    for rel in candidates:
        full = os.path.join(path, rel)
        if os.path.islink(full):
            continue
        checkout = surviving_copy(full, rel, batch_roots, other_checkouts)
        if checkout:
            sources[rel] = checkout
        else:
            unproven.append({"check": "D", "path": rel, "content": _stat_id(full),
                             "reason": "unique data file: no identical copy in a checkout that stays"})
    return unproven, sources


def data_signature(path, rels, sources):
    """What lets a cached check D answer be reused without comparing again: size, mtime and mode of each data
    file, of each folder holding one (a file added beside them changes it), and of the copy that proved it."""
    checkouts = sorted(set(sources.values()))
    index = {c: i for i, c in enumerate(checkouts)}
    where = [index[sources[rel]] if rel in sources else -1 for rel in rels]
    return {"path": path, "files": list(rels), "where": where, "checkouts": checkouts,
            "digest": _data_digest(path, rels, where, checkouts)}


def _data_digest(path, rels, where, checkouts):
    dirs = sorted({os.path.dirname(rel) for rel in rels})
    return pin_digest([[_stat(os.path.join(path, rel)), _stat(os.path.join(checkouts[i], rel)) if i >= 0 else None]
                       for rel, i in zip(rels, where)] + [_stat(os.path.join(path, d)) for d in dirs])


def data_unchanged(signature, checkouts):
    """A `data_signature` still holds: every proving copy's checkout is among `checkouts` and nothing it lists has
    changed. None (no comparison was made) always holds."""
    return signature is None or (set(signature["checkouts"]) <= set(checkouts) and _data_digest(
        signature["path"], signature["files"], signature["where"], signature["checkouts"]) == signature["digest"])


def surviving_copy(full, rel, batch_roots, other_checkouts):
    """The checkout holding an identical copy of `full` outside the batch, or None."""
    for checkout in other_checkouts:
        copy = os.path.join(checkout, rel)
        if os.path.islink(copy) or not os.path.isfile(copy):
            continue
        if any(inside(norm(copy), root) for root in batch_roots):
            continue
        try:
            if os.path.getsize(copy) == os.path.getsize(full) and filecmp.cmp(copy, full, shallow=False):
                return checkout
        except OSError:
            continue
    return None


# --- E, F, and the links into the item -------------------------------------------------------------------

class Environment:
    """What is using which folder, captured fresh: process cwds, tmux pane cwds, and the symlinks (top two levels)
    of every checkout of every configured repo."""

    def __init__(self, repos, session_cwd=None):
        me = os.getpid()
        self.cwds, self.probe_errors, self.notes = [], [], []
        out = ""
        try:
            done = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn"], capture_output=True, text=True)
            if done.returncode == 0:
                out = done.stdout
            else:
                self.probe_errors.append(f"lsof failed (exit {done.returncode}): {done.stderr.strip()[:120]}")
        except FileNotFoundError:
            self.probe_errors.append("lsof is not installed")
        pid = None
        for line in out.splitlines():
            tag, value = line[:1], line[1:]
            if tag == "p":
                pid = int(value)
            elif tag == "n" and pid != me:
                self.cwds.append(("process", pid, norm(value)))
        panes = ""
        try:
            done = subprocess.run(["tmux", "list-panes", "-a", "-F", "#{session_name}\t#{pane_current_path}"],
                                  capture_output=True, text=True)
            if done.returncode == 0:
                panes = done.stdout
            elif not _no_tmux_server(done.stderr):
                self.probe_errors.append(f"tmux list-panes failed: {done.stderr.strip()[:120]}")
        except FileNotFoundError:
            self.notes.append("tmux is not installed, so no tmux pane can be inside")
        for line in panes.splitlines():
            name, _, cwd = line.partition("\t")
            if cwd:
                self.cwds.append(("tmux session", name, norm(cwd)))
        if session_cwd:
            self.cwds.append(("this Claude session", "", norm(session_cwd)))
        self.links = []
        for r in repos:
            for wt in r.worktrees:
                self.links += _links_in(wt["path"])

    def users(self, root):
        return [f"{kind} {who}".strip() for kind, who, cwd in self.cwds if inside(cwd, root)]

    def linked_from(self, root, path):
        return [link for link, target in self.links
                if inside(target, root) and not inside(os.path.join(norm(os.path.dirname(link)), os.path.basename(link).casefold()), root)]


def _no_tmux_server(stderr):
    return "no server running" in stderr or (
        "error connecting to" in stderr and ("No such file or directory" in stderr or "Connection refused" in stderr))


def _links_in(checkout):
    found = []
    try:
        level1 = list(os.scandir(checkout))
    except OSError:
        return found
    for entry in level1:
        entries = [entry]
        if entry.is_dir(follow_symlinks=False) and not is_dotgit(entry.name):
            try:
                entries += list(os.scandir(entry.path))
            except OSError:
                pass
        for e in entries:
            if e.is_symlink():
                target = os.path.normpath(os.path.join(os.path.dirname(e.path), os.readlink(e.path)))
                found += [(e.path, norm(target)), (e.path, target.casefold())]
    return found


def check_use(r, env, path, wt):
    unproven = []
    root = norm(path)
    if root == norm(r.path):
        unproven.append({"check": "E", "reason": "this is the repo's main checkout"})
    if wt["locked"] is not None:
        unproven.append({"check": "E", "reason": "locked with git worktree lock" + (f": {wt['locked']}" if wt["locked"] else "")})
    for user in env.users(root):
        unproven.append({"check": "E", "reason": f"in use: {user} has its working folder inside"})
    for err in env.probe_errors:
        unproven.append({"check": "E", "reason": f"could not check if in use: {err}"})
    for link in env.linked_from(root, path):
        unproven.append({"check": "D", "path": link, "reason": "another checkout has a symlink into this one"})
    return unproven


def check_in_progress(path):
    rc, out, _ = git(path, "rev-parse", "--absolute-git-dir")
    if rc != 0:
        return [{"check": "F", "reason": "git cannot read this worktree"}]
    git_dir = out.strip()
    return [{"check": "F", "reason": f"an operation is in progress ({name})"}
            for name in IN_PROGRESS if os.path.exists(os.path.join(git_dir, name))]


# --- the proof per item ----------------------------------------------------------------------------------

def worktree_entries(repo):
    """`git worktree list --porcelain` as [{path, head, branch, locked, prunable}]; locked is None when unlocked."""
    rc, out, _ = git(repo, "worktree", "list", "--porcelain")
    entries, entry = [], None
    for line in (out.splitlines() if rc == 0 else []) + [""]:
        if line.startswith("worktree "):
            entry = {"path": line[9:], "head": None, "branch": None, "locked": None, "prunable": False}
        elif entry is None:
            continue
        elif line.startswith("HEAD "):
            entry["head"] = line[5:]
        elif line.startswith("branch refs/heads/"):
            entry["branch"] = line[len("branch refs/heads/"):]
        elif line == "locked" or line.startswith("locked "):
            entry["locked"] = line[7:]
        elif line.startswith("prunable"):
            entry["prunable"] = True
        elif not line:
            entries.append(entry)
            entry = None
    return entries


def pin_digest(pin):
    return hashlib.sha256(json.dumps(pin, sort_keys=True).encode()).hexdigest()


def commit_inputs(r, tip):
    """Everything check A reads for `tip`, as a cache fingerprint's parts."""
    return {"tip": tip, "refs": r.refs, "notes": r.notes, "fetch": r.fetch_error, "integration": r.integration,
            "prs": [r.prs is None, r.prs_complete, r.prs_error, [p for p in r.prs or [] if p["headRefOid"] == tip]],
            "rules": PROOF_RULES}


def local_state(r, path, batch_roots, prior=None):
    """What checks B-D read from the worktree itself: {error, files, data_unproven, pin, signature, data}. The
    inventory is always taken fresh (a cheap git read), so the changed, untracked, nested and ignored lists are never
    stale. Only check D's slow file comparison is reused, from `prior` (an earlier result's `data`) while the same data
    files still have the same size, mtime and copies; `data` is what to keep for the next scan."""
    inv, err = inventory(path)
    if inv is None:
        return {"error": err, "files": None, "data_unproven": None, "pin": None, "signature": None, "data": None}
    pin = pin_of(path, inv, r.entry(path)["head"])
    if len(inv["candidates"]) > BULK_FILES:
        return {"error": None, "files": local_files(inv), "data_unproven": None, "pin": pin, "signature": None, "data": None}
    checkouts = other_checkouts(r.path, r.worktrees, batch_roots)
    if prior and prior.get("rules") == PROOF_RULES and prior["signature"] is not None and prior["files"] == inv["candidates"] \
            and data_unchanged(prior["signature"], checkouts):
        unproven, signature = prior["unproven"], prior["signature"]
    else:
        unproven, sources = compare_data_files(path, inv["candidates"], batch_roots, checkouts)
        signature = data_signature(path, inv["candidates"], sources)
    return {"error": None, "files": local_files(inv), "data_unproven": unproven, "pin": pin, "signature": signature,
            "data": {"rules": PROOF_RULES, "files": list(inv["candidates"]), "unproven": unproven, "signature": signature}}


def prove_content(r, path, batch_roots, commits=None, local=None):
    """Checks A-D for a worktree with its `.git` link in place: {proofs, unproven, pin}. The scan passes in its cached
    check A (`commits`, a `check_commits` result) and `local_state`; left None, each is computed here. Checks E and F
    are always taken fresh by `prove_worktree`."""
    wt = r.entry(path)
    proofs, unproven = [], []
    line, found, rescue = commits or check_commits(r, wt["head"])
    proofs += [line] if line else []
    unproven += found
    local = local or local_state(r, path, batch_roots)
    if local["files"] is None:
        return {"proofs": proofs, "unproven": unproven + [
            {"check": "B", "reason": f"git status failed: {local['error'].strip()}"}], "pin": None, "rescue": rescue}
    file_proofs, found = check_files(r, path, local["files"], local["data_unproven"])
    return {"proofs": proofs + file_proofs, "unproven": unproven + found, "pin": local["pin"], "rescue": rescue}


def prove_worktree(r, env, path, batch_roots, content=None):
    wt = r.entry(path)
    base = {"category": "worktrees", "repo": r.path, "path": path, "integration": list(r.refs)}
    if wt is None:
        return {**base, "verdict": "flag", "tip": None, "branch": None, "proofs": [],
                "unproven": [{"check": "E", "reason": "not a worktree of a configured repo"}]}
    base.update(tip=wt["head"], branch=wt["branch"], detached=wt["branch"] is None, batch_roots=list(batch_roots))
    if not os.path.exists(os.path.join(path, ".git")):
        return {**base, **prove_husk(r, wt)}
    content = content or prove_content(r, path, batch_roots)
    proofs, unproven = list(content["proofs"]), list(content["unproven"])
    unproven += check_use(r, env, path, wt)
    unproven += check_in_progress(path)
    in_use = "E: no process, tmux pane or session works inside it; not the main checkout; not locked"
    for check, text in (("E", "; ".join([in_use, *env.notes])),
                        ("F", "F: no merge, rebase, cherry-pick, revert or bisect in progress")):
        if not any(u["check"] == check for u in unproven):
            proofs.append(text)
    return {**base, "verdict": "flag" if unproven else "prune", "proofs": proofs, "unproven": unproven,
            "pin": content["pin"], "rescue": content["rescue"]}


def prove_husk(r, wt):
    """A worktree git still lists but whose folder or `.git` link is gone: only git's record of it goes, so the
    proof is that the record holds nothing the branch does not (index equals HEAD)."""
    admin = _admin_dir(r.path, wt["path"])
    unproven = []
    if admin is None:
        unproven.append({"check": "E", "reason": "git's record of this worktree was not found"})
    else:
        rc, _, err = git(r.path, f"--git-dir={admin}", "diff-index", "--cached", "--quiet", "HEAD")
        if rc != 0:
            unproven.append({"check": "B", "reason": "its index holds staged changes" if rc == 1 else f"index unreadable: {err.strip()}"})
    if wt["locked"] is not None:
        unproven.append({"check": "E", "reason": "locked with git worktree lock"})
    return {"husk": True, "admin": admin, "verdict": "flag" if unproven else "prune", "unproven": unproven,
            "proofs": [] if unproven else ["folder has no .git link: only git's record is removed (moved to the "
                                            "backup folder); the folder is left in place; the branch is kept"]}


def _admin_dir(repo, wt_path):
    rc, common, _ = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    base = Path(common.strip()) / "worktrees"
    for admin in base.iterdir() if base.is_dir() else []:
        try:
            pointer = (admin / "gitdir").read_text().strip()
        except OSError:
            continue
        if norm(os.path.dirname(pointer)) == norm(wt_path):
            return str(admin)
    return None


def prove_branch(r, branch):
    base = {"category": "local_branches", "repo": r.path, "branch": branch, "path": None, "integration": list(r.refs)}
    rc, tip, _ = git(r.path, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}")
    if rc != 0:
        return {**base, "verdict": "flag", "tip": None, "proofs": [],
                "unproven": [{"check": "A", "reason": "branch not found"}]}
    tip = tip.strip()
    line, unproven, rescue = check_commits(r, tip)
    return {**base, "tip": tip, "verdict": "flag" if unproven else "prune", "proofs": [line] if line else [],
            "unproven": unproven, "rescue": rescue}


def repo_for(config, target, owners):
    """The configured repo an item belongs to: by `repo`, or the repo whose worktree list holds the path."""
    if target.get("repo"):
        return next((c for c in config["repos"] if norm(c["path"]) == norm(target["repo"])), None)
    if not owners:
        for c in config["repos"]:
            for w in worktree_list(c["path"]) if os.path.isdir(c["path"]) else []:
                owners.setdefault(norm(w["path"]), c)
    return owners.get(norm(target.get("path") or ""))


def prove(config, targets, out_dir, session_cwd=None, fetch_fresh_secs=FETCH_FRESH_SECS, gh_ttl=0, repos=None,
          batch=None):
    """One proof per target ({category: worktrees, path} or {category: local_branches, repo, branch}), in order.
    The batch (default: the targets) is every worktree being deleted together: a copy inside it never counts as
    surviving. `repos` lets a caller share one fetch per repo across calls."""
    repos = {} if repos is None else repos
    resolved, owners = [], {}
    for t in targets:
        c = repo_for(config, t, owners)
        if c and c["path"] not in repos and os.path.isdir(c["path"]):
            repos[c["path"]] = Repo(c["path"], c["integration_branches"], config, out_dir, fetch_fresh_secs, gh_ttl)
        resolved.append(repos.get(c["path"]) if c else None)
    env = Environment(repos.values(), session_cwd)
    batch_roots = [norm(t["path"]) for t in (batch or targets) if t.get("category") == "worktrees" and t.get("path")]
    results = []
    for t, r in zip(targets, resolved):
        if r is None:
            results.append({"category": t.get("category"), "verdict": "flag", "path": t.get("path"), "tip": None,
                            "proofs": [], "unproven": [{"check": "E", "reason": "not in a configured repo"}]})
        elif t.get("category") == "local_branches":
            results.append(prove_branch(r, t["branch"]))
        else:
            r.worktrees = worktree_entries(r.path)  # a shared Repo outlives earlier deletes in the same call
            results.append(prove_worktree(r, env, t["path"], batch_roots))
    return results


def unproven_key(u):
    """What identifies one unproven thing across a scan and a later re-proof: its commit or path, else its reason,
    plus its content identity (blobs, or size and mtime), so a listed file edited after review no longer matches.
    A fetch failure's wording differs between a scan (ls-remote) and a delete (fetch), so only its check counts."""
    return [u["check"], u.get("sha") or u.get("path") or ("" if u["check"] == "fetch" else u["reason"]),
            u.get("content") or ""]


def unproven_digest(unproven):
    return hashlib.sha256(json.dumps(sorted(unproven_key(u) for u in unproven)).encode()).hexdigest()[:16]


def summary(result, limit=LISTED_MAX):
    """What the scan row carries: verdict, the proof lines, a capped unproven list and the digest of the whole list
    (a flagged delete must match what the pane showed, including the part past the cap)."""
    return {"verdict": result["verdict"], "proofs": result.get("proofs", []),
            "unproven": result["unproven"][:limit], "unproven_count": len(result["unproven"]),
            "file_count": sum(1 for u in result["unproven"] if u.get("path") and not os.path.isabs(u["path"])),
            "commit_count": sum(1 for u in result["unproven"] if u.get("sha")),
            "digest": unproven_digest(result["unproven"])}
