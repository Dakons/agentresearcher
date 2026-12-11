"""Живой прогресс долгих операций: шаги пишутся сюда, страница их опрашивает."""
import threading
import time

_lock = threading.Lock()
_state = {
    "feature": "",
    "started": 0.0,
    "elapsed": 0.0,
    "total": 0,
    "events": [],
    "finished": False,
    "error": "",
}


def start(feature: str, total: int = 1) -> None:
    with _lock:
        _state.update(
            feature=feature,
            started=time.time(),
            elapsed=0.0,
            total=total,
            events=[],
            finished=False,
            error="",
        )


def event(text: str) -> None:
    with _lock:
        if not _state["started"]:
            return
        _state["events"].append({
            "t": round(time.time() - _state["started"], 1),
            "text": text,
        })
        _state["elapsed"] = round(time.time() - _state["started"], 1)


def finish(error: str = "") -> None:
    with _lock:
        _state["finished"] = True
        _state["error"] = error
        if _state["started"]:
            _state["elapsed"] = round(time.time() - _state["started"], 1)


def snapshot() -> dict:
    with _lock:
        elapsed = round(time.time() - _state["started"], 1) if _state["started"] else 0.0
        return {
            "feature": _state["feature"],
            "elapsed": elapsed,
            "total": _state["total"],
            "events": list(_state["events"][-14:]),
            "count": len(_state["events"]),
            "running": bool(_state["started"]) and not _state["finished"],
            "finished": _state["finished"],
            "error": _state["error"],
        }


def is_running() -> bool:
    """Идёт ли прямо сейчас долгая операция (прогон повесток, повтор карточки)."""
    with _lock:
        return bool(_state["started"]) and not _state["finished"]
