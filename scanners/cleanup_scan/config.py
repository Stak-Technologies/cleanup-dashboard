"""Settings file for the pane's scans (`~/.config/cleanup-dashboard/config.json` by default).

The skills never read it: they keep their own built-in defaults (RT-09).
"""
import json
import os
from pathlib import Path

DEFAULT_PATH = Path.home() / ".config/cleanup-dashboard/config.json"
CATEGORIES = ("worktrees", "plans", "local_branches", "remote_branches", "tmux")
DEFAULTS = {
    "repos": [],
    "plan_root": None,
    "categories": {c: True for c in CATEGORIES},
    "integration_branches": ["staging", "main"],
    "noise": {"extra": []},
    "gh_command": ["gh"],
    "summary_command": ["claude", "-p", "--model", "haiku"],
    "tmux": {"infra": {}, "lane_state_dir": None, "lane_sh": None, "checkpoint_dir": None,
             "sample_secs": 20, "idle_min": 120},
    "scan_deadline_secs": 1800,
    "state_dir": "~/.cache/cleanup-dashboard/state",
}


class ConfigError(ValueError):
    pass


def _path(p):
    return str(Path(os.path.expanduser(p)).resolve()) if p else None


def _strings(value, where):
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise ConfigError(f"{where} must be a list of non-empty strings")
    return list(value)


def _check_keys(given, allowed, where):
    unknown = sorted(set(given) - set(allowed))
    if unknown:
        raise ConfigError(f"unknown key{'s' if len(unknown) > 1 else ''} in {where}: {', '.join(unknown)}")


def load_config(path=DEFAULT_PATH):
    """Parsed config with every default filled in. A missing file gives the defaults (no repos,
    no plan root, every category on). Repos come back as [{path, integration_branches}]."""
    path = Path(path)
    if not path.is_file():
        raw = {}
    else:
        try:
            raw = json.loads(path.read_text())
        except ValueError as err:
            raise ConfigError(f"{path} is not valid JSON: {err}") from None
        if not isinstance(raw, dict):
            raise ConfigError(f"{path} must hold a JSON object")
    _check_keys(raw, DEFAULTS, "config")
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg["integration_branches"] = _strings(raw.get("integration_branches", cfg["integration_branches"]),
                                           "integration_branches")
    repos = []
    for entry in raw.get("repos", []):
        if isinstance(entry, str):
            entry = {"path": entry}
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ConfigError("each repos entry must be a path or {\"path\": ..., \"integration_branches\": [...]}")
        _check_keys(entry, ("path", "integration_branches"), "repos entry")
        branches = entry.get("integration_branches")
        repos.append({"path": _path(entry["path"]),
                      "integration_branches": _strings(branches, "repos[].integration_branches")
                      if branches is not None else list(cfg["integration_branches"])})
    cfg["repos"] = repos
    cfg["plan_root"] = _path(raw.get("plan_root"))
    categories = raw.get("categories", {})
    _check_keys(categories, CATEGORIES, "categories")
    cfg["categories"].update({k: bool(v) for k, v in categories.items()})
    noise = raw.get("noise", {})
    _check_keys(noise, ("extra",), "noise")
    cfg["noise"]["extra"] = _strings(noise.get("extra", []), "noise.extra")
    cfg["gh_command"] = _strings(raw.get("gh_command", cfg["gh_command"]), "gh_command")
    cfg["summary_command"] = _strings(raw.get("summary_command", cfg["summary_command"]), "summary_command")
    tmux = raw.get("tmux", {})
    _check_keys(tmux, DEFAULTS["tmux"], "tmux")
    cfg["tmux"].update(tmux)
    for key in ("lane_state_dir", "lane_sh", "checkpoint_dir"):
        cfg["tmux"][key] = _path(cfg["tmux"][key])
    cfg["scan_deadline_secs"] = int(raw.get("scan_deadline_secs", cfg["scan_deadline_secs"]))
    cfg["state_dir"] = _path(raw.get("state_dir", cfg["state_dir"]))
    return cfg
