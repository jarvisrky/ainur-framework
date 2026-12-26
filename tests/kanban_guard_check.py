"""Exercise valar-kanban-guard against Hermes' real Kanban DB code on a throwaway database.

Run by test_safety.py under Hermes' own venv Python (it needs hermes_cli importable), with
HERMES_HOME pointing at a temp dir. Prints one JSON object with the observations.

What is real: the Kanban schema (created by hermes_cli's connect/init_db), create_task,
block_task, add_comment, and the plugin code. What is simulated: the finished runs, inserted as
task_runs rows with outcome 'rate_limited' (a real hour-long outage is not practical in a test).
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import time
from pathlib import Path

HERMES_AGENT = Path.home() / ".hermes" / "hermes-agent"
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "valar-kanban-guard" / "__init__.py"
sys.path.insert(0, str(HERMES_AGENT))

from hermes_cli import kanban_db as kb  # noqa: E402
from hermes_cli.kanban_db_connect import connect  # noqa: E402

spec = importlib.util.spec_from_file_location("valar_kanban_guard", PLUGIN)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def add_runs(conn, task_id: str, outcomes: list[str]) -> None:
    now = int(time.time())
    for i, outcome in enumerate(outcomes):
        conn.execute("INSERT INTO task_runs (task_id, profile, status, started_at, ended_at, outcome) "
                     "VALUES (?, 'manwe', 'released', ?, ?, ?)", (task_id, now + i, now + i, outcome))
    conn.commit()


def status(conn, task_id: str) -> str:
    return conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()[0]


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="valar-kanban-"))
    conn = connect(db_path=tmp / "kanban.db")
    alert = tmp / "alerts.log"
    out: dict = {"limit": guard.MAX_RATE_LIMITED_RUNS}
    n = guard.MAX_RATE_LIMITED_RUNS

    # 1. n-1 consecutive outage retries: not blocked yet.
    t1 = kb.create_task(conn, title="valar test: outage", assignee="manwe")
    t1 = getattr(t1, "id", t1)
    add_runs(conn, t1, ["rate_limited"] * (n - 1))
    out["below_limit_blocked"] = guard.enforce_cap(conn, t1, "manwe", alert_log=alert)
    out["below_limit_status"] = status(conn, t1)

    # 2. The n-th consecutive retry: blocked, commented, alert written.
    add_runs(conn, t1, ["rate_limited"])
    out["at_limit_blocked"] = guard.enforce_cap(conn, t1, "manwe", alert_log=alert)
    out["at_limit_status"] = status(conn, t1)
    out["comment_by_guard"] = bool(conn.execute(
        "SELECT 1 FROM task_comments WHERE task_id = ? AND author = ?", (t1, guard.AUTHOR)).fetchone())
    out["alert_written"] = alert.is_file() and t1 in alert.read_text()
    out["alert_mode"] = oct(alert.stat().st_mode & 0o777) if alert.is_file() else None
    out["second_call_noop"] = guard.enforce_cap(conn, t1, "manwe", alert_log=alert) is False

    # 3. A non-outage run breaks the streak: n runs total but not consecutive -> not blocked.
    t2 = kb.create_task(conn, title="valar test: interrupted streak", assignee="manwe")
    t2 = getattr(t2, "id", t2)
    add_runs(conn, t2, ["rate_limited"] * (n - 1) + ["crashed"] + ["rate_limited"] * (n - 1))
    out["broken_streak_blocked"] = guard.enforce_cap(conn, t2, "manwe", alert_log=alert)

    # 4. Hook filter: non-Valar assignees and non-rate-limited exits are ignored.
    calls = []
    real = guard.enforce_cap
    guard.enforce_cap = lambda *a, **k: calls.append(a) or False
    guard._on_worker_exited(t1, exit_kind="rate_limited", assignee="someone-else")
    guard._on_worker_exited(t1, exit_kind="crashed", assignee="manwe")
    guard.enforce_cap = real
    out["hook_ignored_non_valar"] = calls == []

    print(json.dumps(out))


if __name__ == "__main__":
    main()
