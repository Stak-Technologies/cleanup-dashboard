"""Capture the skills' outputs on the fixtures BEFORE the code moves (RT-01, RT-03, RT-04, RT-09).

usage: capture_goldens.py <skills dir holding the pre-move scripts>
"""
import hashlib
import sys
import tempfile
from pathlib import Path

import skillrun

GOLDEN = Path(__file__).parent / "golden"


def main(skills):
    with tempfile.TemporaryDirectory() as tmp:
        scan, html, stdout = skillrun.audit(skills, tmp)
        (GOLDEN / "scan-before.json").write_text(scan)
        (GOLDEN / "audit-before.html").write_text(html)
        (GOLDEN / "audit-before.stdout").write_text(stdout)
    with tempfile.TemporaryDirectory() as tmp:
        (GOLDEN / "remove-before.txt").write_text(skillrun.remove_gated(skills, tmp))
    with tempfile.TemporaryDirectory() as tmp:
        (GOLDEN / "tmux-before.json").write_text(skillrun.tmux_audit(skills, tmp))
    defaults = skillrun.legacy_defaults(skills)
    # The values are personal paths: the repo keeps only their hash, the plan folder the readable copy.
    (GOLDEN / "legacy-defaults.sha256").write_text(hashlib.sha256(defaults.encode()).hexdigest() + "\n")
    print(defaults)


if __name__ == "__main__":
    main(sys.argv[1])
