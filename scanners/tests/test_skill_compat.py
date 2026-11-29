"""The skills run unchanged on the shared code (RT-01, RT-02, RT-09, RT-10)."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import skillrun

GOLDEN = Path(__file__).parent / "golden"
PINNED = Path.home() / "Projects/cleanup-dashboard/scanners"
ENTRY_POINTS = [
    ["worktree-prune-audit/scripts/scan_worktrees.py", "--help"],
    ["worktree-prune-audit/scripts/build_audit.py", "--help"],
    ["worktree-prune-audit/scripts/remove_gated.py"],
    ["tmux-prune-audit/scripts/audit_tmux.py", "--help"],
    ["dev-plan/scripts/plan_cleanup.py", "--self-test"],
]


def test_build_audit_verdicts_byte_identical(tmp_path):
    scan, html, stdout = skillrun.audit(skillrun.SKILLS, tmp_path)
    assert scan == (GOLDEN / "scan-before.json").read_text()
    assert html == (GOLDEN / "audit-before.html").read_text()
    assert stdout == (GOLDEN / "audit-before.stdout").read_text()


def test_plan_cleanup_self_test_passes():
    done = subprocess.run([sys.executable, str(skillrun.SKILLS / "dev-plan/scripts/plan_cleanup.py"), "--self-test"],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "plan-cleanup self-test: PASS" in done.stdout


def test_legacy_defaults_unchanged_without_a_config():
    defaults = skillrun.legacy_defaults(skillrun.SKILLS)
    assert hashlib.sha256(defaults.encode()).hexdigest() == (GOLDEN / "legacy-defaults.sha256").read_text().strip()


def test_skills_import_the_package_from_the_canonical_checkout():
    code = ("import sys; sys.path.insert(0, %r); import scan_worktrees, cleanup_scan; print(cleanup_scan.__file__)"
            % str(skillrun.SKILLS / "worktree-prune-audit/scripts"))
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env={k: v for k, v in os.environ.items() if k != "CLEANUP_SCAN_PATH"})
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(PINNED / "cleanup_scan/__init__.py")


def test_missing_package_fails_loudly_naming_the_path(tmp_path):
    missing = tmp_path / "no-such-checkout"
    for script, *args in ENTRY_POINTS:
        done = subprocess.run([sys.executable, str(skillrun.SKILLS / script), *args], capture_output=True, text=True,
                              env={**os.environ, "CLEANUP_SCAN_PATH": str(missing)})
        assert done.returncode != 0, script
        assert str(missing) in done.stderr, (script, done.stderr[-300:])
