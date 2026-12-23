"""Проверки политики: запреты, режимы, окна работ, маскирование секретов."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class Decision:
    allowed: bool
    reason: str = ""
    rule_id: str = ""

    def __bool__(self) -> bool:  # удобно в if
        return self.allowed


# --------------------------------------------------------------------------
# Разбор составной shell-команды на сегменты (учитывает кавычки)
# --------------------------------------------------------------------------
_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")


def split_segments(cmd: str) -> list[str]:
    """Делит команду по &&, ||, ;, | вне одинарных/двойных кавычек."""
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if quote:
            buf.append(ch)
            if ch == quote and (i == 0 or cmd[i - 1] != "\\"):
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        two = cmd[i : i + 2]
        if two in ("&&", "||"):
            segments.append("".join(buf).strip())
            buf = []
            i += 2
            continue
        if ch in (";", "|"):
            segments.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return [s for s in segments if s]


def _strip_assignments(seg: str) -> str:
    """Убирает ведущие VAR=value и sudo."""
    s = seg.strip()
    while True:
        m = re.match(r"^[A-Za-z_][A-Za-z0-9_]*=\S*\s+", s)
        if m:
            s = s[m.end() :]
            continue
        if s.startswith("sudo "):
            s = s[5:].lstrip()
            continue
        break
    return s


# --------------------------------------------------------------------------
# Проверка команды на запреты и на режим read
# --------------------------------------------------------------------------
def check_command(policy: Any, cmd: str, mode: str) -> Decision:
    """Проверяет команду: запреты (deny) + белый список для режима read."""
    if not cmd or not cmd.strip():
        return Decision(False, "Пустая команда", "empty")

    for rule_id, pattern, reason in policy.deny_rules():
        try:
            if re.search(pattern, cmd, flags=re.IGNORECASE | re.MULTILINE):
                return Decision(
                    False,
                    f"Запрещено политикой ({rule_id}): {reason}",
                    rule_id,
                )
        except re.error as exc:  # кривое правило не должно открывать доступ
            return Decision(False, f"Ошибка в правиле deny '{rule_id}': {exc}", "policy-error")

    if mode == "read":
        prefixes = policy.read_prefixes()
        bad: list[str] = []
        for seg in split_segments(cmd):
            clean = _strip_assignments(seg)
            if not any(clean.startswith(p) for p in prefixes):
                bad.append(seg)
        if bad:
            return Decision(
                False,
                "Режим read: команда вне разрешённого списка диагностики: "
                + "; ".join(bad[:3])
                + ". Нужен --mode change или добавление префикса в allow_read.",
                "read-not-allowed",
            )
    return Decision(True, "OK")


# --------------------------------------------------------------------------
# Цели-заглушки («рыба») в inventory
# --------------------------------------------------------------------------
PLACEHOLDER_MARKER = "REPLACE_ME"

# Поля цели, в которых маркер означает «ещё не заменили на реальное значение»
_PLACEHOLDER_FIELDS = ("host", "user", "key_file")


def placeholder_fields(target: Any) -> list[str]:
    """Поля цели, которые всё ещё содержат маркер заглушки REPLACE_ME."""
    bad: list[str] = []
    for name in _PLACEHOLDER_FIELDS:
        value = str(getattr(target, name, "") or "")
        if PLACEHOLDER_MARKER in value:
            bad.append(name)
    return bad


# --------------------------------------------------------------------------
# Право работать с конкретной целью в конкретном режиме
# --------------------------------------------------------------------------
def evaluate_target(
    policy: Any,
    target: Any,
    mode: str,
    *,
    confirm: bool = False,
    ticket: str = "",
    backup_done: bool = False,
    now: datetime | None = None,
) -> Decision:
    """Проверяет контурные требования: режим, подтверждение, окно, бэкап."""
    stub = placeholder_fields(target)
    if stub:
        return Decision(
            False,
            f"Цель '{target.id}' — заглушка (рыба): поля {', '.join(stub)} содержат маркер "
            f"{PLACEHOLDER_MARKER}. Замените их на реальные значения и включите цель.",
            "target-placeholder",
        )

    if not target.enabled:
        return Decision(False, f"Цель '{target.id}' отключена в inventory (enabled=false)", "target-disabled")

    contour = policy.contour(target.contour)

    allowed_modes = set(contour.get("allowed_modes", ["read"])) & set(target.allowed_modes or ["read"])
    if mode not in allowed_modes:
        return Decision(
            False,
            f"Режим '{mode}' запрещён для цели '{target.id}' (контур {target.contour}). "
            f"Разрешено: {', '.join(sorted(allowed_modes)) or 'нет'}",
            "mode-not-allowed",
        )

    if mode == "change":
        if contour.get("require_window", False):
            opened, why = policy.prod_window_state(now)
            if not opened:
                return Decision(False, why, "window-closed")
        if contour.get("require_confirm", False) and not confirm:
            return Decision(
                False,
                f"Контур '{target.contour}' требует явного подтверждения: добавьте --yes "
                f"(и --ticket <номер> для журнала работ)",
                "confirm-required",
            )
        if contour.get("require_backup", False) and not backup_done:
            return Decision(
                False,
                f"Контур '{target.contour}' требует бэкап до изменения: добавьте --backup-done "
                f"после того, как бэкап снят и проверен",
                "backup-required",
            )
        if contour.get("require_window", False) and not ticket:
            return Decision(
                False,
                "Для работ в prod укажите --ticket <номер задачи/окна> — попадёт в аудит-журнал",
                "ticket-required",
            )
    return Decision(True, "OK")


# --------------------------------------------------------------------------
# Маскирование секретов в командах и выводе
# --------------------------------------------------------------------------
def redact(text: str, patterns: list[str]) -> str:
    if not text:
        return text
    out = text
    for pat in patterns:
        try:
            out = re.sub(pat, lambda m: _mask_match(m), out)
        except re.error:
            continue
    return out


def _mask_match(m: re.Match) -> str:
    s = m.group(0)
    if "BEGIN" in s and "PRIVATE KEY" in s:
        return "-----BEGIN PRIVATE KEY----- <скрыто> -----END PRIVATE KEY-----"
    if "=" in s or ":" in s:
        sep = "=" if "=" in s else ":"
        head = s.split(sep, 1)[0]
        return f"{head}{sep} ***"
    return "***"


def mask_value(value: str) -> str:
    """Маскирует значение целиком, оставляя длину (для аудита)."""
    if not value:
        return value
    if len(value) <= 4:
        return "***"
    return value[:2] + "***" + value[-2:]