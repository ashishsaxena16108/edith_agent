import os
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

DB = os.getenv("REMINDER_DB", "reminders.db")
VALID_REPEAT_TYPES = {"once", "hourly", "daily"}
LOCAL_USER_ID = "local"

ReminderFireCallback = Callable[[str, int, str, str], None]

_checker_thread: threading.Thread | None = None


def init_db() -> None:
    with sqlite3.connect(DB) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL DEFAULT 'local',
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                remind_at TEXT NOT NULL,
                repeat_type TEXT NOT NULL DEFAULT 'once',
                enabled INTEGER NOT NULL DEFAULT 1
            )
            """
        )

        cols = [row[1] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()]

        # Older DBs created before user-specific reminders.
        if "user_id" not in cols:
            conn.execute(
                "ALTER TABLE reminders ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'"
            )

        # Older DBs that had `sent` but no repeat/enabled columns.
        if "repeat_type" not in cols:
            conn.execute(
                "ALTER TABLE reminders ADD COLUMN repeat_type TEXT NOT NULL DEFAULT 'once'"
            )
        if "enabled" not in cols:
            conn.execute(
                "ALTER TABLE reminders ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1"
            )
            if "sent" in cols:
                conn.execute(
                    "UPDATE reminders SET enabled = CASE WHEN sent = 1 THEN 0 ELSE 1 END"
                )

        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_reminders_user_due
            ON reminders(user_id, enabled, remind_at)
            """
        )
        conn.commit()


def _normalize_user_id(user_id: str | None) -> str:
    value = str(user_id or LOCAL_USER_ID).strip()
    return value[:128] if value else LOCAL_USER_ID


def _parse_remind_at(remind_at: str) -> datetime:
    return datetime.strptime(remind_at, "%Y-%m-%d %H:%M:%S")


def _next_occurrence(remind_at: str, repeat_type: str) -> str | None:
    dt = _parse_remind_at(remind_at)
    now = datetime.now()

    delta = {
        "hourly": timedelta(hours=1),
        "daily": timedelta(days=1),
    }.get(repeat_type)

    if delta is None:
        return None

    next_dt = dt + delta
    while next_dt <= now:
        next_dt += delta

    return next_dt.strftime("%Y-%m-%d %H:%M:%S")


def add_reminder(
    title: str,
    message: str,
    remind_at: str = "",
    delay_seconds: int = 0,
    repeat_type: str = "once",
    user_id: str = LOCAL_USER_ID,
) -> str:
    """
    Add a reminder for one user.

    - remind_at: 'YYYY-MM-DD HH:MM:SS' local time
    - delay_seconds: alternative to remind_at
    - repeat_type: once | hourly | daily
    - user_id: owner of the reminder
    """
    try:
        user_id = _normalize_user_id(user_id)
        repeat_type = (repeat_type or "once").lower().strip()
        if repeat_type not in VALID_REPEAT_TYPES:
            return "Error: repeat_type must be one of: once, hourly, daily."

        if remind_at:
            remind_dt = _parse_remind_at(remind_at)
        elif delay_seconds > 0:
            remind_dt = datetime.now() + timedelta(seconds=delay_seconds)
        else:
            return "Error: provide either remind_at or delay_seconds."

        remind_at_str = remind_dt.strftime("%Y-%m-%d %H:%M:%S")

        with sqlite3.connect(DB) as conn:
            conn.execute(
                """
                INSERT INTO reminders (user_id, title, message, remind_at, repeat_type, enabled)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (user_id, title, message, remind_at_str, repeat_type),
            )
            conn.commit()

        return (
            f"Reminder saved for {user_id}: [{repeat_type}] at {remind_at_str} | "
            f"{title} - {message}"
        )
    except ValueError:
        return "Error: remind_at must be in format YYYY-MM-DD HH:MM:SS"
    except Exception as exc:
        return f"Error saving reminder: {exc}"


def get_reminders(user_id: str = LOCAL_USER_ID, limit: int = 20) -> list[dict[str, Any]]:
    """Return reminders for one user as structured data."""
    user_id = _normalize_user_id(user_id)
    limit = max(1, min(int(limit), 100))

    with sqlite3.connect(DB) as conn:
        rows = conn.execute(
            """
            SELECT id, title, message, remind_at, repeat_type, enabled
            FROM reminders
            WHERE user_id = ?
            ORDER BY enabled DESC, remind_at ASC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()

    return [
        {
            "id": rid,
            "title": title,
            "message": message,
            "remind_at": remind_at,
            "repeat_type": repeat_type,
            "enabled": bool(enabled),
        }
        for rid, title, message, remind_at, repeat_type, enabled in rows
    ]


def list_reminders(user_id: str = LOCAL_USER_ID) -> str:
    """List recent reminders for one user."""
    try:
        reminders = get_reminders(user_id)
        if not reminders:
            return "No reminders found."

        lines = []
        for item in reminders:
            status = "active" if item["enabled"] else "inactive"
            lines.append(
                f"[{item['id']}] {item['remind_at']} | {item['repeat_type']} | "
                f"{status} | {item['title']}: {item['message']}"
            )
        return "\n".join(lines)
    except Exception as exc:
        return f"Error listing reminders: {exc}"


def disable_reminder(reminder_id: int, user_id: str = LOCAL_USER_ID) -> str:
    """Disable a reminder only if it belongs to this user."""
    try:
        user_id = _normalize_user_id(user_id)
        with sqlite3.connect(DB) as conn:
            cur = conn.execute(
                "UPDATE reminders SET enabled = 0 WHERE id = ? AND user_id = ?",
                (reminder_id, user_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                return f"No reminder found with id {reminder_id}."
        return f"Reminder {reminder_id} disabled."
    except Exception as exc:
        return f"Error disabling reminder: {exc}"


def _fire_reminder(
    user_id: str,
    reminder_id: int,
    title: str,
    message: str,
    on_fire: ReminderFireCallback | None,
) -> None:
    if on_fire:
        try:
            on_fire(user_id, reminder_id, title, message)
            return
        except Exception as exc:
            print(f"[reminder callback error] {exc}", flush=True)

    try:
        subprocess.run(["notify-send", title, message], check=False)
    except Exception as exc:
        print(f"[desktop notification error] {exc}", flush=True)


def _check_due_reminders(on_fire: ReminderFireCallback | None = None) -> None:
    while True:
        try:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with sqlite3.connect(DB) as conn:
                rows = conn.execute(
                    """
                    SELECT id, user_id, title, message, remind_at, repeat_type
                    FROM reminders
                    WHERE enabled = 1 AND remind_at <= ?
                    ORDER BY remind_at ASC
                    """,
                    (now,),
                ).fetchall()

                for rid, user_id, title, message, remind_at, repeat_type in rows:
                    _fire_reminder(
                        _normalize_user_id(user_id),
                        rid,
                        title,
                        message,
                        on_fire,
                    )
                    print(
                        f"\n  [reminder fired] user={user_id} {title}: {message}\n",
                        end="",
                        flush=True,
                    )

                    if repeat_type == "once":
                        conn.execute(
                            "UPDATE reminders SET enabled = 0 WHERE id = ?",
                            (rid,),
                        )
                    else:
                        next_time = _next_occurrence(remind_at, repeat_type)
                        if next_time:
                            conn.execute(
                                "UPDATE reminders SET remind_at = ? WHERE id = ?",
                                (next_time, rid),
                            )
                        else:
                            conn.execute(
                                "UPDATE reminders SET enabled = 0 WHERE id = ?",
                                (rid,),
                            )

                conn.commit()
        except Exception as exc:
            print(f"\n  [reminder checker error] {exc}\n", end="", flush=True)

        time.sleep(10)


def start_reminder_checker(on_fire: ReminderFireCallback | None = None) -> threading.Thread:
    global _checker_thread

    init_db()
    if _checker_thread and _checker_thread.is_alive():
        return _checker_thread

    _checker_thread = threading.Thread(
        target=_check_due_reminders,
        kwargs={"on_fire": on_fire},
        daemon=True,
        name="reminder-checker",
    )
    _checker_thread.start()
    return _checker_thread


if __name__ == "__main__":
    init_db()
    print("Reminder checker running. Press Ctrl+C to stop.")
    try:
        _check_due_reminders()
    except KeyboardInterrupt:
        print("\nReminder checker stopped.")
