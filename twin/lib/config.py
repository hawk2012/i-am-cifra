"""Загрузка конфигурации двойника: inventory (цели) и policy (правила)."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Корень проекта: .../i_am_cifra  (файл лежит в twin/lib/config.py)
ROOT = Path(__file__).resolve().parents[2]
TWIN_DIR = ROOT / "twin"
CONFIG_DIR = TWIN_DIR / "config"


def _expand(value: str) -> str:
    return os.path.expandvars(os.path.expanduser(str(value)))


def read_toml(path: Path) -> dict[str, Any]:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


@dataclass
class Target:
    id: str
    name: str
    contour: str
    tier: int = 2
    transport: str = "ssh"
    host: str = ""
    port: int = 22
    user: str = ""
    key_file: str = ""
    sudo: str = ""
    allowed_modes: list[str] = field(default_factory=lambda: ["read", "change"])
    tags: list[str] = field(default_factory=list)
    notes: str = ""
    enabled: bool = True

    @property
    def label(self) -> str:
        return f"{self.id} — {self.name} [{self.contour}]"

    @property
    def is_ssh(self) -> bool:
        return self.transport == "ssh"

    def resolve_key(self) -> str:
        return _expand(self.key_file) if self.key_file else ""


class InventoryError(RuntimeError):
    pass


@dataclass
class Inventory:
    targets: dict[str, Target]
    path: Path | None = None

    def get(self, target_id: str) -> Target:
        try:
            return self.targets[target_id]
        except KeyError:
            known = ", ".join(sorted(self.targets)) or "нет целей"
            raise InventoryError(
                f"Цель '{target_id}' не найдена в inventory. Доступные: {known}"
            ) from None

    def enabled(self) -> list[Target]:
        return [t for t in self.targets.values() if t.enabled]

    def filter(self, contour: str | None = None, tag: str | None = None) -> list[Target]:
        out = list(self.targets.values())
        if contour:
            out = [t for t in out if t.contour == contour]
        if tag:
            out = [t for t in out if tag in t.tags]
        return out


def load_inventory(path: Path | None = None) -> Inventory:
    path = path or (CONFIG_DIR / "inventory.toml")
    if not path.exists():
        raise InventoryError(
            f"Не найден {path}.\n"
            "Скопируйте шаблон: twin/config/inventory.example.toml -> twin/config/inventory.toml\n"
            "или выполните: python twin/twin.py init"
        )
    raw = read_toml(path)
    defaults = raw.get("defaults", {})
    targets: dict[str, Target] = {}
    for item in raw.get("target", []):
        merged = {**defaults, **item}
        t = Target(
            id=str(merged["id"]),
            name=str(merged.get("name", merged["id"])),
            contour=str(merged.get("contour", "lab")),
            tier=int(merged.get("tier", 2)),
            transport=str(merged.get("transport", "ssh")),
            host=str(merged.get("host", "")),
            port=int(merged.get("port", 22)),
            user=str(merged.get("user", "")),
            key_file=str(merged.get("key_file", "")),
            sudo=str(merged.get("sudo", "")),
            allowed_modes=list(merged.get("allowed_modes", ["read", "change"])),
            tags=list(merged.get("tags", [])),
            notes=str(merged.get("notes", "")),
            enabled=bool(merged.get("enabled", True)),
        )
        if t.id in targets:
            raise InventoryError(f"Дублирующийся id цели: {t.id}")
        targets[t.id] = t
    return Inventory(targets=targets, path=path)


@dataclass
class ToolSpec:
    name: str
    purpose: str
    manager: str
    install: str
    critical: bool = False


@dataclass
class Policy:
    raw: dict[str, Any]
    path: Path | None = None

    # --- общие настройки -------------------------------------------
    @property
    def default_mode(self) -> str:
        return self.raw.get("default", {}).get("mode", "read")

    @property
    def default_timeout(self) -> int:
        return int(self.raw.get("default", {}).get("timeout_sec", 900))

    @property
    def dry_run(self) -> bool:
        return bool(self.raw.get("default", {}).get("dry_run", True))

    @property
    def ssh(self) -> dict[str, Any]:
        return self.raw.get("ssh", {})

    @property
    def signature(self) -> str:
        return self.raw.get("report", {}).get("signature", "Михаил Губин")

    @property
    def report_dir(self) -> Path:
        return ROOT / self.raw.get("report", {}).get("dir", "reports")

    @property
    def audit_file(self) -> Path:
        rel = self.raw.get("audit", {}).get("file", "twin/audit/runs.jsonl")
        return ROOT / rel

    @property
    def max_output(self) -> int:
        return int(self.raw.get("audit", {}).get("max_output_chars", 20000))

    # --- контуры ----------------------------------------------------
    def contour(self, name: str) -> dict[str, Any]:
        c = self.raw.get("contour", {}).get(name)
        if c is None:
            return {
                "title": name,
                "allowed_modes": ["read"],
                "require_confirm": True,
                "require_window": False,
                "require_backup": True,
            }
        return c

    # --- окна работ -------------------------------------------------
    def prod_window_state(self, now=None) -> tuple[bool, str]:
        """(открыто ли окно, человекочитаемое пояснение)."""
        from datetime import datetime, time as dtime
        from zoneinfo import ZoneInfo

        win = self.raw.get("prod_window", {})
        if not win.get("enabled", False):
            return True, "Окно работ отключено политикой (prod_window.enabled=false)"

        tz_name = win.get("timezone", "UTC")
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = None
        current = now.astimezone(tz) if (now and tz) else (now or datetime.now(tz))
        if current is None:
            current = datetime.now()

        wd = current.weekday()
        hm = current.time()
        slots = win.get("slot", [])
        for slot in slots:
            if int(slot.get("weekday", -1)) != wd:
                continue
            sh, sm = (int(x) for x in str(slot.get("start", "00:00")).split(":"))
            eh, em = (int(x) for x in str(slot.get("end", "00:00")).split(":"))
            start, end = dtime(sh, sm), dtime(eh, em)
            inside = (start <= hm <= end) if start <= end else (hm >= start or hm <= end)
            if inside:
                return True, (
                    f"Окно работ открыто: {current:%Y-%m-%d %H:%M} ({tz_name}), "
                    f"слот {slot.get('start')}–{slot.get('end')} ({slot.get('note', '')})"
                )
        slots_txt = (
            ", ".join(
                f"день {s.get('weekday')} {s.get('start')}–{s.get('end')}" for s in slots
            )
            if slots
            else "слоты не заданы"
        )
        return False, (
            f"Окно работ ЗАКРЫТО: сейчас {current:%Y-%m-%d %H:%M} ({tz_name}, день {wd}). "
            f"Разрешённые слоты: {slots_txt}"
        )

    # --- запреты ----------------------------------------------------
    def deny_rules(self) -> list[tuple[str, str, str]]:
        return [
            (str(d.get("id", "deny")), str(d.get("pattern", "")), str(d.get("reason", "")))
            for d in self.raw.get("deny", [])
        ]

    # --- разрешённые read-команды -----------------------------------
    def read_prefixes(self) -> list[str]:
        return list(self.raw.get("allow_read", {}).get("prefixes", []))

    # --- инструменты ------------------------------------------------
    def tools(self) -> list[ToolSpec]:
        out = []
        for t in self.raw.get("tool", []):
            out.append(
                ToolSpec(
                    name=str(t.get("name", "")),
                    purpose=str(t.get("purpose", "")),
                    manager=str(t.get("manager", "")),
                    install=str(t.get("install", "")),
                    critical=bool(t.get("critical", False)),
                )
            )
        return out


def load_policy(path: Path | None = None) -> Policy:
    path = path or (CONFIG_DIR / "policy.toml")
    if not path.exists():
        raise FileNotFoundError(f"Не найден файл политики: {path}")
    return Policy(raw=read_toml(path), path=path)


def find_inventory_path() -> Path:
    """Ищет inventory.toml, затем inventory.example.toml."""
    real = CONFIG_DIR / "inventory.toml"
    if real.exists():
        return real
    return CONFIG_DIR / "inventory.example.toml"