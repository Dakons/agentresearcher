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
    numbered = {index: agenda_id for index, agenda_id in enumerate(chosen, start=1)}
    titles = {agenda_id: available[agenda_id]["title"] for agenda_id in chosen}
    for index, agenda_id in numbered.items():
        titles.setdefault(agenda_id, available[agenda_id]["title"])

    documents = []
    fresh_lines = []
    progress.start("Вердикт", len(chosen))
    for agenda_id in chosen:
        progress.event(f"{agenda_id}: читаю повестку")
        text = (AGENDAS / f"{agenda_id}.md").read_text(encoding="utf-8")
        documents.append(f"===== ПОВЕСТКА {agenda_id} =====\n{text.strip()}")
        progress.event(f"{agenda_id}: свежая проверка в интернете")
        fresh_lines.extend(_fresh_check(agenda_id, cards.get(agenda_id), text))
    number_by_id = {agenda_id: index for index, agenda_id in numbered.items()}
    skipped_lines = [
        f"- «{item['title']}» (повестка {len(numbered) + position})"
        for position, item in enumerate(skipped, start=1)
    ]
    progress.event("свожу повестки в отчёт")

    product_list = "\n".join(
        f"Товар {index}: «{available[agenda_id]['title']}» (связь: {available[agenda_id]['связь']}, "
        f"сила: {available[agenda_id]['сила']}, решение: {available[agenda_id]['решение']})"
        for index, agenda_id in numbered.items()
    )

    prompt = f"""Ты сводишь выбранные человеком повестки в один итоговый вывод.
Сводка строится по отобранным повесткам и по собственной свежей проверке ниже.

Отобрано повесток: {len(chosen)}
Товары для сводки (метки [[card:N]] ставятся только по этим номерам):
{product_list}

{chr(10).join(documents)}

СВЕЖАЯ ПРОВЕРКА — агент сам сходил в интернет и поискал сегодняшний западный фон
по каждой отобранной карточке (поиск, независимый от повесток):
{chr(10).join(fresh_lines) if fresh_lines else 'свежих публикаций не нашлось'}

Повестки, которые человек НЕ выбрал (их в сводке нет, но их надо упомянуть
в разделе «Что досмотреть» как непросмотренные):
{chr(10).join(skipped_lines) if skipped_lines else 'непросмотренных повесток нет'}

Собери отчёт по-русски, строго в этих разделах:

## Топ кандидатов
<явный рейтинг, каждая строка начинается с номера места:
 «Топ-1: «Название товара» — связь: средняя, keep — почему здесь: …»
 «Топ-2: «Название товара» — …»
 В топ только те, кого реально стоит брать. Сразу после строки поставь метку [[card:N]]>

## Кого брать и почему
<человеческим языком: почему именно эти товары, что подтвердила свежая проверка.
 Источники называй словами: «по данным TechRadar от 09.12.2026», «в материале CNN»,
 а не пометками вида [S1]. Товары называй по названию, а не по номеру>

## Риски
<риски по каждому товару из топа, нормальными словами;
 если свежая проверка ничего не нашла — это тоже риск, скажи об этом>

## Что досмотреть
<что проверить до окончательного решения. Отдельным блоком — отсев: по каждому товару,
 который не вошёл в топ, «Не берём: «Название товара» — потому что …»; сюда же попадают
 невыбранные повестки. У каждого такого товара поставь метку [[card:N]], если он есть
 в списке товаров выше>

Требования: ничего не выдумывать сверх повесток и свежей проверки; отчёт компактный (до 600 слов);
ЗАПРЕЩЕНО: числовые id карточек (вроде 4401104867), пометки вида [S1], [S6], любые номера
вместо названий товаров. Метка [[card:N]] ставится ровно один раз на товар, сразу после
строки или абзаца о нём;
верни только Markdown отчёта."""
    document = llm.call_deepseek(prompt, max_tokens=2000)
    document = _clean_language(document, available)
    if not all(section in document for section in SECTIONS) or "Топ-1" not in document:
        repair = f"""Перепиши отчёт человеческим языком, ничего не выдумывая, и верни только Markdown.
Обязательные разделы по порядку:
{chr(10).join(SECTIONS)}
В «Топ кандидатов» нужны строки «Топ-1: «Название товара» — …», «Топ-2: …».
Запрещены числовые id товаров и пометки вида [S1]. Метки [[card:N]] сохрани (по одной на товар).

Отчёт:
{document}"""
        document = llm.call_deepseek(repair, max_tokens=2000)
        document = _clean_language(document, available)
    if not all(section in document for section in SECTIONS):
        raise llm.LLMError("DeepSeek не собрал вердикт по структуре — повтори запуск.")
    document = _index_marks_to_ids(document, numbered)
    document = _place_cards(document, {**available, **{i["id"]: i for i in skipped}})

    header = (
        "# Вердикт по выбранным повесткам\n\n"
        f"**Дата:** {datetime.now():%d.%m.%Y %H:%M}\n"
        f"**Повесток в сводке:** {len(chosen)} — "
        + ", ".join(f"«{available[i]['title']}»" for i in chosen) + "\n"
        f"**Не вошли в сводку:** "
        + (", ".join(f"«{item['title']}»" for item in skipped) or "нет") + "\n\n"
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
SOURCE_MARK = re.compile(r"\[\s*S\d+(?:\s*[–—-]\s*S\d+)?\s*\]")


def _clean_language(document: str, items: dict) -> str:
    """Убирает из текста числовые id и пометки [S1] — вердикт пишется словами."""
    text = SOURCE_MARK.sub("", document)
    text = ID_IN_TEXT.sub(lambda match: f"«{items[match.group(1)]['title']}»"
                          if match.group(1) in items else "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return re.sub(r" +([.,;:])", r"\1", text)


def _index_marks_to_ids(document: str, numbered: dict) -> str:
    """[[card:1]] -> [[card:<listing_id>]] (номер товара живёт только в промпте)."""
    def replace(match: re.Match) -> str:
        agenda_id = numbered.get(int(match.group(1)))
        return f"[[card:{agenda_id}]]" if agenda_id else ""

    return re.sub(r"\[\[card:(\d+)\]\]", replace, document)


def _alias(title: str) -> str:
    words = [word for word in re.findall(r"[\wА-Яа-яЁё-]+", title) if len(word) > 3]
    return " ".join(words[:3]).lower()


def _place_cards(document: str, items: dict) -> str:
    """Каждая упомянутая карточка получает метку [[card:ID]] прямо у своего абзаца.

    Ненайденные (не упомянутые моделью) метки уходят в конец «Что досмотреть», а не в топ.
    """
    out: list[str] = []
    placed: set[str] = set()
    aliases = {card_id: _alias(str(info.get("title") or "")) for card_id, info in items.items()}
    for line in document.split("\n"):
        out.append(line)
        placed.update(CARD_MARK.findall(line))
        if not line.strip() or CARD_MARK.search(line):
            continue
        for card_id in ID_IN_TEXT.findall(line):
            if card_id in items and card_id not in placed:
                out.append(f"[[card:{card_id}]]")
                placed.add(card_id)
        lowered = line.lower()
        for card_id, alias in aliases.items():
            if card_id in placed or len(alias) < 6:
                continue
            words = [word for word in alias.split() if word]
            if words and all(word in lowered for word in words):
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
