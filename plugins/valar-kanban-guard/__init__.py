"""valar-kanban-guard: block a Valar Kanban task after N consecutive outage retries.

Hermes treats an unreachable model endpoint as a transient provider wall: the worker exits
rate-limited, the task is requeued without counting a failure and retried every ~5 minutes,
forever. This observer caps that for tasks assigned to Valar profiles.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

MAX_RATE_LIMITED_RUNS = 12  # ~5 min cooldown + in-place retries each: about an hour
VALAR_ASSIGNEES = frozenset({"manwe", "varda", "aule", "iluvatar"})
AUTHOR = "valar-kanban-guard"
ALERT_LOG = Path.home() / "valar-instance" / "alerts.log"


def rate_limited_streak(conn: sqlite3.Connection, task_id: str, limit: int = MAX_RATE_LIMITED_RUNS) -> int:
    """Consecutive most-recent finished runs of the task whose outcome is ``rate_limited``."""
    rows = conn.execute(
        "SELECT outcome FROM task_runs WHERE task_id = ? AND ended_at IS NOT NULL ORDER BY id DESC LIMIT ?",
        (task_id, limit + 1)).fetchall()
    streak = 0
    for (outcome,) in rows:
        if outcome != "rate_limited":
            break
        streak += 1
    return streak


def _alert(task_id: str, assignee: str, message: str, alert_log: Path) -> None:
    try:
        alert_log.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(alert_log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} kanban task {task_id} ({assignee}): {message}\n")
    except OSError:
        logger.warning("valar-kanban-guard: could not write %s", alert_log)


def enforce_cap(conn: sqlite3.Connection, task_id: str, assignee: str = "", *,
                limit: int = MAX_RATE_LIMITED_RUNS, alert_log: Path = ALERT_LOG) -> bool:
    """Block the task when its rate-limited streak reached ``limit``. True when it blocked."""
    from hermes_cli import kanban_db as kb
    streak = rate_limited_streak(conn, task_id, limit)
    if streak < limit:
        return False
    row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None or row[0] in ("blocked", "done", "archived"):
        return False
    reason = (f"Model endpoint unreachable for {streak} consecutive attempts (~1 hour). "
              f"Blocked by {AUTHOR}; check the local LLM server, then unblock the task.")
    if not kb.block_task(conn, task_id, reason=reason, kind="needs_input"):
        return False
    kb.add_comment(conn, task_id, AUTHOR, reason)
    _alert(task_id, assignee, reason, alert_log)
    logger.warning("valar-kanban-guard: blocked %s after %d rate-limited runs", task_id, streak)
    return True


def _on_worker_exited(task_id: str = "", *, exit_kind: Optional[str] = None, assignee: Optional[str] = None,
                      board: Optional[str] = None, **_kw) -> None:
    if exit_kind != "rate_limited" or (assignee or "") not in VALAR_ASSIGNEES:
        return
    try:
        from hermes_cli.kanban_db_connect import connect_closing
        with connect_closing(board=board) as conn:
            enforce_cap(conn, task_id, assignee or "")
    except Exception:  # observers must never break dispatch
        logger.exception("valar-kanban-guard: cap check failed for %s", task_id)


def register(ctx) -> None:
    ctx.register_hook("on_kanban_worker_exited", _on_worker_exited)
