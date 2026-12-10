"""Фича 1 — Запросы: тема (рус.) -> список поисковых запросов."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from agent import llm
from agent import journal

DATA_QUERIES = Path(__file__).resolve().parent.parent / "data" / "queries"
MAX_QUERIES = 10

PROMPT = """Ты помогаешь искать товары на западных маркетплейсах (Etsy и подобные).

Тема: {topic}

Составь от 6 до 10 поисковых запросов на английском языке (не больше 10), которыми эту тему ищут покупатели
на западном рынке: разные формулировки, синонимы, уточнения (материал, назначение, аудитория).

Верни ТОЛЬКО JSON-массив строк, без пояснений и без markdown. Пример:
["query one", "query two"]"""


def generate_queries(topic: str) -> tuple[list[str], Path]:
    topic = " ".join(str(topic or "").split())
    if not topic:
        raise llm.LLMError("Тема пустая — впиши пару слов о товаре.")
    journal.write(f"Запросы: тема «{topic}» — отправляю в DeepSeek")
    raw = llm.call_deepseek(PROMPT.format(topic=topic))
    queries = _parse_queries(raw)
    if not queries:
        journal.write("Запросы: DeepSeek не вернул списка")
        raise llm.LLMError(f"DeepSeek не вернул ни одного запроса. Ответ: {raw[:300]}")
    if len(queries) > MAX_QUERIES:
        journal.write(f"Запросы: пришло {len(queries)}, оставляю первые {MAX_QUERIES}")
        queries = queries[:MAX_QUERIES]
    journal.write(f"Запросы: готово, {len(queries)} шт.")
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
