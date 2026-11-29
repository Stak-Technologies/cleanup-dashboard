import json

import pytest
from conftest import GH_RECORDED, write_config

from cleanup_scan import jobs
from cleanup_scan.branches import classify_branch
from cleanup_scan.gh import by_head, parse_prs

TIP = "a" * 40


def facts(**over):
    base = {"kind": "local", "name": "f/x", "tip": TIP, "integration": ["staging", "main"], "is_integration": False,
            "is_current": False, "checked_out_in": None, "merged_into": [], "pr": None, "remote_exists": None,
            "cherry": "unique", "ahead": 2, "pushed": True}
    return {**base, **over}


def test_ancestor_of_any_integration_branch_is_prune():
    assert classify_branch(facts(merged_into=["main"]))[0] == "prune"


def test_squash_merged_pr_at_this_tip_is_prune():
    pr = {"number": 5, "state": "MERGED", "headRefOid": TIP, "baseRefName": "staging"}
    assert classify_branch(facts(pr=pr)) == ("prune", "PR #5 merged into staging at this exact tip")


def test_pr_merged_into_a_non_integration_base_is_not_prune():
    pr = {"number": 5, "state": "MERGED", "headRefOid": TIP, "baseRefName": "plan-x/main"}
    verdict, evidence = classify_branch(facts(pr=pr))
    assert verdict == "flag" and "not an integration branch" in evidence


def test_pr_merged_from_an_older_tip_is_not_prune():
    pr = {"number": 5, "state": "MERGED", "headRefOid": "b" * 40, "baseRefName": "staging"}
    assert classify_branch(facts(pr=pr))[0] == "flag"


def test_checked_out_in_a_worktree_is_keep():
    assert classify_branch(facts(checked_out_in="/w", merged_into=["staging"]))[0] == "keep"


@pytest.mark.parametrize("over", [{"is_integration": True}, {"is_current": True}])
def test_trunk_integration_and_current_branch_are_never_rows(over):
    assert classify_branch(facts(merged_into=["staging"], **over)) is None


def test_unmerged_pushed_is_flag_and_local_only_says_so():
    assert classify_branch(facts()) == ("flag", "2 commits not on origin/staging; pushed")
    verdict, evidence = classify_branch(facts(pushed=False))
    assert verdict == "flag" and "local-only" in evidence


def test_tracking_ref_absent_from_ls_remote_is_stale():
    verdict, evidence = classify_branch(facts(kind="remote", remote_exists=False))
    assert verdict == "flag" and evidence.startswith("stale remote ref")


def test_recorded_gh_output_parses_against_the_contract():
    rows = parse_prs(GH_RECORDED.read_text())
    assert len(rows) >= 6
    assert {r["state"] for r in rows} >= {"MERGED", "OPEN", "CLOSED"}
    assert any(r["baseRefName"] not in ("staging", "main") for r in rows)
    assert all(r["mergedAt"] is None for r in rows if r["state"] == "OPEN")
    assert set(by_head(rows)) == {r["headRefName"] for r in rows if r["state"] != "CLOSED"}


@pytest.mark.parametrize("field,value", [("headRefOid", "short"), ("state", "DRAFT"), ("number", "7")])
def test_contract_names_the_broken_field(field, value):
    rows = json.loads(GH_RECORDED.read_text())
    rows[0][field] = value
    with pytest.raises(ValueError, match=field):
        parse_prs(json.dumps(rows))


def test_branch_scan_on_fixture(tmp_path, repo_ro):
    config, out = write_config(tmp_path, repo_ro), tmp_path / "out"
    assert jobs.run_scan("branches", config, out) == 0
    rows = {(i["category"], i["name"]): (i["verdict"], i["evidence"])
            for i in json.loads((out / "branches.json").read_text())["items"]}
    assert rows[("local_branches", "f/stale-local")][0] == "prune"
    assert rows[("local_branches", "f/merged")][0] == "keep"
    assert rows[("local_branches", "f/orphan-local")] == ("flag", "1 commits not on origin/staging; local-only, never pushed")
    assert rows[("local_branches", "f/pushed-only")] == ("flag", "1 commits not on origin/staging; pushed")
    assert rows[("remote_branches", "f/squashed")][0] == "prune"
    assert rows[("remote_branches", "f/gone")][1].startswith("stale remote ref")
    assert "not an integration branch" in rows[("remote_branches", "f/ahead-pushed")][1]
    assert not {n for _, n in rows} & {"staging", "main", "HEAD"}
