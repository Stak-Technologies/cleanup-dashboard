import json
import sys

from conftest import write_config
from fixtures import git

from cleanup_scan import jobs


def test_canonical_checkout_on_a_feature_branch_is_never_a_row(tmp_path, repo_rw):
    git(repo_rw["repo"], "checkout", "-q", "-b", "canon-feature")
    config, out = write_config(tmp_path, repo_rw), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    assert jobs.run_scan("branches", config, out) == 0
    worktrees = json.loads((out / "worktrees.json").read_text())["items"]
    assert str(repo_rw["repo"]) not in {i["path"] for i in worktrees}
    assert len(worktrees) == 12
    progress = json.loads((out / "worktrees.progress.json").read_text())
    assert progress["n"] == progress["m"] == 2 * (len(worktrees) + 1)
    branch_names = {i["name"] for i in json.loads((out / "branches.json").read_text())["items"]}
    assert not branch_names & {"canon-feature", "staging", "main"}


def test_worktree_rows_carry_the_legacy_verdicts(tmp_path, repo_ro):
    config, out = write_config(tmp_path, repo_ro), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    rows = {i["name"]: i for i in json.loads((out / "worktrees.json").read_text())["items"]}
    assert {n for n, r in rows.items() if r["verdict"] == "prune"} == {
        "app-merged", "app-noise-only", "app-linker", "app-husk", "app-detached-pushed",
        "app-squashed", "app-merge-commit-ahead"}
    assert rows["app-unique-ignored"]["facts"]["unique_ignored"] == ["data/gold.json"]
    assert rows["app-ahead-local"]["facts"]["open_pr"]["number"] == 9


def test_find_repos_lists_canonical_checkouts_with_two_or_more_worktrees(tmp_path, repo_ro):
    import subprocess
    single = tmp_path / "nested/single"
    single.mkdir(parents=True)
    git(single, "init", "-q")
    done = subprocess.run(["python3", "-m", "cleanup_scan", "find-repos", "--root", str(repo_ro["root"]),
                           "--root", str(tmp_path)], capture_output=True, text=True,
                          cwd=str(jobs.Path(jobs.__file__).parent.parent))
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [{"path": str(repo_ro["repo"]), "worktrees": 13}]


def test_a_worktree_whose_folder_is_gone_is_a_row_not_a_crash(tmp_path, repo_rw):
    import shutil
    shutil.rmtree(repo_rw["worktrees"]["noise-only"])
    config, out = write_config(tmp_path, repo_rw), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    rows = {i["name"]: i for i in json.loads((out / "worktrees.json").read_text())["items"]}
    assert rows["app-noise-only"]["facts"]["missing"] is True
    assert rows["app-noise-only"]["evidence"].startswith("folder is gone")


def test_a_worktree_with_thousands_of_ignored_files_keeps_the_output_small(tmp_path, repo_rw):
    # The pane reads this file through an engine read capped at 4 MiB; a full file list once made it 12 MB.
    worktree = repo_rw["root"] / "app-unique-ignored"
    for i in range(500):
        (worktree / "data" / f"blob-{i:04}.json").write_text(str(i))
    config, out = write_config(tmp_path, repo_rw), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    facts = {i["name"]: i for i in json.loads((out / "worktrees.json").read_text())["items"]}["app-unique-ignored"]["facts"]
    assert len(facts["unique_ignored"]) == 20
    assert facts["unique_ignored_count"] == 501


def test_last_commit_subject_skips_merges_and_clips():
    from cleanup_scan.worktrees import last_commit_subject
    assert last_commit_subject(["a1 Merge branch 'x'", "b2 Add ledger return handling"]) == "Add ledger return handling"
    assert last_commit_subject(["a1 Merge branch 'x'"]) is None
    assert last_commit_subject([]) is None
    clipped = last_commit_subject(["c3 " + "x" * 200])
    assert len(clipped) == 80 and clipped.endswith("…")


def test_a_worktree_row_carries_a_one_sentence_summary_written_from_its_branch_and_commits(tmp_path, repo_ro):
    script = tmp_path / "summarize.py"
    script.write_text(
        "import json, sys\n"
        "text = sys.stdin.read()\n"
        "items = json.loads(text[text.index('{\\n') if '{\\n' in text else text.index('{'):])\n"
        "print(json.dumps({k: 'Work on ' + (v['branch'] or v['name']) + '.' for k, v in items.items()}))\n")
    config, out = write_config(tmp_path, repo_ro, summary_command=[sys.executable, str(script)]), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    rows = {i["name"]: i for i in json.loads((out / "worktrees.json").read_text())["items"]}
    assert rows["app-ahead-local"]["facts"]["work_summary"].startswith("Work on ")
    cached = json.loads((out / "summaries.json").read_text())["sentences"]
    assert len(cached) >= len(rows) - 2


def test_a_failing_summarizer_leaves_the_sentence_empty_not_the_scan_broken(tmp_path, repo_ro):
    config, out = write_config(tmp_path, repo_ro), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    rows = json.loads((out / "worktrees.json").read_text())["items"]
    assert rows and all(r["facts"]["work_summary"] is None for r in rows)


def test_the_summarizer_runs_with_no_tools_no_session_and_an_empty_folder_and_nothing_else_is_asked(tmp_path, repo_ro):
    log = tmp_path / "argv.json"
    script = tmp_path / "record.py"
    script.write_text(
        "import json, os, sys\n"
        f"open({str(log)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'cwd': os.getcwd(), 'files': os.listdir('.')}}))\n"
        "print('{}')\n")
    config, out = write_config(tmp_path, repo_ro, summary_command=[sys.executable, str(script)]), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    seen = json.loads(log.read_text())
    assert seen["argv"][-7:] == ["--tools", "", "--strict-mcp-config", "--no-session-persistence",
                                 "--disable-slash-commands", "--setting-sources", ""]
    assert seen["files"] == [] and not seen["cwd"].startswith(str(repo_ro["root"]))


def test_an_empty_summary_command_turns_summaries_off_and_the_scan_still_succeeds(tmp_path, repo_ro):
    config, out = write_config(tmp_path, repo_ro, summary_command=[]), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    assert all(r["facts"]["work_summary"] is None for r in json.loads((out / "worktrees.json").read_text())["items"])
    assert not (out / "summaries.json").exists()


def test_a_failed_summary_batch_is_not_retried_straight_away(tmp_path, repo_ro):
    calls = tmp_path / "calls"
    script = tmp_path / "fail.py"
    script.write_text(f"open({str(calls)!r}, 'a').write('x')\nraise SystemExit(1)\n")
    config, out = write_config(tmp_path, repo_ro, summary_command=[sys.executable, str(script)]), tmp_path / "out"
    assert jobs.run_scan("worktrees", config, out) == 0
    first = len(calls.read_text())
    assert jobs.run_scan("worktrees", config, out) == 0
    assert len(calls.read_text()) == first
