"""Единственная точка вызова LLM (DeepSeek). Ключ — только из .env."""
import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent.parent
load_dotenv(BASE / ".env")

API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"


class LLMError(RuntimeError):
    """Читаемая ошибка вызова LLM: показывается пользователю как есть."""


def call_deepseek(prompt: str, max_tokens: int = 800) -> str:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise LLMError(
            "DEEPSEEK_API_KEY не задан. Впиши ключ в .env файл проекта строкой "
            "DEEPSEEK_API_KEY=sk-... и перезапусти сервер."
        )
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    response = None
    for attempt in range(2):
        try:
            response = requests.post(API_URL, headers=headers, json=payload, timeout=120)
            break
        except requests.RequestException as exc:
            # сеть/таймаут: одна быстрая повторная попытка, потом понятная ошибка
            if attempt == 1:
                raise LLMError(f"DeepSeek недоступен: {exc}") from exc
            time.sleep(3)
    if response.status_code != 200:
        raise LLMError(f"DeepSeek вернул {response.status_code}: {response.text[:300]}")
    try:
        text = response.json()["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, ValueError) as exc:
        raise LLMError(f"Неожиданный ответ DeepSeek: {response.text[:300]}") from exc
    if not text:
        raise LLMError("DeepSeek вернул пустой ответ.")
    return text
