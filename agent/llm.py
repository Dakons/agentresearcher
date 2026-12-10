"""Единственная точка вызова LLM (DeepSeek). Ключ — только из .env."""
import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

from agent import journal

BASE = Path(__file__).resolve().parent.parent
load_dotenv(BASE / ".env")

API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"
REQUEST_TIMEOUT = (10, 90)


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
    started = time.monotonic()
    journal.write(f"LLM: старт, промпт {len(prompt)} симв., max_tokens={max_tokens}")
    response = None
    for attempt in range(2):
        try:
            response = requests.post(
                API_URL, headers=headers, json=payload, timeout=REQUEST_TIMEOUT
            )
            break
        except requests.RequestException as exc:
            # сеть/таймаут: одна быстрая повторная попытка, потом понятная ошибка
            if attempt == 1:
                spent = time.monotonic() - started
                journal.write(f"LLM: ошибка за {spent:.1f} с — {exc}")
                raise LLMError(
                    f"DeepSeek не ответил за {spent:.0f} с ({exc}). Проверь сеть и ключ, "
                    "затем повтори запуск."
                ) from exc
            journal.write(f"LLM: сбой сети ({exc}), повтор через 3 с")
            time.sleep(3)
    if response.status_code != 200:
        spent = time.monotonic() - started
        journal.write(f"LLM: HTTP {response.status_code} за {spent:.1f} с")
        raise LLMError(f"DeepSeek вернул {response.status_code}: {response.text[:300]}")
    try:
        text = response.json()["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, ValueError) as exc:
        journal.write("LLM: неожиданный формат ответа")
        raise LLMError(f"Неожиданный ответ DeepSeek: {response.text[:300]}") from exc
    if not text:
        journal.write("LLM: пустой ответ")
        raise LLMError("DeepSeek вернул пустой ответ.")
    journal.write(f"LLM: готово за {time.monotonic() - started:.1f} с, ответ {len(text)} симв.")
    return text
