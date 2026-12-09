"""Фича 1 — Запросы: тема (рус.) -> список поисковых запросов."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from agent import llm

DATA_QUERIES = Path(__file__).resolve().parent.parent / "data" / "queries"

PROMPT = """Ты помогаешь искать товары на западных маркетплейсах (Etsy и подобные).

Тема: {topic}

Составь 8 поисковых запросов на английском языке, которыми эту тему ищут покупатели
на западном рынке: разные формулировки, синонимы, уточнения (материал, назначение, аудитория).

Верни ТОЛЬКО JSON-массив строк, без пояснений и без markdown. Пример:
["query one", "query two"]"""


def generate_queries(topic: str) -> tuple[list[str], Path]:
    raw = llm.call_deepseek(PROMPT.format(topic=topic))
    queries = _parse_queries(raw)
    if not queries:
        raise llm.LLMError(f"DeepSeek не вернул ни одного запроса. Ответ: {raw[:300]}")
    created = datetime.now(timezone.utc)
    DATA_QUERIES.mkdir(parents=True, exist_ok=True)
    path = DATA_QUERIES / f"queries_{created.strftime('%Y%m%dT%H%M%S')}.json"
    path.write_text(
        json.dumps(
            {"topic": topic, "queries": queries, "created_at": created.isoformat()},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return queries, path


def _parse_queries(raw: str) -> list[str]:
    match = re.search(r"\[.*\]", raw, re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, list):
                return [str(item).strip() for item in data if str(item).strip()]
        except json.JSONDecodeError:
            pass
    lines = [re.sub(r"^[\s\-\*\d\.\)]+", "", line).strip(' "') for line in raw.splitlines()]
    return [line for line in lines if line and not line.endswith(":")]
