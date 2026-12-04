"""The worktree-prune-audit prune gate (legacy verdicts), lifted out of build_audit.py unchanged.

`inspect` and `classify` take the compiled noise regex so the skill can keep its own extra tokens.
"""
import datetime
import filecmp
import html
import os
import re
import subprocess

esc = html.escape

# Build output, caches, logs and agent-tool files: never worth keeping.
NOISE_PATTERNS = [
    r"node_modules", r"\.next", r"__pycache__", r"\.venv", r"\.pytest_cache", r"\.mypy_cache", r"\.ruff_cache",
    r"\.coverage", r"\.DS_Store", r"tsbuildinfo", r"\.agents", r"\.codex", r"playwright-report", r"test-results",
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


def inspect(path, canonical, noise=NOISE):
    """Return (uncommitted entries, ignored files that exist only in this worktree)."""
    dirty, extra = [], []
    for line in sh("git status --porcelain --ignored -uall", path).splitlines():
        code, rel = line[:2], line[3:].strip('"')
        if noise.search(rel) or rel.startswith(".env"):
            continue
        full = os.path.join(path, rel)
        if os.path.islink(full):
            continue
        if code == "!!":
            twin = os.path.join(canonical, rel)
            if os.path.isfile(full) and os.path.isfile(twin) and filecmp.cmp(full, twin, shallow=False):
                continue
            if "\\" in rel:  # git-quoted unicode name; the decoded file is checked by name elsewhere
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
    if w.get("depended_on_by"):
        return "flag", "Another worktree symlinks into this one: <code>%s</code>." % esc(w["depended_on_by"][0]["worktree"])
    on_trunk = bool(w["ancestor_of_trunk"])
    how = "tip is an ancestor of <code>%s</code>" % trunk
    if not on_trunk and ref:
        cherry = sh(f"git cherry {trunk} {ref}", repo).split()
        if cherry and "+" not in cherry:
            on_trunk, how = True, "every commit has an identical patch already on <code>%s</code>" % trunk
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
