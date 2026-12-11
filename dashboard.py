"""Дашборд метрик агента (ДЗ 3): сводка, карточки по прогонам, ошибки, разбор сбоя.

Запуск: streamlit run dashboard.py
Данные — только из data/metrics/log.jsonl и data/metrics/summary.json (реальные строки журнала).
"""
import json
from pathlib import Path

import pandas as pd
import streamlit as st

BASE = Path(__file__).resolve().parent
LOG = BASE / "data" / "metrics" / "log.jsonl"
SUMMARY = BASE / "data" / "metrics" / "summary.json"

ERROR_NAMES = {
    "llm": "сбой вызова DeepSeek",
    "parser": "не разобралась карточка (битый JSON)",
    "timeout": "DeepSeek не ответил вовремя",
    "empty_response": "DeepSeek вернул пустой ответ",
}
ERROR_HINTS = {
    "llm": "Вызов модели не прошёл: проверь ключ в .env, лимиты и журнал data/logs/agent.log.",
    "parser": "Карточка или ответ модели не разобрались: посмотри сам файл карточки в data/cards.",
    "timeout": "Ответ не пришёл за 90 секунд: сеть или перегрузка DeepSeek, прогон стоит повторить.",
    "empty_response": "Модель вернула пустой ответ: обычно помогает повторный запуск карточки.",
}


def load_log() -> list[tuple[dict, str]]:
    """Строки журнала вместе с исходным текстом строки (для показа «как в файле»)."""
    if not LOG.exists():
        return []
    pairs = []
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            row = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            pairs.append((row, text))
    return pairs


def load_summary(rows: list[dict]) -> dict:
    """Сводка из summary.json; если файла нет — считаем из журнала на месте."""
    if SUMMARY.exists():
        try:
            summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
            if isinstance(summary, dict) and "cards_per_run" in summary:
                return summary
        except (OSError, ValueError):
            pass
    from agent import metrics  # считаем только если сводки нет

    return metrics.compute(rows, str(LOG))


def seconds(ms) -> str:
    if not isinstance(ms, (int, float)) or ms is None:
        return "—"
    return f"{ms / 1000:.1f} с"


def main() -> None:
    st.set_page_config(page_title="Метрики агента (ДЗ 3)", layout="wide")
    st.title("Метрики агента")
    st.caption("Журнал событий → сводка → ошибки. Все числа считаются из реального лога.")

    pairs = load_log()
    if not pairs:
        st.warning(
            "Журнал пуст. Прогони повестки (страница агента) или проверь путь: "
            f"{LOG}"
        )
        st.stop()

    rows = [row for row, _ in pairs]
    summary = load_summary(rows)
    st.caption(f"Источник: {LOG} · строк в журнале: {len(rows)} · "
               f"сводка от {summary.get('generated_at', '—')}")

    # 1. Сводка сверху
    columns = st.columns(5)
    columns[0].metric("Успешных прогонов", f"{summary.get('success_rate_pct', 0)} %",
                      help="Прогон считается успешным, если ни одна его карточка не упала с ошибкой.")
    columns[1].metric("Ошибок всего", summary.get("errors_total", 0),
                      help="Все строки-карточки со status=error.")
    columns[2].metric("Среднее время на карточку",
                      seconds(summary.get("avg_card_duration_ms")),
                      help="Только по успешным карточкам.")
    columns[3].metric("Карточек за прогон", summary.get("cards_per_run_avg", 0),
                      help="Охват: сколько карточек агент обрабатывает за один прогон.")
    columns[4].metric("Берём в работу", f"{summary.get('keep_share_pct', 0)} %",
                      help="Доля «берём в работу» среди карточек, по которым есть решение.")

    # 2. Карточки по прогонам
    st.subheader("Карточек по прогонам")
    runs = summary.get("cards_per_run") or []
    if runs:
        frame = pd.DataFrame([
            {
                "прогон": (run.get("started") or run.get("run_id") or "")[11:16]
                          or (run.get("run_id") or "без прогона")[-6:],
                "карточек": run.get("cards", 0),
                "из них с ошибкой": run.get("errors", 0),
                "«берём в работу»": run.get("keep", 0),
            }
            for run in runs
        ])
        st.bar_chart(frame.set_index("прогон")[["карточек", "из них с ошибкой"]])
        st.dataframe(frame, hide_index=True, width="stretch")
        st.caption("Ось X — время начала прогона. Видно, как менялось число карточек "
                   "и сколько из них падало.")
    else:
        st.info("В журнале нет прогонов с карточками.")

    # 3. Ошибки по типам
    st.subheader("Ошибки по типам")
    error_counts = summary.get("errors_by_type") or {}
    if any(error_counts.values()):
        errors_frame = pd.DataFrame([
            {"тип ошибки": ERROR_NAMES.get(name, name), "ошибок": count}
            for name, count in error_counts.items()
        ])
        st.bar_chart(errors_frame.set_index("тип ошибки"))
        st.dataframe(errors_frame, hide_index=True, width="stretch")
    else:
        st.success("Ошибок в журнале нет.")

    # 4. Разбор одного конкретного сбоя
    st.subheader("Разбор конкретного сбоя")
    failures = [(row, text) for row, text in pairs if str(row.get("status")) == "error"]
    if not failures:
        st.info("Сбоев нет — разбирать нечего.")
        return
    labels = [
        f"{row.get('ts', '')} · карточка {row.get('card_id') or '—'} · "
        f"{ERROR_NAMES.get(str(row.get('error_type')), row.get('error_type') or 'ошибка')}"
        for row, _ in failures
    ]
    chosen = st.selectbox("Какой сбой разобрать", range(len(failures)),
                          format_func=lambda index: labels[index],
                          index=len(failures) - 1)
    row, text = failures[chosen]
    error_type = str(row.get("error_type") or "")
    left, right = st.columns([2, 3])
    with left:
        st.write(f"**Что случилось:** {ERROR_NAMES.get(error_type, error_type or 'ошибка')}")
        st.write(f"**Карточка:** `{row.get('card_id') or '—'}`")
        st.write(f"**Прогон:** `{row.get('run_id') or '—'}`")
        st.write(f"**Время:** {row.get('ts') or '—'}")
        st.write(f"**Заняло:** {seconds(row.get('duration_ms'))}")
        st.info(ERROR_HINTS.get(error_type, "Смотри строку журнала ниже."))
    with right:
        st.write("**Строка журнала как в файле:**")
        st.code(text, language="json")

    st.caption("Данные: data/metrics/log.jsonl и summary.json. "
               "Сводку пересчитывает `python -m agent.metrics` (или каждый прогон повесток).")


main()
