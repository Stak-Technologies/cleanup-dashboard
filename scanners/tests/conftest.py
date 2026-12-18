import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fixtures  # noqa: E402

GH_RECORDED = Path(__file__).parent / "fixtures/gh-pr-list.json"


def write_config(tmp, facts, **extra):
    """Config for the fixture repo; gh output comes from a recorded file (mock-justification: GitHub API, not our code)."""
    gh = fixtures.gh_fixture(facts, Path(tmp) / "gh.json")
    cfg = {"repos": [str(facts["repo"])], "gh_command": ["sh", "-c", f"cat '{gh}'", "gh"], "summary_command": ["false"], **extra}
    path = Path(tmp) / "config.json"
    path.write_text(json.dumps(cfg))
    return path


@pytest.fixture(scope="session")
def repo_ro(tmp_path_factory):
    """A fixture repo the tests only read."""
    return fixtures.build_repo(tmp_path_factory.mktemp("ro"))


@pytest.fixture
def repo_rw(tmp_path):
    return fixtures.build_repo(tmp_path / "rw")


@pytest.fixture(autouse=True)
def never_call_the_real_summarizer(monkeypatch):
    """A test config that does not name `summary_command` must not reach the real `claude`."""
    from cleanup_scan import config
    monkeypatch.setitem(config.DEFAULTS, "summary_command", ["false"])
