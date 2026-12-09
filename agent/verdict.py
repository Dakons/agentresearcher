"""Фича 3 — Вердикт: выбранная человеком группа повесток -> итоговый отчёт."""
import json
import re
from datetime import datetime
from pathlib import Path

from agent import llm, progress
from agent import agenda as agenda_feature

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
    return [
        {key: item[key] for key in ("id", "title", "связь", "сила", "решение")}
        for item in agenda_feature.list_view()
    ]


def build_verdict(ids: list[str]) -> tuple[str, Path]:
    chosen = [str(i).strip() for i in ids if str(i).strip()]
    if not chosen:
        raise ValueError("Выберите повестки для вердикта.")
    available = {item["id"]: item for item in list_agendas()}
    unknown = [i for i in chosen if i not in available]
    if unknown:
        raise ValueError("Нет таких повесток: " + ", ".join(unknown))
    skipped = [item for key, item in available.items() if key not in chosen]
    cards = _card_index()

    documents = []
    fresh_lines = []
    progress.start("Вердикт", len(chosen))
    for agenda_id in chosen:
        progress.event(f"{agenda_id}: читаю повестку")
        text = (AGENDAS / f"{agenda_id}.md").read_text(encoding="utf-8")
        documents.append(f"===== ПОВЕСТКА {agenda_id} =====\n{text.strip()}")
        progress.event(f"{agenda_id}: свежая проверка в интернете")
        fresh_lines.extend(_fresh_check(agenda_id, cards.get(agenda_id), text))
    skipped_lines = [f"- {item['id']}: {item['title']}" for item in skipped]
    progress.event("свожу повестки в отчёт")

    prompt = f"""Ты сводишь выбранные человеком повестки в один итоговый вывод.
Сводка строится по отобранным повесткам и по собственной свежей проверке ниже.

Отобрано повесток: {len(chosen)} ({', '.join(chosen)})

{chr(10).join(documents)}

СВЕЖАЯ ПРОВЕРКА — агент сам сходил в интернет и поискал сегодняшний западный фон
по каждой отобранной карточке (поиск, независимый от повесток):
{chr(10).join(fresh_lines) if fresh_lines else 'свежих публикаций не нашлось'}

Повестки, которые человек НЕ выбрал (их в сводке нет, но их надо упомянуть
в разделе «Что досмотреть» как непросмотренные):
{chr(10).join(skipped_lines) if skipped_lines else 'непросмотренных повесток нет'}

Собери отчёт по-русски, строго в этих разделах:

## Топ кандидатов
<по одной строке на отобранную повестку, от самой сильной к самой слабой:
 id карточки, название, сила связи, решение keep/drop, и одна короткая фраза
 «почему в топе» или «почему не в топе» — так, чтобы было видно, чем кандидаты отличаются.
 В каждой строке сразу после упоминания карточки поставь метку [[card:ID]]>

## Кого брать и почему
<кого брать в разработку и почему: аргументы из повесток со ссылкой на id повестки
 и, где уместно, на [S#] из неё; свежая проверка — это дополнительный аргумент за или против
 (укажи СМИ и дату); для отброшенных — почему не берём>

## Риски
<риски по отобранным кандидатам, из разделов «Риски и пробелы» повесток;
 если свежая проверка ничего не нашла — это тоже риск, скажи об этом>

## Что досмотреть
<что проверить до окончательного решения; обязательно упомяни повестки, которые
 не вошли в этот вердикт, — их стоит досмотреть отдельно; у каждой такой повестки
 поставь её метку [[card:ID]]>

Требования: ничего не выдумывать сверх повесток и свежей проверки; отчёт компактный (до 600 слов);
метка [[card:ID]] ставится ровно один раз на карточку, сразу после абзаца или строки,
где о ней речь; в тексте не должно быть других квадратных меток;
верни только Markdown отчёта."""
    document = llm.call_deepseek(prompt, max_tokens=2000)
    if not all(section in document for section in SECTIONS):
        repair = f"""Приведи отчёт к формату, ничего не выдумывая, и верни только Markdown.
Обязательные разделы по порядку:
{chr(10).join(SECTIONS)}
Метки [[card:ID]] сохрани: по одной на карточку, сразу после строки или абзаца о ней.

Отчёт:
{document}"""
        document = llm.call_deepseek(repair, max_tokens=2000)
    if not all(section in document for section in SECTIONS):
        raise llm.LLMError("DeepSeek не собрал вердикт по структуре — повтори запуск.")
    document = _place_cards(document, {**available, **{i["id"]: i for i in skipped}})

    header = (
        "# Вердикт по выбранным повесткам\n\n"
        f"**Дата:** {datetime.now():%d.%m.%Y %H:%M}\n"
        f"**Повесток в сводке:** {len(chosen)} — {', '.join(chosen)}\n"
        f"**Не вошли в сводку:** {', '.join(item['id'] for item in skipped) or 'нет'}\n\n"
    )
    VERDICTS.mkdir(parents=True, exist_ok=True)
    path = VERDICTS / "report.md"
    plain = CARD_MARK.sub("", document)
    path.write_text(header + re.sub(r"[ \t]+\n", "\n", plain).strip() + "\n", encoding="utf-8")
    progress.event(f"отчёт записан: {path.name}")
    progress.finish()
    return document, path


CARD_MARK = re.compile(r"\[\[card:(\d+)\]\]")
ID_IN_TEXT = re.compile(r"\b(\d{6,})\b")


def _place_cards(document: str, items: dict) -> str:
    """Каждая упомянутая карточка получает метку [[card:ID]] прямо у своего абзаца.

    Ненайденные (не упомянутые моделью) метки уходят в конец «Что досмотреть», а не в топ.
    """
    out: list[str] = []
    placed: set[str] = set()
    for line in document.split("\n"):
        out.append(line)
        placed.update(CARD_MARK.findall(line))
        if not line.strip() or CARD_MARK.search(line):
            continue
        for card_id in ID_IN_TEXT.findall(line):
            if card_id in items and card_id not in placed:
                out.append(f"[[card:{card_id}]]")
                placed.add(card_id)
    text = "\n".join(out)
    missing = [card_id for card_id in items if card_id not in placed]
    if missing:
        marks = "\n".join(f"[[card:{card_id}]]" for card_id in missing)
        if "## Что досмотреть" in text:
            before, after = text.split("## Что досмотреть", 1)
            text = (before + "## Что досмотреть" + after.rstrip() + "\n\n"
                    + "Досмотреть отдельно (в сводку не вошли):\n" + marks)
        else:
            text += "\n\n" + marks
    return text


def _card_index() -> dict:
    cards = {}
    for path in agenda_feature.list_cards():
        card = json.loads(path.read_text(encoding="utf-8-sig"))
        cards[str(card.get("listing_id") or "")] = card
    return cards


def _fresh_check(agenda_id: str, card: dict | None, agenda_text: str) -> list[str]:
    """Собственный поиск вердикта: что нового по карточке прямо сейчас."""
    if not card:
        return [f"- {agenda_id}: карточки нет в data/cards, свежую проверку сделать нечем"]
    status: dict = {"ok": False, "errors": []}
    try:
        progress.event(f"{agenda_id}: строю запросы для проверки")
        step1 = agenda_feature._step1(agenda_feature._card_brief(card), card.get("title", ""))
        progress.event(f"{agenda_id}: запросов {len(step1.get('запросы_en') or [])}, ищу публикации")
        items = agenda_feature._fetch_news(step1.get("запросы_en") or [], status, agenda_id)
        progress.event(f"{agenda_id}: свежих публикаций {len(items)}")
    except llm.LLMError as exc:
        return [f"- {agenda_id}: свежая проверка не удалась — {exc}"]
    if not items:
        reason = "; ".join(status["errors"][:2]) if status["errors"] else "новостей в окне нет"
        return [f"- {agenda_id}: свежих публикаций не нашлось ({reason})"]

    known = set(_norm(title) for title in re.findall(r"\]\s*(.+?)\s*—\s*[^—]+,\s*\d{2}\.\d{2}\.\d{4}",
                                                      agenda_text))
    fresh = [item for item in items if _norm(item["title"]) not in known][:3]
    if not fresh:
        return [f"- {agenda_id}: новых публикаций сверх повестки нет"]
    return [
        f"- {agenda_id}: {item['date']:%d.%m.%Y} — {item['title']} — {item['source']} — {item['link']}"
        for item in fresh
    ]


def _norm(title: str) -> str:
    return re.sub(r"\W+", "", str(title).lower())
