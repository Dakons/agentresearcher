"""Фича 3 — Вердикт: выбранная человеком группа повесток -> итоговый отчёт."""
import re
from datetime import datetime
from pathlib import Path

from agent import llm

BASE = Path(__file__).resolve().parent.parent
AGENDAS = BASE / "data" / "agendas"
VERDICTS = BASE / "data" / "verdicts"

SECTIONS = (
    "## Топ кандидатов",
    "## Кого брать и почему",
    "## Риски",
    "## Что досмотреть",
)


def list_agendas() -> list[dict]:
    items = []
    for path in sorted(AGENDAS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        tail = text.split("## 8. Вывод")[-1]
        items.append({
            "id": path.stem,
            "title": _title(text) or path.stem,
            "связь": _line(tail, "Связь:"),
            "сила": _line(tail, "Сила связи:"),
            "решение": _line(tail, "Решение:"),
        })
    return items


def build_verdict(ids: list[str]) -> tuple[str, Path]:
    chosen = [str(i).strip() for i in ids if str(i).strip()]
    if not chosen:
        raise ValueError("Выберите повестки для вердикта.")
    available = {item["id"]: item for item in list_agendas()}
    unknown = [i for i in chosen if i not in available]
    if unknown:
        raise ValueError("Нет таких повесток: " + ", ".join(unknown))
    skipped = [item for key, item in available.items() if key not in chosen]

    documents = []
    for agenda_id in chosen:
        text = (AGENDAS / f"{agenda_id}.md").read_text(encoding="utf-8")
        documents.append(f"===== ПОВЕСТКА {agenda_id} =====\n{text.strip()}")
    skipped_lines = [f"- {item['id']}: {item['title']}" for item in skipped]

    prompt = f"""Ты сводишь выбранные человеком повестки в один итоговый вывод.
Сводка строится ТОЛЬКО по отобранным повесткам ниже.

Отобрано повесток: {len(chosen)} ({', '.join(chosen)})

{chr(10).join(documents)}

Повестки, которые человек НЕ выбрал (их в сводке нет, но их надо упомянуть
в разделе «Что досмотреть» как непросмотренные):
{chr(10).join(skipped_lines) if skipped_lines else 'непросмотренных повесток нет'}

Собери отчёт по-русски, строго в этих разделах:

## Топ кандидатов
<ранжируй отобранные повестки от самой сильной западной повестки к самой слабой:
 id карточки, название, сила связи, решение keep/drop — по одной строке на кандидата>

## Кого брать и почему
<кого брать в разработку и почему: аргументы из повесток со ссылкой на id повестки
и, где уместно, на [S#] из неё; для отброшенных — почему не берём>

## Риски
<риски по отобранным кандидатам, из разделов «Риски и пробелы» повесток>

## Что досмотреть
<что проверить до окончательного решения; обязательно упомяни повестки, которые
не вошли в этот вердикт, — их стоит досмотреть отдельно>

Требования: ничего не выдумывать сверх повесток; отчёт компактный (не длиннее 450 слов);
верни только Markdown отчёта."""
    document = llm.call_deepseek(prompt, max_tokens=1600)
    if not all(section in document for section in SECTIONS):
        repair = f"""Приведи отчёт к формату, ничего не выдумывая, и верни только Markdown.
Обязательные разделы по порядку:
{chr(10).join(SECTIONS)}

Отчёт:
{document}"""
        document = llm.call_deepseek(repair, max_tokens=1600)
    if not all(section in document for section in SECTIONS):
        raise llm.LLMError("DeepSeek не собрал вердикт по структуре — повтори запуск.")

    header = (
        "# Вердикт по выбранным повесткам\n\n"
        f"**Дата:** {datetime.now():%d.%m.%Y %H:%M}\n"
        f"**Повесток в сводке:** {len(chosen)} — {', '.join(chosen)}\n"
        f"**Не вошли в сводку:** {', '.join(item['id'] for item in skipped) or 'нет'}\n\n"
    )
    VERDICTS.mkdir(parents=True, exist_ok=True)
    path = VERDICTS / "report.md"
    path.write_text(header + document.strip() + "\n", encoding="utf-8")
    return document, path


def _title(text: str) -> str:
    match = re.search(r"^# Повестка:\s*(.+)$", text, re.M)
    return match.group(1).strip() if match else ""


def _line(tail: str, label: str) -> str:
    match = re.search(rf"^{re.escape(label)}\s*(.+)$", tail, re.M)
    return match.group(1).strip() if match else ""
