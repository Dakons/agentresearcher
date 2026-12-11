"""Подсчёт метрик из журнала событий: data/metrics/log.jsonl -> data/metrics/summary.json.

Метрики считаются только из строк журнала, без обращений к сети и без случайности:
один и тот же лог всегда даёт один и тот же summary.json.
"""
import json
from datetime import datetime
from pathlib import Path

from agent import logger

BASE = Path(__file__).resolve().parent.parent
METRICS = BASE / "data" / "metrics"
SUMMARY = METRICS / "summary.json"

ERROR_TYPES = ("llm", "parser", "timeout", "empty_response")
RUN_EVENT = "старт прогона"
CARD_EVENT = "карточка"


def load_rows(path: Path | None = None) -> list[dict]:
    """Строки журнала; битые строки пропускаем, чтобы подсчёт не падал."""
    source = path or logger.LOG
    if not source.exists():
        return []
    try:
        lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _runs(rows: list[dict]) -> dict[str, dict]:
    """Прогоны по run_id с их строками-карточками. Порядок — как в журнале.

    Строки повторов (event="повтор") в агрегаты не попадают и новых прогонов не создают.
    """
    runs: dict[str, dict] = {}
    for row in rows:
        if row.get("event") not in (RUN_EVENT, CARD_EVENT):
            continue
        run_id = str(row.get("run_id") or "")
        run = runs.setdefault(run_id, {"run_id": run_id, "started": "", "cards": []})
        if row.get("event") == RUN_EVENT and not run["started"]:
            run["started"] = str(row.get("ts") or "")
        elif row.get("event") == CARD_EVENT:
            run["cards"].append(row)
    return runs


def _number(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _avg(values: list[int], empty: float | None = 0.0) -> int | float | None:
    if not values:
        return empty
    return round(sum(values) / len(values), 1)


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def compute(rows: list[dict], source: str = "") -> dict:
    """Считает 5 метрик плана из строк журнала (чистая функция, без записи файлов)."""
    runs = _runs(rows)
    card_rows = [row for row in rows if row.get("event") == CARD_EVENT]

    errors_by_type = {error_type: 0 for error_type in ERROR_TYPES}
    for row in card_rows:
        if str(row.get("status") or "") == "error":
            error_type = str(row.get("error_type") or "")
            if error_type not in errors_by_type:
                errors_by_type[error_type] = 0
            errors_by_type[error_type] += 1
    errors_total = sum(errors_by_type.values())

    per_run = []
    successful_runs = 0
    for run in runs.values():
        cards = run["cards"]
        failed = sum(1 for row in cards if str(row.get("status") or "") == "error")
        ok = len(cards) - failed
        durations = [ms for ms in (_number(row.get("duration_ms")) for row in cards
                                   if str(row.get("status") or "") != "error") if ms is not None]
        keep = sum(1 for row in cards if str(row.get("verdict") or "").lower() == "keep")
        drop = sum(1 for row in cards if str(row.get("verdict") or "").lower() == "drop")
        if cards and not failed:
            successful_runs += 1
        per_run.append({
            "run_id": run["run_id"],
            "started": run["started"],
            "cards": len(cards),
            "ok": ok,
            "errors": failed,
            "keep": keep,
            "drop": drop,
            "avg_duration_ms": _avg(durations, empty=None),
        })

    ok_durations = [
        ms for ms in (_number(row.get("duration_ms")) for row in card_rows
                      if str(row.get("status") or "") != "error") if ms is not None
    ]
    keep_total = sum(1 for row in card_rows if str(row.get("verdict") or "").lower() == "keep")
    drop_total = sum(1 for row in card_rows if str(row.get("verdict") or "").lower() == "drop")

    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": source or str(logger.LOG),
        "log_rows": len(rows),
        "runs_total": len(runs),
        "cards_total": len(card_rows),
        # 1. доля успешных прогонов (прогон успешен, если по всем его карточкам нет ошибок)
        "success_rate_pct": _pct(successful_runs, len(runs)),
        "successful_runs": successful_runs,
        # 2. ошибки по типам
        "errors_by_type": errors_by_type,
        "errors_total": errors_total,
        # 3. среднее время на карточку (по успешным карточкам)
        "avg_card_duration_ms": _avg(ok_durations),
        # 4. охват: сколько карточек за прогон
        "cards_per_run_avg": _avg([run["cards"] for run in per_run]),
        "cards_per_run": per_run,
        # 5. доля «берём в работу» среди карточек с решением
        "keep_share_pct": _pct(keep_total, keep_total + drop_total),
        "keep_total": keep_total,
        "drop_total": drop_total,
    }


def build_summary(path: Path | None = None) -> dict:
    """Пересчитывает summary.json из журнала и возвращает его содержимое."""
    summary = compute(load_rows(path), str(path or logger.LOG))
    target = path.parent / SUMMARY.name if path else SUMMARY
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    except OSError:
        pass
    return summary


def main() -> None:
    summary = build_summary()
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
