"""Фича 2 — Повестка: карточка -> ресерч западных новостей -> документ-повестка."""
import json
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import unquote

import requests

from agent import llm, logger, metrics, progress

BASE = Path(__file__).resolve().parent.parent
CARDS = BASE / "data" / "cards"
AGENDAS = BASE / "data" / "agendas"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
GOOGLE_RSS = "https://news.google.com/rss/search"
BING_RSS = "https://www.bing.com/news/search"
WINDOW_DAYS = 90
FALLBACK_WINDOW_DAYS = 365
MAX_CANDIDATES = 40
MAX_SELECTED = 8

SECTIONS = (
    "## 1. Карточка и суть товара",
    "## 2. Что искали и что нашли",
    "## 3. Отобранные новости",
    "## 4. Факты новостного фона",
    "## 5. Почему это будут покупать",
    "## 6. Почему это НЕ будут покупать",
    "## 7. Риски и пробелы",
    "## 8. Источники",
    "## 9. Вывод",
)

IP_BAN = (
    "Авторское право, лицензии, патенты, товарные знаки, IP, DMCA и права правообладателей "
    "НЕ рассматривай и НЕ упоминай вообще: это не учитывается в решении."
)


# ------------------------------------------------------------------ entrypoints
def list_cards() -> list[Path]:
    CARDS.mkdir(parents=True, exist_ok=True)
    return sorted(CARDS.glob("*.json"))


def cards_without_agenda() -> list[Path]:
    """Карточки в работе, по которым повестки ещё нет."""
    missing = []
    for path in list_cards():
        card_id = path.stem
        try:
            card_id = str(json.loads(path.read_text(encoding="utf-8-sig")).get("listing_id")
                          or path.stem)
        except (OSError, ValueError):
            pass
        if not (AGENDAS / f"{card_id}.md").exists() and not (AGENDAS / f"{path.stem}.md").exists():
            missing.append(path)
    return missing


def _run_paths(paths: list[Path]) -> list[dict]:
    """Один прогон по списку карточек: старт прогона, параллельная обработка, сводка метрик."""
    run_id = logger.start_run()
    progress.start("Повестки", len(paths))
    progress.event(f"карточек в работе: {len(paths)}")
    with ThreadPoolExecutor(max_workers=4) as pool:
        try:
            results = list(pool.map(lambda path: _generate_one(path, run_id), paths))
        except Exception as exc:
            progress.finish(str(exc))
            raise
    progress.event(f"готово повесток: {len(results)}")
    progress.finish()
    return results


def _with_summary(action) -> list[dict]:
    try:
        return action()
    finally:
        # метрики пересчитываем и при успехе, и при сбое: ошибки тоже попадают в сводку
        try:
            metrics.build_summary()
        except Exception:
            pass


def generate_all(only_pending: bool = False) -> list[dict]:
    """Прогон по всем карточкам или только по тем, у которых повестки ещё нет."""
    def action() -> list[dict]:
        paths = cards_without_agenda() if only_pending else list_cards()
        if not paths:
            raise ValueError(
                "Неразобранных карточек нет: по всем карточкам в работе повестка уже есть."
                if only_pending else "В data/cards нет карточек: положите их и повторите."
            )
        return _run_paths(paths)

    return _with_summary(action)


def generate_selected(ids: list[str] | None = None) -> list[dict]:
    """Перегенерировать повестки: только выбранные карточки или все, у кого повестка есть."""
    def action() -> list[dict]:
        wanted = {str(card_id) for card_id in (ids or []) if str(card_id).strip()}
        paths = []
        for path in list_cards():
            card_id = path.stem
            try:
                card_id = str(json.loads(path.read_text(encoding="utf-8-sig")).get("listing_id")
                              or path.stem)
            except (OSError, ValueError):
                pass
            if wanted:
                if card_id in wanted or path.stem in wanted:
                    paths.append(path)
            elif (AGENDAS / f"{card_id}.md").exists() or (AGENDAS / f"{path.stem}.md").exists():
                paths.append(path)
        if not paths:
            raise ValueError(
                "Перегенерировать нечего: выберите карточки галочками — или соберите повестки, "
                "если их ещё нет." if wanted else
                "Повесток ещё нет: сначала соберите их по неразобранным карточкам."
            )
        return _run_paths(paths)

    return _with_summary(action)


def _generate_one(path: Path, run_id: str = "") -> dict:
    started = time.monotonic()
    listing_id = path.stem
    try:
        card = json.loads(path.read_text(encoding="utf-8-sig"))
        listing_id = str(card.get("listing_id") or path.stem)
        document, summary = generate_agenda(card, listing_id)
        AGENDAS.mkdir(parents=True, exist_ok=True)
        out = AGENDAS / f"{summary['listing_id']}.md"
        out.write_text(document, encoding="utf-8")
    except Exception as exc:
        logger.error_event(listing_id, exc, _ms(started), run_id=run_id)
        raise
    logger.card_event(listing_id, summary["решение"], _ms(started), "ok", run_id=run_id)
    progress.event(f"{listing_id}: повестка записана")
    return {**summary, "file": out.name}


def _card_path(card_id: str) -> Path | None:
    """Файл карточки по listing_id или по имени файла."""
    card_id = str(card_id or "").strip()
    if not card_id:
        return None
    for path in list_cards():
        if path.stem == card_id:
            return path
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if str(data.get("listing_id") or "") == card_id:
            return path
    return None


def repeat_one(card_id: str) -> dict:
    """Повтор одной карточки: перегенерировать повестку и записать событие «повтор».

    Строка повтора живёт отдельно от строк-карточек прогона, поэтому метрики не меняет.
    """
    path = _card_path(card_id)
    if path is None:
        raise ValueError(f"Карточка {str(card_id or '').strip() or '(пусто)'} не найдена в data/cards.")
    started = time.monotonic()
    listing_id = path.stem
    run_id = ""
    progress.start("Повтор", 1)
    try:
        card = json.loads(path.read_text(encoding="utf-8-sig"))
        listing_id = str(card.get("listing_id") or path.stem)
        run_id = logger.repeat_run_id(listing_id)
        progress.event(f"{listing_id}: повторяю карточку")
        document, summary = generate_agenda(card, listing_id)
        AGENDAS.mkdir(parents=True, exist_ok=True)
        out = AGENDAS / f"{summary['listing_id']}.md"
        out.write_text(document, encoding="utf-8")
    except Exception as exc:
        logger.repeat_event(listing_id, "", _ms(started), status="error",
                            error_type=logger.classify(exc), run_id=run_id)
        progress.finish(str(exc))
        raise
    logger.repeat_event(listing_id, summary["решение"], _ms(started), "ok", run_id=run_id)
    progress.finish()
    return {**summary, "file": out.name, "run_id": run_id}


def list_view() -> list[dict]:
    """Повестки с карточками товара для показа на странице."""
    cards = {}
    for path in list_cards():
        card = json.loads(path.read_text(encoding="utf-8-sig"))
        cards[str(card.get("listing_id") or "")] = card
    items = []
    for path in sorted(AGENDAS.glob("*.md")):
        document = path.read_text(encoding="utf-8")
        tail = document.split("## 9. Вывод")[-1]
        card = cards.get(path.stem)
        items.append({
            "id": path.stem,
            "title": (card or {}).get("title") or _doc_title(document) or path.stem,
            "связь": _tail_line(tail, "Связь:"),
            "сила": _tail_line(tail, "Сила связи:"),
            "решение": _tail_line(tail, "Решение:"),
            "card": _card_view(card),
            "document": document,
        })
    return items


def _card_view(card: dict | None) -> dict | None:
    if not card:
        return None
    attributes = card.get("attributes_json") or {}
    photos = card.get("photos_json") or []
    photo = next((p.get("url_fullxfull") for p in photos if p.get("url_fullxfull")), None)
    return {
        "listing_id": card.get("listing_id"),
        "title": card.get("title"),
        "source_url": card.get("source_url"),
        "photo": photo,
        "photo_alt": photos[0].get("alt_text") if photos else None,
        "price_minor": card.get("price_minor"),
        "currency": card.get("currency"),
        "currency_exponent": card.get("currency_exponent"),
        "rating": card.get("listing_rating"),
        "reviews": card.get("listing_review_count"),
        "shop": card.get("seller_id"),
        "materials": attributes.get("materials") or [],
        "tags": (attributes.get("tags") or [])[:8],
        "favourites": attributes.get("favourites"),
    }


def _doc_title(document: str) -> str:
    match = re.search(r"^# Повестка:\s*(.+)$", document, re.M)
    return match.group(1).strip() if match else ""


def _tail_line(tail: str, label: str) -> str:
    match = re.search(rf"^{re.escape(label)}\s*(.+)$", tail, re.M)
    return match.group(1).strip() if match else ""


def generate_agenda(card: dict, tag: str = "") -> tuple[str, dict]:
    listing_id = str(card.get("listing_id") or "").strip()
    title = str(card.get("title") or "").strip()
    if not listing_id or not title:
        raise ValueError("Карточка без listing_id или title — повестку не построить.")
    tag = tag or listing_id

    brief = _card_brief(card, with_price=False)
    progress.event(f"{tag}: разбираю карточку и сущности")
    step1 = _step1(brief, title)
    progress.event(f"{tag}: запросов {len(step1.get('запросы_en') or [])}, ищу западные новости")
    channel = {"ok": False, "errors": []}
    candidates = _fetch_news(step1.get("запросы_en") or [], channel, tag)
    if not channel["ok"]:
        progress.event(f"{tag}: канал не ответил, повторяю запрос")
        time.sleep(5)
        channel = {"ok": False, "errors": []}
        candidates = _fetch_news(step1.get("запросы_en") or [], channel, tag)
    if not channel["ok"]:
        raise llm.LLMError(
            "Новостной канал недоступен: " + "; ".join(channel["errors"][:4])
            + ". Повтори запуск через несколько минут."
        )
    progress.event(f"{tag}: нашлось {len(candidates)} новостей, отбираю")
    selected = _step3(brief, step1, candidates)
    progress.event(f"{tag}: отобрано {len(selected)}, вытаскиваю факты")
    facts = _step4(selected, title) if selected else []
    progress.event(f"{tag}: фактов {len(facts)}, оцениваю связь")
    verdict = _step5(brief, step1, selected, facts)
    progress.event(f"{tag}: решение {verdict['решение']}, пишу документ")
    document = _step6(card, step1, candidates, selected, facts, verdict, channel)

    summary = {
        "listing_id": listing_id,
        "title": title,
        "связь": verdict["связь"],
        "сила": verdict["сила"],
        "решение": verdict["решение"],
    }
    return document, summary


# ---------------------------------------------------------------------- step 1
def _step1(brief: str, title: str) -> dict:
    prompt = f"""Ты исследователь западного рынка товаров. Разбери карточку товара.

{brief}

Верни ТОЛЬКО JSON без markdown:
{{"суть": "1-2 предложения: что это за товар и для кого",
  "ниша": "ниша на западном рынке (англ. или рус., коротко)",
  "сущности": ["персонажи/франшизы/технологии/материалы, за которые товар цепляется"],
  "запросы_en": ["3-6 поисковых запросов на английском, чтобы найти новости этой ниши на Западе"]}}"""
    data = _ask_json(prompt, "шаг 1", 800)
    queries = [str(q).strip() for q in data.get("запросы_en") or [] if str(q).strip()]
    if not queries:
        queries = [title]
    data["запросы_en"] = queries[:6]
    return data


# ---------------------------------------------------------------------- step 2
def _fetch_news(queries: list[str], status: dict, tag: str = "") -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)
    queries = queries[:4]
    items: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(queries) or 1) as pool:
        for batch in pool.map(lambda q: _google_news(q, cutoff, status), queries):
            items.extend(batch)
    status["window"] = WINDOW_DAYS
    status["channel"] = "Google News"
    if tag:
        progress.event(f"{tag}: Google News — {len(items)} новостей")
    if not items:
        # Bing ранжирует по релевантности, а не по свежести: окно шире, канал помечается в документе
        wide = datetime.now(timezone.utc) - timedelta(days=FALLBACK_WINDOW_DAYS)
        with ThreadPoolExecutor(max_workers=len(queries) or 1) as pool:
            for batch in pool.map(lambda q: _bing_news(q, wide, status), queries):
                items.extend(batch)
        status["window"] = FALLBACK_WINDOW_DAYS
        status["channel"] = "Bing News (запасной канал)"
        if tag:
            progress.event(f"{tag}: Bing News — {len(items)} новостей")
    if items:
        status["ok"] = True
    seen: set[str] = set()
    unique = []
    for item in sorted(items, key=lambda i: i["date"], reverse=True):
        key = re.sub(r"\W+", "", item["title"].lower())
        if key and key not in seen:
            seen.add(key)
            unique.append(item)
    return unique[:MAX_CANDIDATES]


def _google_news(query: str, cutoff: datetime, status: dict) -> list[dict]:
    try:
        response = requests.get(
            GOOGLE_RSS,
            params={"q": f"{query} when:{WINDOW_DAYS}d", "hl": "en-US", "gl": "US",
                    "ceid": "US:en"},
            headers=UA,
            timeout=15,
        )
    except requests.RequestException as exc:
        status["errors"].append(f"google: {type(exc).__name__}")
        return []
    if response.status_code != 200:
        status["errors"].append(f"google: HTTP {response.status_code}")
        return []
    status["ok"] = True
    try:
        return _rss_items(ET.fromstring(response.content), cutoff, decode_link=False)
    except ET.ParseError:
        status["errors"].append("google: битый RSS")
        return []


def _bing_news(query: str, cutoff: datetime, status: dict) -> list[dict]:
    try:
        response = requests.get(
            BING_RSS,
            params={"q": query, "format": "rss", "setlang": "en-US", "cc": "US"},
            headers=UA,
            timeout=20,
        )
        if response.status_code != 200:
            status["errors"].append(f"bing: HTTP {response.status_code}")
            return []
        root = ET.fromstring(response.content)
    except requests.RequestException as exc:
        status["errors"].append(f"bing: {type(exc).__name__}")
        return []
    except ET.ParseError:
        status["errors"].append("bing: битый RSS")
        return []
    status["ok"] = True
    return _rss_items(root, cutoff, decode_link=True, with_summary=True)


def _rss_items(root: ET.Element, cutoff: datetime, decode_link: bool,
               with_summary: bool = False) -> list[dict]:
    items = []
    for node in root.findall(".//item"):
        title = " ".join((node.findtext("title") or "").split())
        link = (node.findtext("link") or "").strip()
        source = node.find("source")
        outlet = " ".join(((source.text if source is not None else None) or node.findtext("source") or "").split())
        try:
            published = parsedate_to_datetime(node.findtext("pubDate") or "").astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
        if not title or published < cutoff:
            continue
        summary = ""
        if with_summary:
            summary = " ".join(re.sub(r"<[^>]+>", " ", node.findtext("description") or "").split())
        if decode_link:
            link = _bing_target(link)
            outlet = outlet or _domain(link)
        items.append({
            "title": title,
            "source": outlet or "неизвестный источник",
            "date": published,
            "link": link,
            "summary": summary[:400],
        })
    return items


def _bing_target(link: str) -> str:
    match = re.search(r"[?&]url=([^&]+)", link)
    if match:
        return unquote(match.group(1))
    return link


def _domain(link: str) -> str:
    match = re.search(r"https?://([^/]+)", link)
    return match.group(1) if match else ""


# ---------------------------------------------------------------------- step 3
def _step3(brief: str, step1: dict, candidates: list[dict]) -> list[dict]:
    if not candidates:
        return []
    lines = [
        f"{number}. {item['title']} — {item['source']}, {item['date']:%d.%m.%Y}"
        + (f" — {item['summary']}" if item.get("summary") else "")
        for number, item in enumerate(candidates, start=1)
    ]
    prompt = f"""Ты исследователь западного рынка товаров. Есть карточка товара и найденные западные новости.

{brief}

Суть товара: {step1.get('суть', '')}
Ниша: {step1.get('ниша', '')}
Сущности: {', '.join(str(x) for x in step1.get('сущности') or [])}

Новости (нумерованный список, окно 90 дней):
{chr(10).join(lines)}

Отбери до {MAX_SELECTED} новостей, у которых есть настоящая связь с этим товаром
(тот же товар/франшиза/тренд/событие, из-за которых его покупают). Если связь натянута — не бери.
Верни ТОЛЬКО JSON:
{{"отобрано": [{{"номер": 3, "почему": "одна фраза, в чём связь"}}]}}
Если подходящих нет — {{"отобрано": []}}"""
    data = _ask_json(prompt, "шаг 3", 1200)
    selected = []
    for entry in data.get("отобрано") or []:
        try:
            item = candidates[int(entry["номер"]) - 1]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        selected.append({**item, "why": str(entry.get("почему") or "").strip()})
        if len(selected) == MAX_SELECTED:
            break
    return selected


# ---------------------------------------------------------------------- step 4
def _step4(selected: list[dict], title: str) -> list[dict]:
    lines = [
        f"[S{index}] {item['title']} — {item['source']}, {item['date']:%d.%m.%Y}"
        + (f" — {item['summary']}" if item.get("summary") else "")
        for index, item in enumerate(selected, start=1)
    ]
    prompt = f"""Ты исследователь западного рынка товаров. Товар: {title}.

Отобранные западные новости:
{chr(10).join(lines)}

Сформулируй 5-12 фактов новостного фона, каждый — с маркерами источников.
Жёсткие правила: факт должен опираться только на заголовок, анонс, СМИ и дату из списка выше.
Не придумывай деталей статей, которых нет в анонсе. Если фактов меньше 5 — верни сколько есть.

Верни ТОЛЬКО JSON:
{{"факты": [{{"факт": "формулировка факта", "источники": ["S1", "S3"]}}]}}"""
    data = _ask_json(prompt, "шаг 4", 1500)
    facts = []
    for entry in data.get("факты") or []:
        text = str(entry.get("факт") or "").strip()
        refs = [str(x).strip() for x in entry.get("источники") or [] if str(x).strip()]
        if text:
            facts.append({"факт": text, "источники": refs})
    return facts


# ---------------------------------------------------------------------- step 5
def _step5(brief: str, step1: dict, selected: list[dict], facts: list[dict]) -> dict:
    news = [
        f"[S{index}] {item['title']} — {item['source']}, {item['date']:%d.%m.%Y}"
        for index, item in enumerate(selected, start=1)
    ]
    fact_lines = [f"- {entry['факт']} [{', '.join(entry['источники'])}]" for entry in facts]
    no_news = not facts
    prompt = f"""Ты аналитик рынка. Реши объективно, есть ли смысл запускать этот товар в России.
Тебе платят за честный разбор, а не за похвалу, и не за то, чтобы отшить всё подряд.

{brief}

Суть товара: {step1.get('суть', '')}
Новостей отобрано: {len(selected)}

Новости:
{chr(10).join(news) if news else 'нет ни одной отобранной новости'}

Факты:
{chr(10).join(fact_lines) if fact_lines else 'фактов нет — новостей по нише не найдено'}

{"ВАЖНО: новостей нет. Честно скажи «данных мало»: связь = нет, сила = нет, решение = drop." if no_news else ""}
Ответь текстом на три вопроса — это и есть рамка решения.

Вопрос 1. Связь с западной повесткой — есть или нет, какая сила, чем подтверждается.
Сильная — товар прямо привязан к живому западному тренду, релизу или событию, и это видно
по трём и более источникам. Средняя — связь есть, но повод локальный или источников мало.
Слабая — упоминания косвенные. Нет — новостного фона по нише нет.
Сама по себе связь с повесткой НЕ даёт «берём».

Вопрос 2. Почему это будут покупать — 2–5 конкретных доводов: реальный спрос, устойчивый
тренд, понятная аудитория, какую проблему решает товар. Каждому доводу — основание: факт [S#]
или поле карточки. Затем отметь, какие из этих доводов сильные. Сильный довод — тот, где
спрос подтверждён двумя и более независимыми источниками и повторяется, либо где названа
конкретная аудитория с понятным мотивом купить и это подтверждено фактами. Один источник без
подтверждения аудитории, «перспективный дизайн», «качественно сделано» и прочие общие слова
сильным доводом не считаются. Если сильный довод один и он про широкую категорию, а не про
этот товар, — позиция слабая.

Вопрос 3. Почему это НЕ будут покупать — 2–5 конкретных доводов: спроса нет вообще, тренд
мёртв или разовый, некому продавать (непонятно, кто платит), товар копируется до нулевой
маржи, не переносится на рынок РФ. Нишевость — НЕ довод против: узкий сегмент может быть
нормальной прибыльной нишей, не пиши «узкая аудитория» как причину отказа.
«Не переносится на РФ» засчитывай только с конкретной причиной (закон, стандарты, язык товара,
несовпадение сезона, другой потребительский сценарий). Фраза «мы искали только
западные новости, российский рынок не исследован» — это НЕ довод против, а пробел в данных.
Цену и стоимость НЕ учитывай вообще: ни как довод за, ни как довод против, и не упоминай их
в ответах — в карточке цены для тебя нет.
В конце прямо скажи, перевешивает ли вопрос 3 вопрос 2.

Данных хватает, если есть хотя бы три факта и по товару понятно, кто и почему покупает.
Факты о западном спросе, аудитории и тренде — достаточная база для решения: товар с Etsy
выходит на западный рынок. Отсутствие отдельного исследования российского рынка НЕ делает
данные недостаточными — это довод «против» в вопросе 3, а не повод уйти в «требует
доисследования». «Требует доисследования» — только когда фактов меньше трёх или вообще
непонятно, кто покупает и зачем; это редкий честный ответ, а не страховка по умолчанию.

Правило итога (соблюдай буквально):
- «берём» — только если в вопросе 2 есть хотя бы один сильный довод и ни один довод
  вопроса 3 его не перевешивает;
- «не берём» — если вопрос 3 перевешивает или сильных доводов в вопросе 2 нет;
- «требует доисследования» — если данных на честный ответ не хватает: решение drop,
  а в «что_досмотреть» первым пунктом «требуется доисследование: …».
Если доводы «за» и «против» сопоставимы и явного перевеса нет — это «не берём», а не «берём»:
«берём» требует не просто отсутствия перевеса, а уверенного перевеса сильных доводов.
Связь с новостным фоном, общая для всей категории, «берём» не даёт: нужен довод про сам товар.
Перед итогом оцени обе стороны числом по шкале 1–5: «сила_за» и «сила_против»
(5 — довод подтверждён фактами и повторяется, 1 — общие слова). Ставь числа честно:
если «против» по фактам сильнее, так и выйдет «не берём».
«Перевешивает» — только довод, который прямо бьёт по спросу, аудитории или марже и опирается
на факт. Непроверенные предположения («может не сработать», «на РФ не проверяли») — не
«перевешивает», а повод сказать «требует доисследования» или не упоминать вовсе.
Оценивай карточки по-разному: одинаковый ответ на всё — ошибка, различай по силе аргументов.
{IP_BAN}

Верни ТОЛЬКО JSON:
{{"связь": "есть|нет",
  "сила": "сильная|средняя|слабая|нет",
  "подтверждает": "что подтверждает связь, со ссылками [S#]",
  "опровергает": "что опровергает или ослабляет, со ссылками [S#]",
  "почему_купят": ["довод 1", "довод 2"],
  "сильные_доводы": ["довод дословно из почему_купят"],
  "почему_не_купят": ["довод 1", "довод 2"],
  "перевешивает": "нет|да: какая причина перевешивает",
  "сила_за": 1,
  "сила_против": 1,
  "данных_хватает": "да|нет",
  "риски": ["риск 1", "риск 2"],
  "что_досмотреть": ["что проверить дополнительно"],
  "решение": "keep|drop",
  "обоснование": "1-3 предложения"}}"""
    data = _ask_json(prompt, "шаг 5", 1500)
    verdict = {
        "связь": "нет" if str(data.get("связь") or "").strip().lower() != "есть" else "есть",
        "сила": str(data.get("сила") or "нет").strip().lower(),
        "подтверждает": str(data.get("подтверждает") or "").strip(),
        "опровергает": str(data.get("опровергает") or "").strip(),
        "почему_купят": [str(x).strip() for x in data.get("почему_купят") or [] if str(x).strip()],
        "почему_не_купят": [str(x).strip() for x in data.get("почему_не_купят") or [] if str(x).strip()],
        "сильные_доводы": [str(x).strip() for x in data.get("сильные_доводы") or [] if str(x).strip()],
        "перевешивает": str(data.get("перевешивает") or "").strip(),
        "сила_за": _score(data.get("сила_за")),
        "сила_против": _score(data.get("сила_против")),
        "данных_хватает": str(data.get("данных_хватает") or "").strip().lower().startswith("да"),
        "риски": [str(x).strip() for x in data.get("риски") or [] if str(x).strip()],
        "что_досмотреть": [str(x).strip() for x in data.get("что_досмотреть") or [] if str(x).strip()],
        "решение": "keep" if str(data.get("решение") or "").strip().lower() == "keep" else "drop",
        "обоснование": str(data.get("обоснование") or "").strip(),
    }
    if no_news:
        verdict.update({"связь": "нет", "сила": "нет", "решение": "drop"})
    if verdict["сила"] not in ("сильная", "средняя", "слабая", "нет"):
        verdict["сила"] = "нет"
    if verdict["связь"] == "нет":
        verdict["сила"] = "нет"
    # Правило плана: сильный довод «за» и ничего «против» его не перевешивает; иначе — «не берём»,
    # а при нехватке данных — «требует доисследования» (в документе это drop + явная пометка).
    enough_data = verdict["данных_хватает"] and len(facts) >= 3 and not no_news
    outweighs = verdict["перевешивает"].lower().startswith("да")
    if not enough_data:
        verdict["решение"] = "drop"
        verdict["доисследование"] = True
        verdict["обоснование"] = (
            verdict["обоснование"] or "Данных для честного ответа не хватает — требуется доисследование."
        )
    elif verdict["сильные_доводы"] and not outweighs and verdict["сила_за"] >= verdict["сила_против"]:
        verdict["решение"] = "keep"
        verdict["доисследование"] = False
    else:
        verdict["решение"] = "drop"
        verdict["доисследование"] = False
    verdict["итог"] = (
        "берём в работу" if verdict["решение"] == "keep"
        else "требует доисследования" if verdict["доисследование"]
        else "не берём"
    )
    if verdict["доисследование"]:
        if not any("доисследование" in item.lower() for item in verdict["что_досмотреть"]):
            verdict["что_досмотреть"].insert(
                0, "требуется доисследование: проверить спрос и аудиторию на рынке РФ"
            )
    return verdict


# ---------------------------------------------------------------------- step 6
def _step6(card: dict, step1: dict, candidates: list[dict], selected: list[dict],
           facts: list[dict], verdict: dict, channel: dict) -> str:
    sources = [
        f"[S{index}] {item['title']} — {item['source']}, {item['date']:%d.%m.%Y}, {item['link']}"
        for index, item in enumerate(selected, start=1)
    ]
    fact_lines = [f"- {entry['факт']} [{', '.join(entry['источники'])}]" for entry in facts]
    news_lines = [
        f"[S{index}] {item['title']} — {item['source']}, {item['date']:%d.%m.%Y} — почему: {item['why']}"
        for index, item in enumerate(selected, start=1)
    ]
    generation_date = datetime.now().strftime('%d.%m.%Y %H:%M')
    window_days = channel.get('window', WINDOW_DAYS)
    channel_name = channel.get('channel', 'Google News')

    prompt = f"""Собери документ-повестку по карточке товара. Пиши по-русски, деловым языком.

ДАННЫЕ:
Карточка: {card.get('title')}
listing_id: {card.get('listing_id')}
ссылка: {card.get('source_url')}
цена для шапки документа: {_price(card)} (только в шапку, в оценке и доводах не используется)
площадка: Etsy
дата генерации: {generation_date}
окно новостей: последние {window_days} дней, канал: {channel_name}, западные СМИ (en-US)

Шаг 1 — суть: {step1.get('суть', '')}
ниша: {step1.get('ниша', '')}
сущности: {', '.join(str(x) for x in step1.get('сущности') or [])}
запросы: {', '.join(step1.get('запросы_en') or [])}

Шаг 2 — найдено кандидатов: {len(candidates)}, отобрано: {len(selected)} (окно {window_days} дней, канал {channel_name})

Шаг 3 — отобранные новости:
{chr(10).join(news_lines) if news_lines else 'новостей не отобрано'}

Шаг 4 — факты:
{chr(10).join(fact_lines) if fact_lines else 'фактов нет: новостей по нише не найдено (данных мало)'}

Шаг 5 — вердикт: связь = {verdict['связь']}, сила = {verdict['сила']}, решение = {verdict['решение']}
итог по правилу: {verdict['итог']}
подтверждает: {verdict['подтверждает']}
опровергает: {verdict['опровергает']}
почему купят: {'; '.join(verdict['почему_купят']) or 'признаков спроса не нашлось'}
сильные доводы: {'; '.join(verdict['сильные_доводы']) or 'сильных доводов нет'}
почему не купят: {'; '.join(verdict['почему_не_купят']) or 'данных мало'}
перевешивает ли «против»: {verdict['перевешивает'] or 'нет'}
данных хватает: {'да' if verdict['данных_хватает'] else 'нет'}
риски: {'; '.join(verdict['риски']) or 'не выявлены'}
что досмотреть: {'; '.join(verdict['что_досмотреть']) or 'досматривать нечего'}
обоснование: {verdict['обоснование']}

Источники:
{chr(10).join(sources) if sources else 'источников нет'}

ФОРМАТ (соблюдай дословно заголовки и порядок):
# Повестка: <title>

**Карточка:** <listing_id> — <ссылка>
**Площадка:** Etsy
**Цена:** <цена>
**Дата генерации:** <дата>
**Окно новостей:** последние {window_days} дней, канал: {channel_name}, западные СМИ

## 1. Карточка и суть товара
<абзац: что за товар, ниша, сущности; в конце вывод шага 1: по каким запросам искали и почему>

## 2. Что искали и что нашли
<перечисли запросы ДОСЛОВНО из блока «запросы» выше, окно, сколько новостей пришло и отобрано; вывод шага 2>

## 3. Отобранные новости
<список: [S#] Заголовок — СМИ, дата — почему отобрано; ссылки здесь НЕ дублируй (они только в разделе 8); вывод шага 3>

## 4. Факты новостного фона
<5-12 пунктов, каждый с маркером [S#]; если фактов нет — честно «данных мало: новостей по нише не найдено»; вывод шага 4>

## 5. Почему это будут покупать
<2-5 конкретных пунктов обычным языком: реальный спрос, устойчивость тренда, понятная
 аудитория, какую проблему решает товар; каждый пункт — с основанием [S#] или из карточки;
 если признаков устойчивого спроса нет — прямо «признаков устойчивого спроса не нашлось».
 Цену и стоимость в доводах не используй — их в оценке нет.
 В конце раздела отдельной строкой «Сильные доводы: …» — какие из пунктов сильные и почему>

## 6. Почему это НЕ будут покупать
<2-5 конкретных пунктов обычным языком: спроса нет вообще, тренд мёртв или разовый, некому
 продавать, товар копируется до нулевой маржи, не переносится на рынок РФ; с [S#]
 или прямо «данных мало»; при решении drop — здесь главная причина отказа,
 и отдельной строкой «Перевешивает ли: да/нет — почему».
 «Не переносится на РФ» — только с конкретной причиной, а не «российский рынок не исследован».
 Цену и стоимость не используй как довод против.
 Нишевость и «узкая аудитория» причиной отказа НЕ являются — так не писать>

## 7. Риски и пробелы
<риски и обязательный пункт «что досмотреть»>

## 8. Источники
<нумерованный список [S#] Название — СМИ, дата, URL; только те, что есть выше>

## 9. Вывод
Связь с западной повесткой: <есть|нет> — <сила>, чем подтверждается, со [S#]
Связь: <есть|нет>
Сила связи: <сильная|средняя|слабая|нет>
Решение: <keep|drop>
Итог: <{verdict['итог']}>
<1-3 предложения обоснования: какой сильный довод «за» сработал или что перевесило
 «против»; при нехватке данных — прямо «требуется доисследование»>

Требования: ничего не выдумывать сверх данных; в разделах 4, 5 и 6 каждое утверждение с [S#].
Цена и стоимость не участвуют в оценке и не упоминаются в разделах 5, 6 и 9.
{IP_BAN}
Если в блоке «что досмотреть» выше есть пункт «требуется доисследование», перенеси его
в раздел 7 первым пунктом дословно.
Документ компактный: до 1000 слов, пункты кратко, без повторов.
Верни только Markdown документа."""
    document = llm.call_deepseek(prompt, max_tokens=6000)
    if not _valid(document):
        repair = f"""Документ ниже не соответствует обязательному формату. Приведи его к формату,
ничего не выдумывая, и верни только Markdown.

Обязательные заголовки по порядку:
{chr(10).join(SECTIONS)}

В конце раздела 9 должны быть три строки:
Связь: {verdict['связь']}
Сила связи: {verdict['сила']}
Решение: {verdict['решение']}

Документ:
{document}"""
        document = llm.call_deepseek(repair, max_tokens=6000)
    if not _valid(document):
        raise llm.LLMError("DeepSeek не собрал повестку по структуре contracts.md — запусти ещё раз.")
    document = _strip_ip(document)
    document = _strip_price(document)
    return document.strip() + "\n"


def _valid(document: str) -> bool:
    if not all(section in document for section in SECTIONS):
        return False
    tail = document.split("## 9. Вывод")[-1]
    return all(marker in tail for marker in ("Связь:", "Сила связи:", "Решение:"))


IP_PATTERNS = re.compile(
    r"[^.\n]*(авторск\w+ прав\w*|лицензи\w+|патент\w*|товарн\w+ знак\w*|интеллектуальн\w+ собств\w+"
    r"|\bIP\b|DMCA|правооблада\w+|копирайт\w*)[^.\n]*\.?",
    re.I,
)


def _strip_ip(document: str) -> str:
    """Авторское право, лицензии и IP в повестке не рассматриваются — вычищаем упоминания."""
    cleaned = IP_PATTERNS.sub("", document)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned)


PRICE_WORDS = re.compile(
    r"\bцен[аыуеой]|\bстоимост|ценов|\bдорог|\bдешев|\bдешёв|\bпереплат|\bруб\b|₽|\bUSD\b|\bEUR\b",
    re.I,
)


def _strip_price(document: str) -> str:
    """Цена не участвует в оценке: доводы про цену из разделов 5, 6 и 9 убираем."""
    out: list[str] = []
    section = ""
    for line in document.split("\n"):
        if line.startswith("## "):
            section = line
        if section.startswith(("## 5.", "## 6.", "## 9.")) and PRICE_WORDS.search(line):
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


# ----------------------------------------------------------------------- utils
def _ms(started: float) -> int:
    """Длительность в миллисекундах для журнала событий."""
    return int((time.monotonic() - started) * 1000)


def _score(value) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 1
    return max(1, min(5, number))


def _card_brief(card: dict, with_price: bool = True) -> str:
    attributes = card.get("attributes_json") or {}
    tags = attributes.get("tags") or []
    materials = attributes.get("materials") or []
    description = " ".join(str(card.get("description") or "").split())[:1200]
    price_line = f"цена: {_price(card)}\n" if with_price else ""
    return f"""Карточка товара:
название: {card.get('title')}
описание: {description}
категория: {card.get('physical_type')} / {card.get('relevance')}
{price_line}теги: {', '.join(str(t) for t in tags[:15])}
материалы: {', '.join(str(m) for m in materials)}
площадка: Etsy (западный маркетплейс)"""


def _price(card: dict) -> str:
    price = card.get("price_minor")
    currency = card.get("currency") or ""
    exponent = card.get("currency_exponent")
    if not isinstance(price, (int, float)) or not isinstance(exponent, int):
        return "не указана"
    return f"{price / (10 ** exponent):.2f} {currency}".strip()


def _json_object(text: str, step: str) -> dict:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise llm.LLMError(f"DeepSeek вернул не JSON на {step}: {text[:200]}")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise llm.LLMError(f"DeepSeek вернул битый JSON на {step}: {exc}") from exc
    if not isinstance(data, dict):
        raise llm.LLMError(f"DeepSeek вернул не объект на {step}.")
    return data


def _ask_json(prompt: str, step: str, max_tokens: int) -> dict:
    """JSON-шаг с повтором на увеличенном бюджете, если ответ обрезался."""
    for attempt, budget in enumerate((max_tokens, max_tokens * 2)):
        text = llm.call_deepseek(prompt, max_tokens=budget)
        try:
            return _json_object(text, step)
        except llm.LLMError:
            if attempt:
                raise
    raise llm.LLMError(f"Не удалось получить JSON на {step}.")
