"""The worktree-prune-audit prune gate (legacy verdicts), lifted out of build_audit.py unchanged.

`inspect` and `classify` take the compiled noise regex so the skill can keep its own extra tokens.
"""
import datetime
import filecmp
import html
import os
import re
import subprocess
import tempfile

esc = html.escape

# Build output, caches, logs and agent-tool files: never worth keeping.
NOISE_PATTERNS = [
    r"node_modules", r"\.next", r"__pycache__", r"\.venv", r"\.pytest_cache", r"\.mypy_cache", r"\.ruff_cache",
    r"\.coverage", r"\.DS_Store", r"tsbuildinfo", r"(^|/)\.agents/", r"(^|/)\.codex/", r"playwright-report", r"test-results",
    r"smoke-screenshots", r"\.hypothesis", r"\.logs/", r"changelog\.generated", r"playwright/\.auth",
    r"playwright/\.run", r"\.eslintcache", r"\.turbo", r"\.cache", r"(^|/)dist/", r"(^|/)build/", r"coverage/",
    r"\.pyc", r"egg-info", r"^\.expo", r"(^|/)\.gradle/", r"(^|/)Pods/", r"DerivedData", r"(^|/)\.build/",
    r"(^|/)target/", r"^out/", r"^AGENTS\.md$", r"^CLAUDE\.local\.md$", r"\.bak$", r"next-env\.d\.ts",
    r"\.kotlin/", r"scheduled_tasks\.lock",
]


def compile_noise(extra=()):
    return re.compile("(" + "|".join(list(NOISE_PATTERNS) + list(extra)) + ")")


NOISE = compile_noise()


def is_noise(rel, noise=NOISE):
    return bool(noise.search(rel))


def sh(cmd, cwd):
    return subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True).stdout


def env_keys(path):
    """KEY -> value hash for every KEY=VALUE line of one env file."""
    out = {}
    try:
        for line in open(path, errors="replace"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.removeprefix("export ").strip()] = v.strip()
    except OSError:
        pass
    return out


def unique_env_entries(path, canonical, rel):
    """Keys of an env file whose key or value appears in no .env* file of the canonical checkout."""
    known = set()
    try:
        for name in os.listdir(canonical):
            if name.startswith(".env"):
                known.update(env_keys(os.path.join(canonical, name)).items())
    except OSError:
        pass
    return sorted(k for k, v in env_keys(os.path.join(path, rel)).items() if (k, v) not in known)


_CWDS = None


def process_cwds():
    """Working directories of every live process, read once per run."""
    global _CWDS
    if _CWDS is None:
        _CWDS = [l[1:] for l in sh("lsof -d cwd -Fn 2>/dev/null", None).splitlines() if l.startswith("n")]
    return _CWDS


def live_process_in(path):
    return next((c for c in process_cwds() if c == path or c.startswith(path + "/")), None)


_PRUNE_DIRS = {".git", "node_modules", ".next", "__pycache__", "build", "dist", ".gradle", "Pods", "DerivedData", ".build"}


def symlinks_into(path, roots, max_depth=4):
    """Symlinks under `roots` (any depth up to max_depth, one hop) whose target is inside `path`."""
    hits = []
    for root in roots:
        if not os.path.isdir(root) or os.path.realpath(root) == os.path.realpath(path):
            continue
        base = root.rstrip("/").count("/")
        for dirpath, dirs, files in os.walk(root):
            if dirpath.count("/") - base >= max_depth:
                dirs[:] = []
            for name in list(dirs) + files:
                cand = os.path.join(dirpath, name)
                if os.path.islink(cand):
                    t = os.path.normpath(os.path.join(dirpath, os.readlink(cand)))
                    if t == path or t.startswith(path + "/"):
                        hits.append(cand)
            dirs[:] = [d for d in dirs if d not in _PRUNE_DIRS and not os.path.islink(os.path.join(dirpath, d))]
    return hits


def worktree_roots(repo):
    """Every checkout of the repo, canonical included, plus the plan-dir tree."""
    roots = [l[9:] for l in sh("git worktree list --porcelain", repo).splitlines() if l.startswith("worktree ")]
    roots.append(os.path.expanduser("~/dev-plans"))
    return roots


def merge_is_noop(repo, trunk, ref):
    """True when merging ref into trunk gives trunk's own tree (squash or merge-only history); writes nothing to the repo."""
    with tempfile.TemporaryDirectory() as scratch:
        env = dict(os.environ, GIT_OBJECT_DIRECTORY=scratch,
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=os.path.join(repo, ".git/objects"))
        r = subprocess.run(["git", "merge-tree", "--write-tree", trunk, ref], cwd=repo, env=env, capture_output=True, text=True)
        want = sh(f"git rev-parse '{trunk}^{{tree}}'", repo).strip()
    return r.returncode == 0 and want != "" and r.stdout.split("\n")[0].strip() == want


def inspect(path, canonical, noise=NOISE):
    """Return (uncommitted entries, ignored files that exist only in this worktree).

    Env files are never noise: one holding a key or value absent from the canonical checkout is reported as unique.
    """
    dirty, extra = [], []
    tokens = sh("git status --porcelain --ignored -uall -z", path).split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        code, rel = entry[:2], entry[3:]
        if code[0] in "RC":
            i += 1
        base = os.path.basename(rel)
        full = os.path.join(path, rel)
        if base.startswith(".env") and os.path.isfile(full) and not os.path.islink(full):
            unique = unique_env_entries(path, canonical, rel)
            if unique:
                extra.append(f"{rel} (keys only here: {', '.join(unique[:4])})")
            continue
        if noise.search(rel) or base.startswith(".env"):
            continue
        if os.path.islink(full):
            continue
        if code == "!!":
            twin = os.path.join(canonical, rel)
            if os.path.isfile(full) and os.path.isfile(twin) and filecmp.cmp(full, twin, shallow=False):
                continue
            extra.append(rel)
        else:
            dirty.append(f"{code.strip()} {rel}")
    return dirty, extra


def describe(w):
    for line in w.get("recent_log") or []:
        subj = line.split(" ", 1)[1] if " " in line else line
        if not subj.startswith("Merge"):
            return esc(subj[:110])
    return "No commits of its own; merge-only history."


RECENT_DAYS = 7


def age_days(w, today):
    try:
        return (today - datetime.date.fromisoformat(w.get("mtime") or "1970-01-01")).days
    except ValueError:
        return 999


def age_bucket(w, today):
    """All `classify` reads of the age: the exact days while recent (its evidence quotes them), else only "older"."""
    age = age_days(w, today)
    return age if age <= RECENT_DAYS else "older"


def classify(w, repo, trunk, today, noise=NOISE, inspected=None):
    """(verdict, evidence html). `inspected` reuses a cached `inspect` result for the same tree."""
    path = w["path"]
    dirty, extra = inspected if inspected is not None else inspect(path, repo, noise)
    ref = w["branch"] or w["detached_sha"]
    busy = live_process_in(path)
    if busy:
        return "flag", "A live process has its working directory here: <code>%s</code>." % esc(busy)
    links = symlinks_into(path, worktree_roots(repo))
    if links:
        return "flag", "Symlinked into by <code>%s</code> (and %d more)." % (esc(links[0]), len(links) - 1)
    if w.get("depended_on_by"):
        return "flag", "Another worktree symlinks into this one: <code>%s</code>." % esc(w["depended_on_by"][0]["worktree"])
    on_trunk = bool(w["ancestor_of_trunk"])
    how = "tip is an ancestor of <code>%s</code>" % trunk
    if not on_trunk and ref:
        cherry = sh(f"git cherry {trunk} {ref}", repo).split()
        ahead_n = int(sh(f"git rev-list --count {trunk}..{ref}", repo).strip() or 0)
        if cherry and "+" not in cherry and cherry.count("-") == ahead_n:
            on_trunk, how = True, "every commit has an identical patch already on <code>%s</code>" % trunk
        elif merge_is_noop(repo, trunk, ref):
            on_trunk, how = True, "merging it into <code>%s</code> changes nothing (squash or merge-only history)" % trunk
    if on_trunk:
        if dirty:
            return "flag", f"On trunk, but {len(dirty)} uncommitted: <code>{esc('; '.join(dirty[:3]))}</code>."
        if extra:
            return "flag", "On trunk + clean, but ignored files exist only here: <code>%s</code>." % esc(", ".join(extra[:4]))
        return "prune", how[0].upper() + how[1:] + "; clean; no unique ignored files."
    ahead = sh(f"git rev-list --count {trunk}..{ref}", repo).strip()
    remotes = [r.strip() for r in sh(f"git branch -r --contains {ref}", repo).splitlines() if "HEAD" not in r]
    if not w["branch"] and remotes and not dirty and not extra:
        return "prune", "Detached scratch copy; all commits are on pushed <code>%s</code>; clean." % esc(remotes[0])
    bits = [f"{ahead} commits ahead of trunk", "pushed" if remotes else "<b>local-only, never pushed</b>"]
    op, mp = w.get("open_pr"), w.get("merged_pr")
    if op:
        bits.append(f"open PR #{op.get('number')}")
    if mp:
        bits.append(f"PR #{mp.get('number')} merged into <code>{esc(str(mp.get('baseRefName')))}</code>")
    if dirty:
        bits.append(f"{len(dirty)} uncommitted")
    if extra:
        bits.append(f"{len(extra)} unique ignored files")
    age = age_days(w, today)
    verdict = "keep" if op or age <= RECENT_DAYS else "flag"
    return verdict, "Not on trunk: " + "; ".join(bits) + (f"; touched {age}d ago." if verdict == "keep" and not op else ".")


def plain(evidence_html):
    """Evidence for the pane, which draws text, not HTML."""
    return html.unescape(re.sub(r"<[^>]+>", "", evidence_html))
