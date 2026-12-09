"""FastAPI: маршруты + раздача одной страницы."""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from agent import agenda as agenda_feature
from agent import llm
from agent import progress
from agent import queries as queries_feature
from agent import verdict as verdict_feature

BASE = Path(__file__).resolve().parent
app = FastAPI(title="ДЗ2 агент")


class TopicRequest(BaseModel):
    topic: str = ""


class VerdictRequest(BaseModel):
    ids: list[str] = []


@app.get("/")
def index() -> FileResponse:
    return FileResponse(BASE / "static" / "index.html")


@app.post("/api/queries")
def api_queries(request: TopicRequest) -> dict:
    topic = request.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="Введите тему.")
    try:
        queries, path = queries_feature.generate_queries(topic)
    except llm.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"topic": topic, "queries": queries, "file": path.name}


@app.post("/api/agenda")
def api_agenda() -> dict:
    try:
        results = agenda_feature.generate_all()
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


@app.get("/api/agendas")
def api_agendas() -> dict:
    items = agenda_feature.list_view()
    return {"count": len(items), "agendas": items}


@app.get("/api/progress")
def api_progress() -> dict:
    return progress.snapshot()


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
