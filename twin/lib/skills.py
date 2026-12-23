"""Реестр навыков: skills/<имя>/SKILL.md (формат Agent Skills)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = ROOT / "skills"


@dataclass
class Skill:
    name: str
    description: str
    path: Path
    owner: str = ""
    lines: int = 0
    body: str = ""

    @property
    def title(self) -> str:
        m = re.search(r"^#\s+(.+)$", self.body, flags=re.MULTILINE)
        return m.group(1).strip() if m else self.name


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Минимальный парсер YAML-фронтматтера (name/description/owner/...)."""
    meta: dict[str, str] = {}
    if not text.startswith("---"):
        return meta, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return meta, text
    raw, body = parts[1], parts[2].lstrip("\n")
    current_key = ""
    for line in raw.splitlines():
        if not line.strip():
            continue
        if line.startswith(" ") and current_key:
            meta[current_key] = (meta[current_key] + " " + line.strip()).strip()
            continue
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if m:
            current_key = m.group(1).strip()
            meta[current_key] = m.group(2).strip().strip('"').strip("'")
    return meta, body


def _load_one(path: Path) -> Skill | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    meta, body = _parse_frontmatter(text)
    name = meta.get("name") or path.parent.name
    return Skill(
        name=name,
        description=meta.get("description", ""),
        path=path,
        owner=meta.get("owner", ""),
        lines=len(text.splitlines()),
        body=body,
    )


def list_skills() -> list[Skill]:
    """Все навыки: каталоги с SKILL.md и (на переходный период) одиночные *.md."""
    out: dict[str, Skill] = {}
    if not SKILLS_DIR.exists():
        return []
    for p in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        s = _load_one(p)
        if s:
            out[s.name] = s
    for p in sorted(SKILLS_DIR.glob("*.md")):
        s = _load_one(p)
        if s and s.name not in out:
            out[s.name] = s
    return sorted(out.values(), key=lambda s: s.name)


def get_skill(name: str) -> Skill | None:
    for s in list_skills():
        if s.name == name:
            return s
    return None


def search(query: str) -> list[Skill]:
    q = query.lower().strip()
    if not q:
        return list_skills()
    words = q.split()
    hits: list[tuple[int, Skill]] = []
    for s in list_skills():
        hay = (s.name + " " + s.description + " " + s.title).lower()
        score = sum(1 for w in words if w in hay)
        if score:
            hits.append((score, s))
    hits.sort(key=lambda x: (-x[0], x[1].name))
    return [s for _, s in hits]


def validate() -> list[str]:
    """Проверка соответствия спецификации Agent Skills. Возвращает список проблем."""
    problems: list[str] = []
    for p in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        s = _load_one(p)
        if not s:
            problems.append(f"{p}: не читается")
            continue
        if not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", s.name):
            problems.append(f"{s.name}: имя должно быть lowercase с дефисами")
        if len(s.name) > 64:
            problems.append(f"{s.name}: имя длиннее 64 символов")
        if s.name != p.parent.name:
            problems.append(f"{s.name}: name не совпадает с именем каталога {p.parent.name}")
        if not s.description:
            problems.append(f"{s.name}: нет description")
        elif len(s.description) > 1024:
            problems.append(f"{s.name}: description длиннее 1024 символов")
        if s.lines > 500:
            problems.append(f"{s.name}: {s.lines} строк (>500) — вынесите детали в references/")
    return problems


def stats() -> dict[str, Any]:
    skills = list_skills()
    return {
        "count": len(skills),
        "lines": sum(s.lines for s in skills),
        "chars": sum(len(s.body) for s in skills),
    }