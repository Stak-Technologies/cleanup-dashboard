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

    def get(self, key, fp, compute, count=True):
        """`count=False` keeps a helper entry (a verdict cached beside its item) out of the reuse stats."""
        self.total += count
        if needs_rescan(self.old, key, fp):
            data = compute()
        else:
            data = self.old[key]["data"]
            self.reused += count
        self.new[key] = {"fp": fp, "data": data}
        return data

    def get_many(self, wanted, workers=8, on_done=None, count=True, valid=None):
        """[(key, fp, compute)] -> [data], recomputing changed items `workers` at a time. `count` as in `get`.
        `valid(data)` False also recomputes: for inputs read only after computing, so not in the fingerprint."""
        from concurrent.futures import ThreadPoolExecutor

        results = [None] * len(wanted)
        stale = []
        for i, (key, fp, compute) in enumerate(wanted):
            self.total += count
            if needs_rescan(self.old, key, fp) or (valid and not valid(self.old[key]["data"])):
                stale.append(i)
            else:
                results[i] = self.old[key]["data"]
                self.reused += count
                if on_done:
                    on_done()
        pool = ThreadPoolExecutor(max_workers=workers)
        try:
            futures = {pool.submit(wanted[i][2]): i for i in stale}
            for future, i in futures.items():
                results[i] = future.result()
                if on_done:
                    on_done()
        finally:
            # On a deadline or error, queued items must not keep running after the scan gave up.
            pool.shutdown(wait=False, cancel_futures=True)
        for (key, fp, _), data in zip(wanted, results):
            self.new[key] = {"fp": fp, "data": data}
        return results

    def peek(self, key):
        """The data this key held at the last save, whatever its fingerprint; None when there is none."""
        entry = self.old.get(key)
        return entry["data"] if isinstance(entry, dict) and "data" in entry else None

    def put(self, key, data):
        """Keep `data` under `key` for the next run; `peek` reads it back without a fingerprint."""
        self.new[key] = {"fp": "", "data": data}

    def save(self):
        save(self.path, self.new)

    def stats(self):
        return {"total": self.total, "reused": self.reused}
