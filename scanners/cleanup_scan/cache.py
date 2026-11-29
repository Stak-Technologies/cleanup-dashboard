"""Per-item scan cache: an item is rescanned only when its fingerprint changes."""
import hashlib
import json
import os
from pathlib import Path

SCHEMA_VERSION = 1


def fingerprint(**parts):
    """Stable hash of the facts that decide whether an item changed (HEAD, index mtime, trunk tip, ...)."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def load(path):
    """{key: {fp, data}}; empty (a full rescan) when the file is missing, corrupt or from another schema."""
    try:
        doc = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA_VERSION or not isinstance(doc.get("items"), dict):
        return {}
    return doc["items"]


def needs_rescan(cache, key, fp):
    entry = cache.get(key)
    return not (isinstance(entry, dict) and entry.get("fp") == fp and "data" in entry)


def save(path, items):
    write_json_atomic(path, {"schema": SCHEMA_VERSION, "items": items})


def write_json_atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value))
    os.replace(tmp, path)


class Cached:
    """Reads the old cache, collects the entries this run used, counts reuse."""

    def __init__(self, path):
        self.path, self.old, self.new, self.reused, self.total = Path(path), load(path), {}, 0, 0

    def get(self, key, fp, compute):
        self.total += 1
        if needs_rescan(self.old, key, fp):
            data = compute()
        else:
            data = self.old[key]["data"]
            self.reused += 1
        self.new[key] = {"fp": fp, "data": data}
        return data

    def save(self):
        save(self.path, self.new)

    def stats(self):
        return {"total": self.total, "reused": self.reused}
