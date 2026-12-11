"""FastAPI: маршруты + раздача одной страницы."""
import time
from pathlib import Path

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from agent import agenda as agenda_feature
from agent import importer
from agent import journal
from agent import llm
from agent import metrics
from agent import progress
from agent import queries as queries_feature
from agent import reset as reset_feature
from agent import verdict as verdict_feature

BASE = Path(__file__).resolve().parent
app = FastAPI(title="ДЗ2 агент")


class TopicRequest(BaseModel):
    topic: str = ""


class ImportRequest(BaseModel):
    count: int = 5
    mode: str = "add"


class VerdictRequest(BaseModel):
    ids: list[str] = []


class CardRequest(BaseModel):
    card_id: str = ""


class AgendaRequest(BaseModel):
    only_pending: bool = False


class RegenRequest(BaseModel):
    ids: list[str] = []


class ResetRequest(BaseModel):
    cards: bool = True
    agendas: bool = True
    verdicts: bool = True
    include_demo: bool = False
    metrics: bool = False


@app.get("/")
def index() -> FileResponse:
    return FileResponse(
        BASE / "static" / "index.html",
        headers={"Cache-Control": "no-store, must-revalidate"},
    )


@app.post("/api/queries")
def api_queries(request: TopicRequest) -> dict:
    topic = request.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="Введите тему.")
    journal.write(f"HTTP: /api/queries «{topic}»")
    started = time.monotonic()
    try:
        queries, path = queries_feature.generate_queries(topic)
    except llm.LLMError as exc:
        journal.write(f"HTTP: /api/queries ошибка за {time.monotonic() - started:.1f} с — {exc}")
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    journal.write(f"HTTP: /api/queries готово за {time.monotonic() - started:.1f} с")
    return {"topic": topic, "queries": queries, "file": path.name}


@app.post("/api/agenda")
def api_agenda(request: AgendaRequest | None = None) -> dict:
    only_pending = bool(request.only_pending) if request else False
    try:
        results = agenda_feature.generate_all(only_pending=only_pending)
    except llm.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not results:
        raise HTTPException(
            status_code=400,
            detail="В data/cards нет карточек: положите JSON-карточки и повторите.",
        )
    return {"count": len(results), "agendas": results}


@app.post("/api/agenda/regen")
def api_agenda_regen(request: RegenRequest) -> dict:
    """Перегенерировать повестки: выбранные карточки или все, у кого повестка уже есть."""
    journal.write(f"HTTP: /api/agenda/regen выбрано {len(request.ids)}")
    try:
        results = agenda_feature.generate_selected(request.ids)
    except llm.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    journal.write(f"HTTP: /api/agenda/regen готово: повесток {len(results)}")
    return {"count": len(results), "agendas": results}


@app.post("/api/cards/reset")
def api_cards_reset(request: ResetRequest) -> dict:
    """Обнулить выборку: удалить карточки/повестки/вердикт, демо и метрики — по флагам."""
    if progress.is_running():
        raise HTTPException(
            status_code=409,
            detail="Идёт прогон: дождитесь завершения и повторите обнуление.",
        )
    journal.write(
        f"HTTP: /api/cards/reset cards={request.cards} agendas={request.agendas} "
        f"verdicts={request.verdicts} include_demo={request.include_demo} metrics={request.metrics}"
    )
    result = reset_feature.reset(
        cards=request.cards,
        agendas=request.agendas,
        verdicts=request.verdicts,
        include_demo=request.include_demo,
        metrics=request.metrics,
    )
    importer.refresh_status()
    result["source"] = importer.source_status()
    journal.write(
        f"HTTP: /api/cards/reset удалено карточек {result['removed_cards']}, "
        f"повесток {result['removed_agendas']}, в работе {result['cards_total']}"
    )
    return result


@app.get("/api/agendas")
def api_agendas() -> dict:
    items = agenda_feature.list_view()
    cards = agenda_feature.list_cards()
    last_events = _last_card_events()
    card_rows = importer.refresh_status()["cards"]
    for card in card_rows:
        card["last_event"] = last_events.get(str(card["card_id"]), {})
    return {
        "count": len(items),
        "agendas": items,
        "cards_total": len(cards),
        "cards_dir": str(agenda_feature.CARDS),
        "cards": card_rows,
    }


def _last_card_events() -> dict[str, dict]:
    """Самое свежее событие по карточке среди «карточка» и «повтор» — для статуса строки."""
    latest: dict[str, dict] = {}
    for row in metrics.load_rows():
        if row.get("event") not in ("карточка", "повтор"):
            continue
        latest[str(row.get("card_id") or "")] = {
            "status": str(row.get("status") or ""),
            "error_type": str(row.get("error_type") or ""),
            "event": str(row.get("event") or ""),
            "ts": str(row.get("ts") or ""),
        }
    return latest


@app.get("/api/source")
def api_source() -> dict:
    """Счётчики источника: сколько товаров в базе парсера, сколько в работе и разобрано."""
    return importer.source_status()


@app.post("/api/import")
def api_import(request: ImportRequest) -> dict:
    journal.write(f"HTTP: /api/import запрошено карточек: {request.count} (mode={request.mode})")
    try:
        result = importer.import_cards(request.count, request.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except importer.ImporterError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    journal.write(
        f"HTTP: /api/import добавлено {result['added_count']} (просили {result['requested']}), "
        f"карточек всего {result['cards_total']}, доступно ещё {result['available_after']}"
    )
    return result


@app.post("/api/agenda/card")
def api_agenda_card(request: CardRequest) -> dict:
    """Повторить одну карточку: перегенерировать повестку и записать событие «повтор»."""
    journal.write(f"HTTP: /api/agenda/card повтор карточки {request.card_id}")
    try:
        result = agenda_feature.repeat_one(request.card_id)
    except llm.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    journal.write(f"HTTP: /api/agenda/card готово: {result['listing_id']} — {result['file']}")
    return result


@app.get("/api/photo")
def api_photo(u: str) -> Response:
    """Отдаём фото карточки через свой сервер: браузер не упирается в защиту Etsy от хотлинка."""
    if not u.startswith(("https://i.etsystatic.com/", "https://img.etsystatic.com/")):
        raise HTTPException(status_code=400, detail="Неподдерживаемый адрес картинки.")
    try:
        response = requests.get(
            u, timeout=20, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.etsy.com/"}
        )
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Картинка недоступна: {exc}") from exc
    if response.status_code != 200 or not response.content:
        raise HTTPException(status_code=502, detail="Картинка не загрузилась с площадки.")
    return Response(
        content=response.content,
        media_type=response.headers.get("content-type", "image/jpeg"),
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/progress")
def api_progress() -> dict:
    return progress.snapshot()


@app.get("/api/log")
def api_log(limit: int = 80) -> dict:
    return {"lines": journal.tail(max(1, min(200, limit)))}


@app.post("/api/verdict")
def api_verdict(request: VerdictRequest) -> dict:
    if not [i for i in request.ids if i.strip()]:
        raise HTTPException(status_code=400, detail="Выберите повестки для вердикта.")
    try:
        report, path = verdict_feature.build_verdict(request.ids)
    except llm.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    chosen = [i.strip() for i in request.ids if i.strip()]
    view = {item["id"]: item for item in agenda_feature.list_view()}
    short = ("id", "title", "связь", "сила", "решение", "card")
    return {
        "file": path.name,
        "ids": chosen,
        "report": report,
        "items": [{key: view[i][key] for key in short} for i in chosen if i in view],
        "skipped": [{key: view[i][key] for key in short}
                    for i in view if i not in chosen],
    }
