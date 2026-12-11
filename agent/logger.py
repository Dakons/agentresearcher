"""Журнал событий для метрик: одна JSON-строка на событие в data/metrics/log.jsonl."""
import json
from datetime import datetime
from pathlib import Path
from threading import Lock

BASE = Path(__file__).resolve().parent.parent
METRICS = BASE / "data" / "metrics"
LOG = METRICS / "log.jsonl"

FIELDS = ("ts", "event", "run_id", "card_id", "verdict", "duration_ms", "status", "error_type")
ERROR_TYPES = ("llm", "parser", "timeout", "empty_response")

_lock = Lock()
_run_id = ""
_seen: set[tuple[str, str]] | None = None


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _rows() -> list[dict]:
    """Все строки журнала; битые строки пропускаем."""
    if not LOG.exists():
        return []
    try:
        lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _write(event: str, run_id: str = "", card_id: str = "", verdict: str = "",
           duration_ms: int | None = None, status: str = "",
           error_type: str = "") -> None:
    """Дописывает одну JSON-строку. Любая проблема с файлом не должна ломать прогон."""
    row = {
        "ts": _now(),
        "event": event,
        "run_id": run_id,
        "card_id": card_id,
        "verdict": verdict,
        "duration_ms": duration_ms,
        "status": status,
        "error_type": error_type,
    }
    line = json.dumps(row, ensure_ascii=False) + "\n"
    with _lock:
        try:
            METRICS.mkdir(parents=True, exist_ok=True)
            with LOG.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            pass


def _load_seen() -> set[tuple[str, str]]:
    """Уже записанные пары (прогон, карточка) — чтобы повтор не дублировал строки."""
    global _seen
    if _seen is None:
        _seen = {
            (str(row.get("run_id") or ""), str(row.get("card_id") or ""))
            for row in _rows() if row.get("event") == "карточка"
        }
    return _seen


def start_run() -> str:
    """Начало прогона: событие «старт прогона» и метка прогона для строк карточек."""
    global _run_id
    base = datetime.now().strftime("%Y%m%dT%H%M%S")
    taken = {str(row.get("run_id") or "") for row in _rows()}
    run_id, number = base, 1
    while run_id in taken:
        number += 1
        run_id = f"{base}-{number}"
    _run_id = run_id
    _write("старт прогона", run_id=run_id, status="started")
    return run_id


def card_event(card_id: str, verdict: str = "", duration_ms: int | None = None,
               status: str = "ok", error_type: str = "", run_id: str = "") -> bool:
    """Одна карточка = одна строка за прогон. Возвращает False, если строка уже была."""
    run_id = run_id or _run_id
    key = (run_id, str(card_id))
    with _lock:
        if key in _load_seen():
            return False
        _load_seen().add(key)
    _write("карточка", run_id=run_id, card_id=str(card_id), verdict=verdict,
           duration_ms=duration_ms, status=status, error_type=error_type)
    return True


def error_event(card_id: str, exc: BaseException, duration_ms: int | None = None,
                verdict: str = "", run_id: str = "") -> bool:
    """Ошибка по карточке: строка с status=error и типом из llm|parser|timeout|empty_response."""
    return card_event(card_id, verdict=verdict, duration_ms=duration_ms,
                      status="error", error_type=classify(exc), run_id=run_id)


def repeat_run_id(card_id: str) -> str:
    """Метка повтора: <базовый>-retry, где база — последний прогон с ошибкой по этой карточке."""
    card_id = str(card_id)
    rows = _rows()
    base = ""
    for row in rows:
        if str(row.get("card_id") or "") != card_id:
            continue
        if row.get("event") == "карточка" and str(row.get("status") or "") == "error":
            base = str(row.get("run_id") or "")
    if not base:
        # ошибки не было — берём последний прогон, а если журнала нет, текущее время
        runs = [str(row.get("run_id") or "") for row in rows if row.get("event") == "старт прогона"]
        base = runs[-1] if runs else datetime.now().strftime("%Y%m%dT%H%M%S")
    return f"{base}-retry"


def repeat_event(card_id: str, verdict: str = "", duration_ms: int | None = None,
                 status: str = "ok", error_type: str = "", run_id: str = "") -> None:
    """Повтор одной карточки: отдельное событие «повтор», в метрики не попадает и не дедуплицируется."""
    _write("повтор", run_id=run_id or repeat_run_id(card_id), card_id=str(card_id),
           verdict=verdict, duration_ms=duration_ms, status=status, error_type=error_type)


def classify(exc: BaseException) -> str:
    """Тип ошибки по исключению — только из списка llm|parser|timeout|empty_response."""
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if "timeout" in name or "timeout" in text or "не ответил за" in text or "timed out" in text:
        return "timeout"
    if "пустой ответ" in text or "empty response" in text:
        return "empty_response"
    if "parseerror" in name or isinstance(exc, (json.JSONDecodeError, ValueError, KeyError,
                                                TypeError, IndexError)):
        return "parser"
    return "llm"
