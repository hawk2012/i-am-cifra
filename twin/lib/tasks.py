"""Пакеты задач: tasks/*.toml — исполняемые сценарии двойника."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import read_toml

ROOT = Path(__file__).resolve().parents[2]
TASKS_DIR = ROOT / "tasks"


@dataclass
class Step:
    id: str
    title: str
    cmd: str
    mode: str = ""            # "" — наследует режим задачи
    timeout: int = 0          # 0 — таймаут политики
    expect: str = ""          # подстрока, ожидаемая в выводе (иначе предупреждение)
    allow_fail: bool = False  # шаг может завершиться с ошибкой и не валить прогон
    note: str = ""            # пояснение для отчёта (что делаем и зачем)


@dataclass
class Task:
    id: str
    title: str
    skill: str = ""
    description: str = ""
    mode: str = "read"
    stop_on_error: bool = False
    notes: str = ""
    steps: list[Step] = field(default_factory=list)
    path: Path | None = None

    @property
    def default_mode(self) -> str:
        return self.mode or "read"


def _load_task(path: Path) -> Task | None:
    try:
        raw = read_toml(path)
    except Exception:
        return None
    steps: list[Step] = []
    for i, st in enumerate(raw.get("step", []), start=1):
        cmd = str(st.get("cmd", "")).strip()
        if not cmd:
            continue
        steps.append(
            Step(
                id=str(st.get("id", f"step-{i}")),
                title=str(st.get("title", f"Шаг {i}")),
                cmd=cmd,
                mode=str(st.get("mode", "")),
                timeout=int(st.get("timeout", 0)),
                expect=str(st.get("expect", "")),
                allow_fail=bool(st.get("allow_fail", False)),
                note=str(st.get("note", "")),
            )
        )
    if not steps:
        return None
    return Task(
        id=str(raw.get("id", path.stem)),
        title=str(raw.get("title", path.stem)),
        skill=str(raw.get("skill", "")),
        description=str(raw.get("description", "")),
        mode=str(raw.get("mode", "read")),
        stop_on_error=bool(raw.get("stop_on_error", raw.get("mode", "read") == "change")),
        notes=str(raw.get("notes", "")),
        steps=steps,
        path=path,
    )


def list_tasks() -> list[Task]:
    out: list[Task] = []
    if not TASKS_DIR.exists():
        return out
    for p in sorted(TASKS_DIR.glob("*.toml")):
        t = _load_task(p)
        if t:
            out.append(t)
    return out


def get_task(task_id: str) -> Task | None:
    for t in list_tasks():
        if t.id == task_id:
            return t
    return None


def stats() -> dict[str, Any]:
    tasks = list_tasks()
    return {"count": len(tasks), "steps": sum(len(t.steps) for t in tasks)}