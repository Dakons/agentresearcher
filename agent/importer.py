"""Импорт карточек из базы парсера: выборка N штук в data/cards + статус карточек.

База парсера только читается (sqlite3 в режиме read-only), ничего в ней не меняется.
"""
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CARDS = BASE / "data" / "cards"
AGENDAS = BASE / "data" / "agendas"
METRICS = BASE / "data" / "metrics"
STATUS = METRICS / "status.json"

PARSER_DB = Path(r"C:\Workspaces\Research\data\research.sqlite3")
MAX_BATCH = 50

# фильтр импортёра: товар собран, не отброшен по релевантности и у него есть фото
FILTER = """TRIM(COALESCE({alias}.title, '')) <> ''
  AND {alias}.processing_status = 'succeeded'
  AND COALESCE({alias}.relevance, '') <> 'irrelevant'
  AND COALESCE({alias}.photos_json, '') LIKE '%url_fullxfull%'"""

# одна строка на карточку: свежайшее наблюдение товара, который реально собран парсером
SELECT = f"""
SELECT * FROM products p
WHERE {FILTER.format(alias="p")}
  AND p.last_observed_at = (
      SELECT MAX(q.last_observed_at) FROM products q
      WHERE q.listing_id = p.listing_id
        AND {FILTER.format(alias="q")})
ORDER BY p.last_observed_at DESC, p.listing_id
"""

COUNT_TOTAL = "SELECT COUNT(DISTINCT listing_id) FROM products"
COUNT_MATCHING = ("SELECT COUNT(DISTINCT p.listing_id) FROM products p "
                  f"WHERE {FILTER.format(alias='p')}")


class ImporterError(RuntimeError):
    """Читаемая ошибка импорта: показывается пользователю как есть."""


def _connect() -> sqlite3.Connection:
    if not PARSER_DB.exists():
        raise ImporterError(f"База парсера не найдена: {PARSER_DB}")
    try:
        con = sqlite3.connect(f"file:{PARSER_DB.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise ImporterError(f"База парсера не открывается: {exc}") from exc
    con.row_factory = sqlite3.Row
    return con


def _loads(text, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _query_ids(con: sqlite3.Connection, study_id, listing_id: str) -> list[str]:
    try:
        rows = con.execute(
            "SELECT DISTINCT query_id FROM product_queries WHERE listing_id = ? AND study_id = ?",
            (listing_id, study_id),
        ).fetchall()
    except sqlite3.Error:
        return []
    return [str(row[0]) for row in rows if row[0]]


def _card(row: sqlite3.Row, query_ids: list[str]) -> dict:
    """Строка products -> карточка в том же формате, в котором агент читает data/cards."""
    photos = [p for p in _loads(row["photos_json"], [])
              if isinstance(p, dict) and p.get("url_fullxfull")]
    return {
        "study_id": row["study_id"],
        "listing_id": str(row["listing_id"]),
        "source_url": row["canonical_url"],
        "seller_id": row["seller_id"],
        "title": row["title"],
        "description": row["description"],
        "physical_type": row["physical_type"],
        "relevance": row["relevance"],
        "price_kind": row["price_kind"],
        "processing_status": row["processing_status"],
        "classification_json": _loads(row["classification_json"], {}),
        "classification_evidence_json": _loads(row["classification_evidence_json"], {}),
        "price_minor": row["price_minor"],
        "price_high_minor": row["price_high_minor"],
        "currency_exponent": row["currency_exponent"],
        "currency": row["currency"],
        "listing_rating": row["listing_rating"],
        "listing_review_count": row["listing_review_count"],
        "photos_json": photos,
        "attributes_json": _loads(row["attributes_json"], {}),
        "field_status_json": _loads(row["field_status_json"], {}),
        "observation_ids_json": _loads(row["current_observation_ids_json"], []),
        "observed_at": row["last_observed_at"],
        "query_ids_json": query_ids,
        "coverage_ids_json": [],
        "selected_for_review": False,
        "selection_reason": "not_selected",
        "eligible_for_ranking": False,
        "activity_n30": None,
        "observed_n30": None,
        "sustained_n90": None,
        "sustained_active_windows": None,
        "sustained_floor": None,
        "growth_absolute": None,
        "growth_relative_pct": None,
        "quality_weighted": None,
        "negative_review_share": None,
        "metric_details_json": [],
    }


def _read_card(path: Path) -> tuple[str, str, str, str]:
    """id, название, время наблюдения и фото карточки (имя файла — запасной вариант)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return path.stem, "", "", ""
    photos = data.get("photos_json") or []
    photo = ""
    if isinstance(photos, list):
        for item in photos:
            url = item.get("url_fullxfull") if isinstance(item, dict) else None
            if url:
                photo = str(url)
                break
    return (
        str(data.get("listing_id") or path.stem),
        str(data.get("title") or ""),
        str(data.get("observed_at") or ""),
        photo,
    )


def _card_id(path: Path) -> str:
    return _read_card(path)[0]


def import_cards(count: int, mode: str = "add") -> dict:
    """Взять N новых карточек из базы парсера в data/cards (режим add).

    Режим add добавляет N новых карточек поверх уже лежащих (не «доводит до N»).
    Уже лежащие карточки повторно не берутся, поэтому дублей не появляется.
    За одну просьбу берём не больше MAX_BATCH карточек.
    """
    if str(mode or "").strip().lower() not in ("", "add"):
        raise ValueError("Поддерживается только режим add: добавлять новые карточки.")
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise ValueError("Сколько карточек взять — целое число от 1.") from None
    if count < 1:
        raise ValueError("Сколько карточек взять — целое число от 1.")

    CARDS.mkdir(parents=True, exist_ok=True)
    existing = {_card_id(path) for path in CARDS.glob("*.json")}
    limit = min(count, MAX_BATCH)
    added: list[str] = []
    with closing(_connect()) as con:
        for row in con.execute(SELECT):
            if len(added) >= limit:
                break
            listing_id = str(row["listing_id"])
            if listing_id in existing:
                continue
            card = _card(row, _query_ids(con, row["study_id"], listing_id))
            if not str(card["title"] or "").strip() or not card["photos_json"]:
                continue
            path = CARDS / f"{listing_id}.json"
            path.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
            existing.add(listing_id)
            added.append(listing_id)

    refresh_status()
    source = source_status()
    return {
        "requested": count,
        "added_count": len(added),
        "available_after": int(source["can_take"]) if source["can_take"] is not None else 0,
        "cards_total": len(existing),
    }


def refresh_status() -> dict:
    """Пересчитывает data/metrics/status.json: по каждой карточке — есть повестка или нет."""
    cards = []
    for path in sorted(CARDS.glob("*.json")):
        card_id, title, observed_at, photo = _read_card(path)
        imported = path.stem == card_id
        cards.append({
            "card_id": card_id,
            # импортёр всегда называет файл listing_id, вручную положенные карточки — иначе
            "imported": imported,
            # random_* и карточки, положенные вручную, помечаем в интерфейсе отдельно
            "manual": path.name.startswith("random_") or (not imported
                                                          and not path.name.startswith("demo_")),
            "agenda_exists": any((AGENDAS / f"{name}.md").exists()
                                 for name in {card_id, path.stem}),
            "title": title,
            "observed_at": observed_at,
            "photo": photo,
        })
    # сначала те, у которых повестки ещё нет, внутри — от свежих карточек к старым
    cards.sort(key=lambda card: card["card_id"])
    cards.sort(key=lambda card: card["observed_at"], reverse=True)
    cards.sort(key=lambda card: card["agenda_exists"])
    payload = {
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "cards": cards,
    }
    try:
        METRICS.mkdir(parents=True, exist_ok=True)
        STATUS.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return payload


def source_status() -> dict:
    """Счётчики источника: база парсера, карточки в работе, повестки, сколько можно взять ещё.

    «разобрано» считается напрямую числом повесток в data/agendas, а не из status.json.
    Если база недоступна — ответ не падает: connected=false и понятная причина в error.
    """
    cards = {_card_id(path) for path in CARDS.glob("*.json")}
    agendas_total = len(list(AGENDAS.glob("*.md"))) if AGENDAS.exists() else 0
    status = {
        "connected": False,
        "db_path": str(PARSER_DB),
        "products_total": None,
        "products_matching": None,
        "cards_total": len(cards),
        "agendas_total": agendas_total,
        "pending": max(0, len(cards) - agendas_total),
        "can_take": None,
        "error": "",
    }
    try:
        with closing(_connect()) as con:
            total = con.execute(COUNT_TOTAL).fetchone()[0]
            matching = con.execute(COUNT_MATCHING).fetchone()[0]
    except (ImporterError, sqlite3.Error) as exc:
        status["error"] = str(exc)
        return status
    status.update({
        "connected": True,
        "products_total": int(total or 0),
        "products_matching": int(matching or 0),
        "can_take": max(0, int(matching or 0) - len(cards)),
    })
    return status
