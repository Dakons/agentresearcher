"""Дашборд метрик агента (ДЗ 3): сводка, карточки по прогонам, ошибки, разбор сбоя.

Запуск: streamlit run dashboard.py
Данные — только из data/metrics/log.jsonl и data/metrics/summary.json (реальные строки журнала).
"""
import json
from pathlib import Path

import altair as alt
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

# Цели и границы метрик (спека §3): одни и те же числа используют плитки и блок «Вывод».
TARGET_SUCCESS_PCT = 90
TARGET_CARDS_OK_PCT = 95
TARGET_KEEP_RANGE = (15, 35)
TARGET_DURATION_S = 30
TARGET_ERRORS_SHARE_PCT = 10

# Кто разбирает ошибку: ретраится само или нужен человек (спека §4, правило 3 и §6)
HUMAN_TYPES = ("parser",)
AUTO_TYPES = ("llm", "timeout", "empty_response")


def who_fixes(error_type: str) -> str:
    """Пометка у ошибки: «требует человека» или «ретраится автоматически»."""
    if error_type in HUMAN_TYPES:
        return "требует человека"
    if error_type in AUTO_TYPES:
        return "ретраится автоматически"
    return "требует человека"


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
    """Сводка из summary.json; если файла нет, он стар, или в нём нет шестой метрики — считаем."""
    if SUMMARY.exists():
        try:
            summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
            if (isinstance(summary, dict) and "cards_per_run" in summary
                    and "cards_ok_pct" in summary):
                # публичный дашборд живёт без журнала: тогда верим сводке как есть
                if not LOG.exists() or SUMMARY.stat().st_mtime >= LOG.stat().st_mtime:
                    return summary
        except (OSError, ValueError):
            pass
    if not rows:
        return {}
    try:
        from agent import metrics  # считаем на месте, если сводки нет или она устарела
    except ImportError:
        return {}  # на публичном стенде рядом только summary.json
    fresh = metrics.compute(rows, str(LOG))
    fresh["_recomputed"] = True
    return fresh


def seconds(ms) -> str:
    if not isinstance(ms, (int, float)) or ms is None:
        return "—"
    return f"{ms / 1000:.1f} с"


def percent(value) -> str:
    """Значение метрики с единицей «%»; прочерк, если считать не из чего."""
    if not isinstance(value, (int, float)):
        return "—"
    return f"{value} %"


def pieces(value) -> str:
    """Значение метрики с единицей «шт»."""
    if not isinstance(value, (int, float)):
        return "—"
    return f"{value} шт"


def error_share(summary: dict) -> str:
    """Доля ошибок от всех карточек в процентах — для сравнения с границей ≤ 10 %."""
    total = summary.get("cards_total")
    errors = summary.get("errors_total")
    if not isinstance(total, int) or not isinstance(errors, int) or not total:
        return "—"
    return f"{round(100 * errors / total, 1)}"


def render_group(title: str, cards: list[dict]) -> None:
    """Группа метрик: заголовок и плитки. Все значения приходят из summary.json."""
    st.subheader(title)
    columns = st.columns(len(cards))
    for column, card in zip(columns, cards):
        column.metric(card["label"], card["value"], help=card.get("help", ""))
        if card.get("target"):
            column.caption(card["target"])


def target_line(now: str, target: str) -> str:
    """Строка сравнения «сейчас X · цель/граница Y» (спека §3)."""
    return f"сейчас {now} · {target}"


def repeated_failures(pairs: list[tuple[dict, str]]) -> list[dict]:
    """Карточки, падавшие с ошибкой в двух и более разных прогонах (group by card_id)."""
    runs: dict[str, set[str]] = {}
    errors: dict[str, int] = {}
    for row, _ in pairs:
        if str(row.get("status") or "") != "error":
            continue
        card_id = str(row.get("card_id") or "")
        if not card_id:
            continue
        runs.setdefault(card_id, set()).add(str(row.get("run_id") or ""))
        errors[card_id] = errors.get(card_id, 0) + 1
    repeats = [
        {"card_id": card_id, "runs": len(run_ids), "errors": errors[card_id]}
        for card_id, run_ids in runs.items() if len(run_ids) >= 2
    ]
    repeats.sort(key=lambda item: (-item["runs"], item["card_id"]))
    return repeats


def build_conclusion(summary: dict, repeats: list[dict]) -> dict:
    """Блок «Вывод» строго по 5 правилам спеки §4 — без LLM и без случайности."""
    success = summary.get("success_rate_pct")
    cards_ok = summary.get("cards_ok_pct")
    keep = summary.get("keep_share_pct")
    errors_total = summary.get("errors_total") or 0
    by_type = summary.get("errors_by_type") or {}
    keep_low, keep_high = TARGET_KEEP_RANGE

    deviations = []
    if isinstance(success, (int, float)) and success < TARGET_SUCCESS_PCT:
        deviations.append(f"успешность {success} % < цели {TARGET_SUCCESS_PCT} %")
    if isinstance(cards_ok, (int, float)) and cards_ok < TARGET_CARDS_OK_PCT:
        deviations.append(f"карточки без ошибки {cards_ok} % < цели {TARGET_CARDS_OK_PCT} %")
    if isinstance(keep, (int, float)) and not keep_low <= keep <= keep_high:
        deviations.append(f"«берём в работу» {keep} % вне вилки {keep_low}–{keep_high} %")

    # правило 1 — общий статус
    status = ("Процесс в норме" if not deviations
              else "Есть отклонения: " + "; ".join(deviations))
    lines = [{"rule": "Статус", "text": status}]

    # правило 2 — успешность отдельной строкой
    if isinstance(success, (int, float)) and success < TARGET_SUCCESS_PCT:
        gap = round(TARGET_SUCCESS_PCT - success, 1)
        lines.append({"rule": "Успешность", "text":
                      f"Успешность ниже нормы: {success} % при цели ≥ "
                      f"{TARGET_SUCCESS_PCT} % (отставание {gap} п.п.)"})

    # правило 3 — доминирующий тип ошибки
    dominant = ""
    if by_type and max(by_type.values()) > 0:
        dominant = max(by_type, key=lambda name: by_type[name])
    if dominant == "llm":
        lines.append({"rule": "Ошибки", "text":
                      f"{by_type['llm']} из {errors_total} ошибок — сбой вызова модели: "
                      "проверить ключ/лимиты (см. разбор ниже)"})
    elif dominant == "parser":
        lines.append({"rule": "Ошибки", "text":
                      f"{by_type['parser']} из {errors_total} ошибок — ошибки разбора "
                      "карточек: проверить файлы карточек"})
    elif dominant in ("timeout", "empty_response"):
        lines.append({"rule": "Ошибки", "text":
                      f"{by_type[dominant]} из {errors_total} ошибок — сеть/ответ модели: "
                      "повторить прогон"})
    elif not errors_total:
        lines.append({"rule": "Ошибки", "text": "Ошибок в журнале нет"})

    # правило 4 — повторяющийся сбой
    for repeat in repeats:
        lines.append({"rule": "Повтор", "text":
                      f"Повторяющийся сбой: карточка `{repeat['card_id']}` падала "
                      f"{repeat['runs']} раза в разных прогонах, требует человека"})

    # правило 5 — итоговое действие
    if not deviations and not repeats:
        action = "Вмешательство не требуется"
    elif by_type.get("parser") or repeats:
        action = "Требуется человек: разобрать конкретные карточки"
    elif any(by_type.get(name) for name in AUTO_TYPES):
        action = "Ретраится автоматически: прогнать заново / проверить ключ"
    else:
        action = "Вмешательство не требуется"
    lines.append({"rule": "Что делать", "text": action})
    return {"status": status, "lines": lines, "action": action}


def main() -> None:
    st.set_page_config(page_title="Метрики агента (ДЗ 3)", layout="wide")
    # длинные строки (JSON сбоя) переносим, а не обрезаем по ширине
    st.markdown(
        """<style>
        div[data-testid="stCode"] pre, div[data-testid="stCode"] code
        { white-space: pre-wrap !important; word-break: break-word; }
        </style>""",
        unsafe_allow_html=True,
    )
    st.title("Метрики агента")
    st.caption("Журнал событий → сводка → ошибки. Все числа считаются из реального лога.")

    pairs = load_log()
    rows = [row for row, _ in pairs]
    summary = load_summary(rows)
    if not summary:
        st.error(
            "Нет ни сводки, ни журнала: строить не из чего. Пересчитай сводку командой "
            "`python -m agent.metrics` (нужен data/metrics/log.jsonl)."
        )
        st.stop()
    repeats = repeated_failures(pairs)
    conclusion = build_conclusion(summary, repeats)
    if pairs:
        source_line = (f"Источник: {LOG} · строк в журнале: {len(rows)} · "
                       f"сводка от {summary.get('generated_at', '—')}")
    else:
        # публичный стенд: полный журнал наружу не выкладывается, показываем срез сводки
        source_line = (f"Источник: {SUMMARY.name} · сводка от "
                       f"{summary.get('generated_at', '—')} · полный журнал — в локальной версии")
    if summary.get("_recomputed"):
        source_line += " (пересчитана из журнала: summary.json был старше лога)"
    st.caption(source_line)

    # 1. Результат: доведённые до конца прогоны и доля товаров «в работу»
    keep_low, keep_high = TARGET_KEEP_RANGE
    render_group("1. Результат", [
        {
            "label": "Доля успешных прогонов",
            "value": percent(summary.get("success_rate_pct")),
            "help": "Прогон успешен, если ни одна его карточка не упала с ошибкой.",
            "target": target_line(percent(summary.get("success_rate_pct")),
                                  f"цель ≥ {TARGET_SUCCESS_PCT} %"),
        },
        {
            "label": "Доля «берём в работу»",
            "value": percent(summary.get("keep_share_pct")),
            "help": "Доля решений keep среди карточек, по которым есть решение.",
            "target": target_line(percent(summary.get("keep_share_pct")),
                                  f"граница {keep_low}–{keep_high} %"),
        },
    ])

    # 2. Качество: шестая метрика — доля карточек, обработанных без сбоя
    render_group("2. Качество", [
        {
            "label": "Доля карточек без ошибки",
            "value": percent(summary.get("cards_ok_pct")),
            "help": "100 × (карточек всего − ошибок) / карточек всего.",
            "target": target_line(percent(summary.get("cards_ok_pct")),
                                  f"цель ≥ {TARGET_CARDS_OK_PCT} %"),
        },
    ])

    # 3. Эффективность: время на карточку и охват за прогон
    render_group("3. Эффективность", [
        {
            "label": "Среднее время на карточку",
            "value": seconds(summary.get("avg_card_duration_ms")),
            "help": "Только по успешным карточкам.",
            "target": target_line(seconds(summary.get("avg_card_duration_ms")),
                                  f"граница ≤ {TARGET_DURATION_S} с"),
        },
        {
            "label": "Карточек за прогон (среднее)",
            "value": pieces(summary.get("cards_per_run_avg")),
            "help": "Охват: сколько карточек агент обрабатывает за один прогон.",
            "target": target_line(pieces(summary.get("cards_per_run_avg")),
                                  "цель — по факту доступных карточек"),
        },
    ])

    st.write("")
    st.write("**Карточек по прогонам**")
    runs = summary.get("cards_per_run") or []
    if runs:
        frame = pd.DataFrame([
            {
                "прогон": (run.get("started") or run.get("run_id") or "")[11:16]
                          or (run.get("run_id") or "без прогона")[-6:],
                "карточек": run.get("cards", 0),
                "без ошибки": run.get("ok", 0),
                "с ошибкой": run.get("errors", 0),
                "«берём в работу»": run.get("keep", 0),
            }
            for run in runs
        ])
        # стек «без ошибки» + «с ошибкой»: высота столбца равна числу карточек за прогон
        long_frame = frame.melt(
            id_vars=["прогон"],
            value_vars=["без ошибки", "с ошибкой"],
            var_name="исход",
            value_name="карточек в столбце",
        )
        runs_chart = alt.Chart(long_frame).mark_bar().encode(
            x=alt.X("прогон:N", title="начало прогона", sort=None),
            y=alt.Y("карточек в столбце:Q", title="карточек за прогон", stack="zero"),
            color=alt.Color(
                "исход:N",
                title="",
                scale=alt.Scale(domain=["без ошибки", "с ошибкой"],
                                range=["#2f855a", "#c53030"]),
            ),
            tooltip=["прогон:N", "исход:N", "карточек в столбце:Q"],
        )
        st.altair_chart(runs_chart)
        st.dataframe(frame, hide_index=True, width="stretch")
        st.caption("Высота столбца — сколько карточек обработано за прогон; "
                   "красная часть — те, что упали с ошибкой.")
    else:
        st.info("В журнале нет прогонов с карточками.")

    # 4. Ошибки: сколько всего и каких типов
    render_group("4. Ошибки", [
        {
            "label": "Ошибок всего",
            "value": pieces(summary.get("errors_total")),
            "help": "Все строки-карточки журнала со status=error.",
            "target": target_line(
                f"{pieces(summary.get('errors_total'))} "
                f"({error_share(summary)} % карточек)",
                f"граница ≤ {TARGET_ERRORS_SHARE_PCT} % карточек",
            ),
        },
    ])
    st.write("**Ошибки по типам**")
    error_counts = summary.get("errors_by_type") or {}
    if any(error_counts.values()):
        errors_frame = pd.DataFrame([
            {"тип ошибки": ERROR_NAMES.get(name, name), "ошибок": count,
             "кто разбирает": who_fixes(name)}
            for name, count in error_counts.items() if count
        ])
        errors_chart = alt.Chart(errors_frame).mark_bar().encode(
            y=alt.Y("тип ошибки:N", title="", sort="-x"),
            x=alt.X("ошибок:Q", title="сколько раз"),
            tooltip=["тип ошибки:N", "ошибок:Q", "кто разбирает:N"],
        )
        st.altair_chart(errors_chart)
        st.dataframe(errors_frame, hide_index=True, width="stretch")
    else:
        st.success("Ошибок в журнале нет.")

    # Плашка повторяющегося сбоя — только когда карточка падала в 2+ прогонах
    for repeat in repeats:
        st.error(
            f"Повторяющийся сбой: карточка `{repeat['card_id']}` падала "
            f"{repeat['runs']} раза в разных прогонах — требует человека."
        )

    # 5. Вывод — только по правилам спеки §4, без LLM
    st.write("**Вывод**")
    st.info(conclusion["status"])
    for line in conclusion["lines"]:
        # статус уже показан плашкой, итоговое действие — отдельной строкой ниже
        if line["rule"] in ("Статус", "Что делать"):
            continue
        st.write(f"- **{line['rule']}:** {line['text']}")
    st.write(f"**Что делать:** {conclusion['action']}")

    # 6. Разбор одного конкретного сбоя
    st.write("**Разбор конкретного сбоя**")
    if not pairs:
        st.info("Полного журнала рядом нет: разбор конкретных сбоев доступен в локальной "
                "версии дашборда, где лежит data/metrics/log.jsonl.")
        st.stop()
    failures = [(row, text) for row, text in pairs if str(row.get("status")) == "error"]
    if not failures:
        st.info("Сбоев нет — разбирать нечего.")
        return
    labels = [
        f"{row.get('ts', '')} · карточка {row.get('card_id') or '—'} · "
        f"{ERROR_NAMES.get(str(row.get('error_type')), row.get('error_type') or 'ошибка')}"
        f" · {who_fixes(str(row.get('error_type') or ''))}"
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
        st.write(f"**Кто разбирает:** {who_fixes(error_type)}")
        st.info(ERROR_HINTS.get(error_type, "Смотри строку журнала ниже."))
    with right:
        st.write("**Строка журнала как в файле:**")
        st.code(text, language="json")

    st.caption("Данные: data/metrics/log.jsonl и summary.json. "
               "Сводку пересчитывает `python -m agent.metrics` (или каждый прогон повесток).")


main()
