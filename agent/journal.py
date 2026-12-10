"""Журнал работы агента: пишем в data/logs/agent.log и в stderr сервера."""
import sys
from datetime import datetime
from pathlib import Path
from threading import Lock

LOGS = Path(__file__).resolve().parent.parent / "data" / "logs"
FILE = LOGS / "agent.log"
_lock = Lock()


def write(event: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} | {event}"
    with _lock:
        try:
            LOGS.mkdir(parents=True, exist_ok=True)
            with FILE.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
    print(line, file=sys.stderr, flush=True)


def tail(limit: int = 80) -> list[str]:
    with _lock:
        if not FILE.exists():
            return []
        try:
            lines = FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
    return lines[-limit:]
