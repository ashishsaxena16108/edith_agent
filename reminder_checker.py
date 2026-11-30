import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timedelta

DB = "reminders.db"
VALID_REPEAT_TYPES = {"once", "hourly", "daily"}


def init_db():
    with sqlite3.connect(DB) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                remind_at TEXT NOT NULL,
                repeat_type TEXT NOT NULL DEFAULT 'once',
                enabled INTEGER NOT NULL DEFAULT 1
            )
            """
        )

        # Simple migration for older DBs that had `sent` but no repeat/enabled columns
        cols = [row[1] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()]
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

        conn.commit()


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
) -> str:
    """
    Add a reminder.
    - remind_at: 'YYYY-MM-DD HH:MM:SS' (local time)
    - delay_seconds: alternative to remind_at
    - repeat_type: once | hourly | daily
    """
    try:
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
                INSERT INTO reminders (title, message, remind_at, repeat_type, enabled)
                VALUES (?, ?, ?, ?, 1)
                """,
                (title, message, remind_at_str, repeat_type),
            )
            conn.commit()

        return (
            f"Reminder saved: [{repeat_type}] at {remind_at_str} | "
            f"{title} - {message}"
        )
    except ValueError:
        return "Error: remind_at must be in format YYYY-MM-DD HH:MM:SS"
    except Exception as e:
        return f"Error saving reminder: {e}"


def list_reminders() -> str:
    """List recent reminders."""
    try:
        with sqlite3.connect(DB) as conn:
            rows = conn.execute(
                """
                SELECT id, title, message, remind_at, repeat_type, enabled
                FROM reminders
                ORDER BY enabled DESC, remind_at ASC
                LIMIT 20
                """
            ).fetchall()

        if not rows:
            return "No reminders found."

        lines = []
        for rid, title, message, remind_at, repeat_type, enabled in rows:
            status = "active" if enabled else "inactive"
            lines.append(
                f"[{rid}] {remind_at} | {repeat_type} | {status} | {title}: {message}"
            )
        return "\n".join(lines)
    except Exception as e:
        return f"Error listing reminders: {e}"


def disable_reminder(reminder_id: int) -> str:
    """Disable a reminder by ID."""
    try:
        with sqlite3.connect(DB) as conn:
            cur = conn.execute(
                "UPDATE reminders SET enabled = 0 WHERE id = ?",
                (reminder_id,),
            )
            conn.commit()
            if cur.rowcount == 0:
                return f"No reminder found with id {reminder_id}."
        return f"Reminder {reminder_id} disabled."
    except Exception as e:
        return f"Error disabling reminder: {e}"


def _check_due_reminders():
    while True:
        try:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with sqlite3.connect(DB) as conn:
                rows = conn.execute(
                    """
                    SELECT id, title, message, remind_at, repeat_type
                    FROM reminders
                    WHERE enabled = 1 AND remind_at <= ?
                    ORDER BY remind_at ASC
                    """,
                    (now,),
                ).fetchall()

                for rid, title, message, remind_at, repeat_type in rows:
                    subprocess.run(["notify-send", title, message], check=False)
                    print(
                        f"\n  [reminder fired] {title}: {message}\nYou: ",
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
        except Exception as e:
            print(f"\n  [reminder checker error] {e}\nYou: ", end="", flush=True)

        time.sleep(10)


def start_reminder_checker():
    init_db()
    thread = threading.Thread(target=_check_due_reminders, daemon=True)
    thread.start()

if __name__ == "__main__":
    init_db()
    print("Reminder checker running. Press Ctrl+C to stop.")
    try:
        _check_due_reminders()
    except KeyboardInterrupt:
        print("\nReminder checker stopped.")