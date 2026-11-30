"""LEAK-01: nothing tracked names a user's home, the author's account or the org it was built for. Allowed:
docs/examples/, the skill goldens (captured from the original skill), and the org name in README.md and
.claude-plugin/marketplace.json."""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXEMPT_DIRS = ("docs/examples/", "scanners/tests/golden/")
ORG_ALLOWED = ("README.md", ".claude-plugin/marketplace.json")
# Spelled in pieces so this file does not match itself.
HOME_PREFIX, ACCOUNT, ORG = "/Us" + "ers/", "mgr" + "ant", "st" + "ak"
PATTERNS = {HOME_PREFIX: re.compile(re.escape(HOME_PREFIX)), ACCOUNT: re.compile(ACCOUNT, re.I), ORG: re.compile(ORG, re.I)}


def test_leak01_no_tracked_file_names_a_user_or_the_org():
    files = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    hits = []
    for rel in filter(None, files.split("\0")):
        if rel.startswith(EXEMPT_DIRS):
            continue
        text = (REPO / rel).read_bytes().decode("utf-8", "replace")
        for name, pattern in PATTERNS.items():
            if name == ORG and rel in ORG_ALLOWED:
                continue
            hits += [f"{rel}: {name}" for _ in pattern.finditer(text)][:1]
    assert not hits, hits
