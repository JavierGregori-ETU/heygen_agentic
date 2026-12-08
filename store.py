"""
JSON-file persistence for the prototype (production would use the real DB).

Layout under data_dir:
  simulations/<sim_id>.json
  results/<sim_id>/<result_id>.json
  usage/<customer_id>/<YYYY-MM-DD>.json   {"preview_sessions": n, "generation_calls": n}

Both the server and the Streamlit app write here, so writes are atomic
(tmp file + os.replace) and usage counters take an exclusive file lock.
"""

import fcntl
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class LimitExceeded(Exception):
    def __init__(self, kind: str, limit: int):
        self.kind = kind
        self.limit = limit
        super().__init__(
            f"Daily limit reached: {limit} {kind.replace('_', ' ')} per day for this account. "
            "It resets at midnight UTC — or ask Skillwell to raise it."
        )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def context_hash(sim: dict) -> str:
    """Hash of everything that goes into the HeyGen context."""
    facts = (sim.get("preparation_notes") or {}).get("key_facts")
    payload = json.dumps([sim.get("persona_prompt"), sim.get("opening_line"), facts], ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def context_name(sim: dict) -> str:
    return f"Skillwell Agentic — {sim['id']} — {context_hash(sim)}"


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)

    # ── Simulations ──────────────────────────────────────────────────────────
    def _sim_path(self, sim_id: str) -> Path:
        if not _SAFE_ID.match(sim_id or ""):
            raise ValueError(f"Invalid simulation id: {sim_id!r}")
        return self.data_dir / "simulations" / f"{sim_id}.json"

    def save_simulation(self, sim: dict) -> None:
        _atomic_write_json(self._sim_path(sim["id"]), sim)

    def load_simulation(self, sim_id: str) -> dict | None:
        try:
            return _read_json(self._sim_path(sim_id))
        except ValueError:
            return None

    def list_simulations(self, customer_id: str) -> list[dict]:
        folder = self.data_dir / "simulations"
        if not folder.exists():
            return []
        sims = [_read_json(p) for p in folder.glob("*.json")]
        mine = [s for s in sims if s and s.get("customer_id") == customer_id]
        return sorted(mine, key=lambda s: s.get("updated_at", ""), reverse=True)

    # ── Results ──────────────────────────────────────────────────────────────
    def _result_path(self, sim_id: str, result_id: str) -> Path:
        if not _SAFE_ID.match(result_id or ""):
            raise ValueError(f"Invalid result id: {result_id!r}")
        return self._sim_path(sim_id).parent.parent / "results" / sim_id / f"{result_id}.json"

    def save_result(self, result: dict) -> bool:
        """Saves once; returns False if a result with this id already exists
        (Streamlit reruns must not double-count an attempt)."""
        path = self._result_path(result["simulation_id"], result["id"])
        if path.exists():
            return False
        _atomic_write_json(path, result)
        return True

    def list_results(self, sim_id: str) -> list[dict]:
        folder = self.data_dir / "results" / sim_id
        if not _SAFE_ID.match(sim_id or "") or not folder.exists():
            return []
        results = [_read_json(p) for p in folder.glob("*.json")]
        return sorted((r for r in results if r), key=lambda r: r.get("completed_at", ""))

    # ── Daily usage caps ─────────────────────────────────────────────────────
    @contextmanager
    def _usage_file(self, customer_id: str):
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        path = self.data_dir / "usage" / customer_id / f"{day}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_suffix(".lock")
        with open(lock_path, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                usage = _read_json(path) or {}
                yield usage
                _atomic_write_json(path, usage)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def consume(self, customer_id: str, kind: str, limit: int) -> int:
        """Increment today's counter for `kind`, or raise LimitExceeded."""
        with self._usage_file(customer_id) as usage:
            used = usage.get(kind, 0)
            if used >= limit:
                raise LimitExceeded(kind, limit)
            usage[kind] = used + 1
            return usage[kind]

    def usage_today(self, customer_id: str) -> dict:
        with self._usage_file(customer_id) as usage:
            return dict(usage)
