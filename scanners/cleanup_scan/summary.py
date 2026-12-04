"""One plain sentence per worktree about the work done in it, written from its branch, PR title and recent commits.

Summaries are cached by their evidence, so only a new or changed worktree is ever sent to the model."""
import hashlib
import json
import subprocess
from pathlib import Path

BATCH = 25
TIMEOUT_SECS = 180
PROMPT = (
    "Below is a JSON list of git worktrees, each with a name, branch, PR title and recent commit subjects. "
    "For each one write ONE plain-English sentence (max 18 words) saying what work was done in it, "
    "for someone who does not remember it, e.g. 'Fixing a failed CI check before the merge to main.' "
    "Use only the evidence given; if it says little, say what it does say. "
    'Reply with ONLY a JSON object mapping each id to its sentence.\n\n'
)


def evidence_for(name, branch, pr_title, subjects):
    return {"name": name, "branch": branch, "pr": pr_title, "commits": [s for s in subjects if not s.startswith("Merge")][:8]}


def key_of(evidence):
    return hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()[:20]


def _ask(command, batch):
    payload = json.dumps({k: ev for k, ev in batch})
    done = subprocess.run(list(command), input=PROMPT + payload, capture_output=True, text=True, timeout=TIMEOUT_SECS)
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip()[:200] or f"exit {done.returncode}")
    text = done.stdout.strip()
    start, end = text.find("{"), text.rfind("}")
    parsed = json.loads(text[start:end + 1])
    return {k: v.strip() for k, v in parsed.items() if k in dict(batch) and isinstance(v, str) and v.strip()}


def summarize(command, out_dir, evidences):
    """{key: sentence} for every evidence whose sentence is known; a failed batch leaves its keys out."""
    cache_path = Path(out_dir) / "summaries.json"
    try:
        known = json.loads(cache_path.read_text())
    except (OSError, ValueError):
        known = {}
    missing = [(key_of(ev), ev) for ev in evidences if key_of(ev) not in known]
    missing = list({k: ev for k, ev in missing}.items())
    for i in range(0, len(missing), BATCH):
        try:
            known.update(_ask(command, missing[i:i + BATCH]))
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
            continue
    if missing:
        cache_path.write_text(json.dumps(known))
    return known
