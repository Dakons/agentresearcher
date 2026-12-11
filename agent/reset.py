"""Обнуление выборки: карточки, повестки и вердикт. Демо-карточки по умолчанию остаются.

Журнал метрик и сводка по умолчанию не удаляются: история прогонов нужна дашборду.
"""
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CARDS = BASE / "data" / "cards"
AGENDAS = BASE / "data" / "agendas"
VERDICTS = BASE / "data" / "verdicts"
METRICS = BASE / "data" / "metrics"
LOG = METRICS / "log.jsonl"
SUMMARY = METRICS / "summary.json"

DEMO_PREFIX = "demo_"


def reset(cards: bool = True, agendas: bool = True, verdicts: bool = True,
          include_demo: bool = False, metrics: bool = False) -> dict:
    """Удаляет выбранное и возвращает, что именно удалено и что осталось."""
    removed_cards, kept_demo = 0, 0
    if cards:
        for path in sorted(CARDS.glob("*.json")):
            if path.name.startswith(DEMO_PREFIX) and not include_demo:
                kept_demo += 1
                continue
            path.unlink(missing_ok=True)
            removed_cards += 1
    else:
        kept_demo = len(list(CARDS.glob(f"{DEMO_PREFIX}*.json")))

    removed_agendas = 0
    if agendas:
        for path in sorted(AGENDAS.glob("*.md")):
            path.unlink(missing_ok=True)
            removed_agendas += 1

    removed_verdict = 0
    if verdicts:
        for path in sorted(VERDICTS.glob("*.md")):
            path.unlink(missing_ok=True)
            removed_verdict += 1

    metrics_files: list[str] = []
    if metrics:
        for path in (LOG, SUMMARY):
            if path.exists():
                path.unlink()
                metrics_files.append(path.name)

    return {
        "removed_cards": removed_cards,
        "kept_demo": kept_demo,
        "removed_agendas": removed_agendas,
        "removed_verdict_files": removed_verdict,
        "metrics_deleted": metrics_files,
        "cards_total": len(list(CARDS.glob("*.json"))),
        "agendas_total": len(list(AGENDAS.glob("*.md"))),
    }
