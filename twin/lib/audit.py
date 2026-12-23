"""Журнал действий двойника (JSONL) с маскированием секретов."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .policy import redact


def new_run_id() -> str:
    """Идентификатор прогона: дата-время + короткий случайный суффикс."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def _redact_patterns(policy: Any) -> list[str]:
    return list(policy.raw.get("audit", {}).get("redact_patterns", []))


def scrub(policy: Any, text: str) -> str:
    """Вырезает секреты и обрезает слишком длинный вывод."""
    if not text:
        return ""
    out = redact(text, _redact_patterns(policy))
    limit = policy.max_output
    if len(out) > limit:
        out = out[:limit] + f"\n… [обрезано, всего {len(text)} символов]"
    return out


def append(policy: Any, record: dict[str, Any]) -> Path:
    """Дописывает запись в журнал. Никогда не бросает исключение наружу."""
    path: Path = policy.audit_file
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = dict(record)
    rec.setdefault("ts", datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"))
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass
    return path


def load(policy: Any, limit: int | None = None) -> list[dict[str, Any]]:
    path: Path = policy.audit_file
    if not path.exists():
        return []
    items: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    if limit:
        items = items[-limit:]
    return items


def find_run(policy: Any, run_id: str) -> list[dict[str, Any]]:
    return [r for r in load(policy) if r.get("run_id") == run_id]


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def clean_output(text: str) -> str:
    """Убирает ANSI-последовательности и хвостовые пробелы."""
    if not text:
        return ""
    return _ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n").rstrip()