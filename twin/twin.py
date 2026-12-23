#!/usr/bin/env python
"""Цифровой двойник Губина М.С. — оркестратор.

Запуск:
    python twin/twin.py init
    python twin/twin.py doctor [--install]
    python twin/twin.py targets
    python twin/twin.py skills
    python twin/twin.py tasks
    python twin/twin.py run <задача> --target <id> [--mode change --yes --ticket ... --backup-done]
    python twin/twin.py exec --target <id> --cmd "..."
    python twin/twin.py audit [--limit N] [--html]
    python twin/twin.py report <run-id>
    python twin/twin.py selftest

Подпись: Михаил Губин
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import replace as dc_replace
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from lib import audit as audit_mod  # noqa: E402
from lib import policy as policy_mod  # noqa: E402
from lib import report as report_mod  # noqa: E402
from lib import runner as runner_mod  # noqa: E402
from lib import skills as skills_mod  # noqa: E402
from lib import tasks as tasks_mod  # noqa: E402
from lib.config import (  # noqa: E402
    CONFIG_DIR,
    ROOT as PROJECT_ROOT,
    find_inventory_path,
    load_inventory,
    load_policy,
)

C_OK = "\033[92m"
C_FAIL = "\033[91m"
C_WARN = "\033[93m"
C_DIM = "\033[90m"
C_B = "\033[1m"
C_END = "\033[0m"


def _p(text: str = "") -> None:
    print(text)


def _ok(text: str) -> str:
    return f"{C_OK}{text}{C_END}"


def _fail(text: str) -> str:
    return f"{C_FAIL}{text}{C_END}"


def _warn(text: str) -> str:
    return f"{C_WARN}{text}{C_END}"


# Каталоги Git for Windows: там лежат openssl и unix-утилиты, которых нет в PATH
_GIT_BIN_DIRS = (
    r"C:\Program Files\Git\usr\bin",
    r"C:\Program Files\Git\mingw64\bin",
    r"C:\Program Files\Git\ucrt64\bin",
    r"C:\Program Files (x86)\Git\usr\bin",
    r"C:\Program Files (x86)\Git\mingw64\bin",
)


def _registry_user_path_dirs() -> list[str]:
    """Каталоги из пользовательского PATH в реестре Windows.

    Нужно, когда инструмент только что установлен и текущая консоль ещё
    не получила обновлённый PATH.
    """
    dirs: list[str] = []
    try:
        import winreg  # только Windows
    except Exception:
        return dirs
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            raw, _ = winreg.QueryValueEx(key, "Path")
        for part in str(raw).split(";"):
            part = part.strip()
            if part:
                dirs.append(part)
    except Exception:
        pass
    return dirs


def _find_tool(name: str) -> str | None:
    """Ищем инструмент: PATH, затем каталоги Git и пользовательский PATH из реестра."""
    found = shutil.which(name)
    if found:
        return found
    exts = ("", ".exe", ".cmd", ".bat")
    for d in list(_GIT_BIN_DIRS) + _registry_user_path_dirs():
        base = Path(d)
        if not base.is_dir():
            continue
        for ext in exts:
            candidate = base / f"{name}{ext}"
            if candidate.is_file():
                return str(candidate)
    return None


# ==========================================================================
# init
# ==========================================================================
def cmd_init(_args) -> int:
    src = CONFIG_DIR / "inventory.example.toml"
    dst = CONFIG_DIR / "inventory.toml"
    if not src.exists():
        _p(_fail(f"Нет шаблона: {src}"))
        return 1
    if dst.exists():
        _p(_warn(f"Файл уже существует: {dst}"))
        _p("Ничего не меняю. Удалите его вручную, если нужно пересоздать.")
        return 0
    shutil.copyfile(src, dst)
    _p(_ok(f"Создан {dst}"))
    _p("Дальше: заполните свои цели (раскомментируйте блоки в файле) и выполните:")
    _p("    python twin/twin.py doctor")
    _p("    python twin/twin.py targets")
    return 0


# ==========================================================================
# doctor
# ==========================================================================
def cmd_doctor(args) -> int:
    policy = load_policy()
    problems = 0
    _p(f"{C_B}Проверка окружения цифрового двойника{C_END} ({policy.signature})")
    _p("")

    # --- инструменты -----------------------------------------------------
    _p(f"{C_B}Инструменты{C_END}")
    missing: list = []
    for tool in policy.tools():
        found = _find_tool(tool.name)
        if tool.name == "powershell" and not found:
            found = shutil.which("pwsh")
        if found:
            _p(f"  {_ok('OK')}   {tool.name:<12} {tool.purpose}")
        else:
            mark = _fail("НЕТ ") if tool.critical else _warn("нет ")
            _p(f"  {mark} {tool.name:<12} {tool.purpose}")
            missing.append(tool)
            if tool.critical:
                problems += 1

    if missing and args.install:
        _p("")
        _p(f"{C_B}Установка отсутствующих инструментов{C_END}")
        for tool in missing:
            if not tool.install:
                _p(f"  {tool.name}: автоустановка не предусмотрена ({tool.manager})")
                continue
            _p(f"  {tool.name}: {tool.install}")
            try:
                res = subprocess.run(tool.install, shell=True, timeout=1800)
                _p(f"    -> rc={res.returncode}")
            except Exception as exc:
                _p(f"    -> ошибка: {exc}")
    elif missing:
        _p("")
        _p("  Установить отсутствующие:  python twin/twin.py doctor --install")
        _p("  (или вручную — команды указаны в twin/config/policy.toml, раздел [[tool]])")

    # --- конфигурация ----------------------------------------------------
    _p("")
    _p(f"{C_B}Конфигурация{C_END}")
    _p(f"  {_ok('OK')}   policy.toml      {policy.path}")
    inv_path = find_inventory_path()
    is_example = inv_path.name == "inventory.example.toml"
    try:
        inv = load_inventory(inv_path)
        cnt = len(inv.targets)
        en = len(inv.enabled())
        if is_example:
            _p(f"  {_warn('шаб.')} inventory        {inv_path.name}: целей {cnt}, включено {en}")
            _p("        -> реальный файл: python twin/twin.py init, затем заполнить twin/config/inventory.toml")
        else:
            _p(f"  {_ok('OK')}   inventory        {inv_path.name}: целей {cnt}, включено {en}")
    except Exception as exc:
        _p(f"  {_fail('ОШБ')} inventory        {exc}")
        problems += 1

    # --- навыки ----------------------------------------------------------
    _p("")
    _p(f"{C_B}Навыки и задачи{C_END}")
    sk = skills_mod.list_skills()
    st = skills_mod.stats()
    _p(f"  {_ok('OK')}   навыков: {st['count']} ({st['lines']} строк)")
    sk_problems = skills_mod.validate()
    if sk_problems:
        for pr in sk_problems:
            _p(f"  {_warn('препр.')} {pr}")
    tasks = tasks_mod.list_tasks()
    _p(f"  {_ok('OK')}   пакетов задач: {len(tasks)} ({tasks_mod.stats()['steps']} шагов)")

    # --- каталоги --------------------------------------------------------
    _p("")
    _p(f"{C_B}Каталоги{C_END}")
    for d in (policy.report_dir, policy.audit_file.parent):
        d.mkdir(parents=True, exist_ok=True)
        _p(f"  {_ok('OK')}   {d}")

    _p("")
    if problems:
        _p(_fail(f"Проблем: {problems}. Исправьте критичные и повторите doctor."))
        return 1
    _p(_ok("Готов к работе."))
    return 0


# ==========================================================================
# targets / skills / tasks
# ==========================================================================
def cmd_targets(args) -> int:
    inv = load_inventory(find_inventory_path())
    items = inv.filter(contour=args.contour, tag=args.tag)
    if not items:
        _p("Целей нет.")
        return 0
    _p(f"{C_B}Цели ({len(items)}){C_END}")
    for t in items:
        state = _ok("вкл") if t.enabled else _fail("выкл")
        if policy_mod.placeholder_fields(t):
            state += _warn(" рыба")
        _p(f"  {t.id:<22} {state}  {t.contour:<8} tier{t.tier}  {t.transport:<5}  {t.host or '—'}:{t.port}  {t.name}")
        if t.notes:
            _p(f"  {'':<22} {C_DIM}{t.notes}{C_END}")
    return 0


def cmd_skills(args) -> int:
    if args.query:
        items = skills_mod.search(args.query)
    else:
        items = skills_mod.list_skills()
    if args.json:
        _p(json.dumps(
            [{"name": s.name, "description": s.description, "title": s.title, "lines": s.lines} for s in items],
            ensure_ascii=False, indent=2,
        ))
        return 0
    if not items:
        _p("Навыки не найдены.")
        return 0
    _p(f"{C_B}Навыки ({len(items)}){C_END}")
    for s in items:
        _p(f"  {C_B}{s.name}{C_END}")
        _p(f"    {s.description}")
    return 0


def cmd_skill(args) -> int:
    s = skills_mod.get_skill(args.name)
    if not s:
        _p(_fail(f"Навык '{args.name}' не найден."))
        _p("Список: python twin/twin.py skills")
        return 1
    _p(s.body if s.body else s.path.read_text(encoding="utf-8", errors="replace"))
    return 0


def cmd_tasks(args) -> int:
    items = tasks_mod.list_tasks()
    if not items:
        _p("Пакеты задач не найдены.")
        return 0
    _p(f"{C_B}Пакеты задач ({len(items)}){C_END}")
    for t in items:
        _p(f"  {C_B}{t.id}{C_END}  [{t.default_mode}]  {t.title}")
        if t.description:
            _p(f"    {t.description}")
        _p(f"    {C_DIM}шагов: {len(t.steps)}, навык: {t.skill or '—'}{C_END}")
    return 0


# ==========================================================================
# run / exec
# ==========================================================================
def _target_card(target) -> dict:
    return {
        "id": target.id,
        "name": target.name,
        "contour": target.contour,
        "transport": target.transport,
        "host": target.host,
        "user": target.user,
    }


def _substitute(text: str, variables: dict[str, str]) -> str:
    out = text
    for k, v in variables.items():
        out = out.replace("{{" + k + "}}", v)
    return out


def _execute_run(
    *,
    policy,
    target,
    task,
    mode: str,
    confirm: bool,
    ticket: str,
    backup_done: bool,
    variables: dict[str, str],
    make_report: bool,
) -> tuple[int, dict]:
    run_id = audit_mod.new_run_id()
    started = datetime.now()
    started_iso = started.isoformat(timespec="seconds")
    t0 = time.monotonic()

    run = {
        "run_id": run_id,
        "task_id": task.id,
        "title": task.title,
        "skill": task.skill,
        "target": _target_card(target),
        "mode": mode,
        "ticket": ticket or "",
        "started": started_iso,
        "status": "running",
        "steps": [],
        "notes": task.notes,
    }

    _p(f"{C_B}Прогон {run_id}{C_END}")
    _p(f"  Задача:  {task.title} ({task.id})")
    _p(f"  Цель:    {target.label}  [{target.transport} {target.host or 'local'}]")
    _p(f"  Режим:   {mode}" + (f"  тикет: {ticket}" if ticket else ""))
    _p("")

    steps_out: list[dict] = []
    blocked = False
    stop = False

    for i, step in enumerate(task.steps, start=1):
        step_mode = step.mode or mode
        cmd = _substitute(step.cmd, variables)
        if target.sudo and step_mode == "change":
            cmd = f"{target.sudo}{cmd}"

        rec: dict = {
            "n": i,
            "id": step.id,
            "title": step.title,
            "cmd": audit_mod.scrub(policy, cmd),
            "mode": step_mode,
            "note": step.note,
            "status": "ok",
            "ok": True,
            "rc": 0,
            "duration_ms": 0,
            "stdout": "",
            "stderr": "",
        }

        if stop:
            rec.update(status="skipped", ok=False, rc=None)
            steps_out.append(rec)
            _p(f"  {C_DIM}[{i}] {step.title} — пропущен (остановка по ошибке){C_END}")
            continue

        # Незаполненные параметры {{имя}} — не выполняем шаг, а не подставляем мусор
        if "{{" in cmd:
            missing = sorted(set(re.findall(r"\{\{(\w+)\}\}", cmd)))
            reason = (
                "Не заданы параметры шага: "
                + ", ".join(missing)
                + ". Передайте через --var имя=значение"
            )
            rec.update(status="failed", ok=False, rc=None, note=reason)
            steps_out.append(rec)
            _p(f"  {C_FAIL}[{i}] {step.title} — {reason}{C_END}")
            audit_mod.append(policy, {
                "run_id": run_id, "task": task.id, "target": target.id, "contour": target.contour,
                "mode": step_mode, "step": step.id, "cmd": rec["cmd"], "ok": False,
                "status": "failed", "rc": None, "reason": reason, "ticket": ticket or "",
            })
            if task.stop_on_error:
                stop = True
            continue

        # 1. Право на режим (для шага, если он меняет режим)
        if step_mode != mode:
            dec = policy_mod.evaluate_target(
                policy, target, step_mode, confirm=confirm, ticket=ticket,
                backup_done=backup_done,
            )
            if not dec:
                rec.update(status="blocked", ok=False, rc=None, note=dec.reason)
                steps_out.append(rec)
                blocked = True
                _p(f"  {C_FAIL}[{i}] {step.title} — ЗАБЛОКИРОВАНО: {dec.reason}{C_END}")
                audit_mod.append(policy, {
                    "run_id": run_id, "task": task.id, "target": target.id, "contour": target.contour,
                    "mode": step_mode, "cmd": rec["cmd"], "ok": False, "status": "blocked",
                    "rc": None, "reason": dec.reason, "rule": dec.rule_id, "ticket": ticket or "",
                })
                if task.stop_on_error:
                    stop = True
                continue

        # 2. Политика команд
        decision = policy_mod.check_command(policy, cmd, step_mode)
        if not decision:
            rec.update(status="blocked", ok=False, rc=None, note=decision.reason)
            steps_out.append(rec)
            blocked = True
            _p(f"  {C_FAIL}[{i}] {step.title} — ЗАБЛОКИРОВАНО: {decision.reason}{C_END}")
            audit_mod.append(policy, {
                "run_id": run_id, "task": task.id, "target": target.id, "contour": target.contour,
                "mode": step_mode, "cmd": rec["cmd"], "ok": False, "status": "blocked",
                "rc": None, "reason": decision.reason, "rule": decision.rule_id, "ticket": ticket or "",
            })
            if task.stop_on_error:
                stop = True
            continue

        # 3. Исполнение
        timeout = step.timeout or policy.default_timeout
        res = runner_mod.execute(policy, target, cmd, timeout=timeout)

        rec.update(
            rc=res.rc,
            duration_ms=res.duration_ms,
            stdout=audit_mod.scrub(policy, audit_mod.clean_output(res.stdout)),
            stderr=audit_mod.scrub(policy, audit_mod.clean_output(res.stderr)),
        )
        ok = res.ok
        status = "ok"
        note = rec["note"]

        if res.error:
            note = (note + " | " if note else "") + res.error
        if ok and step.expect and step.expect.lower() not in (res.stdout + res.stderr).lower():
            status = "warn"
            note = (note + " | " if note else "") + f"Ожидаемая подстрока не найдена: «{step.expect}»"
        if not ok:
            if step.allow_fail:
                status = "warn"
                note = (note + " | " if note else "") + f"Шаг допускает ошибку (rc={res.rc})"
            else:
                status = "failed"

        rec.update(status=status, ok=(status == "ok"), note=note)
        steps_out.append(rec)

        mark = {"ok": _ok("OK  "), "warn": _warn("WARN"), "failed": _fail("FAIL"), "blocked": _fail("BLOCK")}[status]
        _p(f"  [{i}] {mark} {step.title}  {C_DIM}{res.duration_ms} мс, rc={res.rc}{C_END}")
        if status == "failed":
            err = (rec["stderr"] or rec["stdout"]).strip().splitlines()
            if err:
                _p(f"       {C_DIM}{err[-1][:200]}{C_END}")
        if note and status != "ok":
            _p(f"       {C_DIM}{note}{C_END}")

        audit_mod.append(policy, {
            "run_id": run_id, "task": task.id, "target": target.id, "contour": target.contour,
            "mode": step_mode, "step": step.id, "cmd": rec["cmd"], "ok": (status == "ok"),
            "status": status, "rc": res.rc, "duration_ms": res.duration_ms,
            "ticket": ticket or "",
        })

        if status == "failed" and task.stop_on_error:
            stop = True

    finished = datetime.now()
    duration_ms = int((time.monotonic() - t0) * 1000)

    n_fail = sum(1 for s in steps_out if s["status"] == "failed")
    n_ok = sum(1 for s in steps_out if s["status"] == "ok")
    n_block = sum(1 for s in steps_out if s["status"] == "blocked")
    if blocked and n_ok == 0:
        final = "blocked"
    elif n_fail == 0 and not blocked:
        final = "ok"
    elif n_ok > 0:
        final = "partial"
    else:
        final = "failed"

    run.update(
        steps=steps_out,
        finished=finished.isoformat(timespec="seconds"),
        duration_ms=duration_ms,
        status=final,
    )

    audit_mod.append(policy, {
        "run_id": run_id, "task": task.id, "target": target.id, "contour": target.contour,
        "mode": mode, "cmd": f"run:{task.id}", "ok": (final == "ok"), "status": final,
        "rc": 0, "duration_ms": duration_ms, "ticket": ticket or "",
        "steps_ok": n_ok, "steps_failed": n_fail, "steps_blocked": n_block,
        "summary": True,
    })

    _p("")
    _p(f"  Итог: {final}  |  шагов: {len(steps_out)} (ok {n_ok}, fail {n_fail}, blocked {n_block})  |  {duration_ms} мс")

    if make_report:
        path = report_mod.write_report(policy, run)
        _p(f"  Отчёт: {path}")

    code = 0 if final == "ok" else (2 if final == "blocked" else 1)
    return code, run


def cmd_run(args) -> int:
    policy = load_policy()
    inv = load_inventory(find_inventory_path())
    target = inv.get(args.target)
    task = tasks_mod.get_task(args.task)
    if not task:
        _p(_fail(f"Пакет задач '{args.task}' не найден."))
        _p("Список: python twin/twin.py tasks")
        return 1

    mode = args.mode or task.default_mode

    decision = policy_mod.evaluate_target(
        policy, target, mode, confirm=args.yes, ticket=args.ticket, backup_done=args.backup_done,
    )
    if not decision:
        _p(_fail(f"Выполнение запрещено политикой: {decision.reason}"))
        audit_mod.append(policy, {
            "run_id": audit_mod.new_run_id(), "task": task.id, "target": target.id,
            "contour": target.contour, "mode": mode, "cmd": f"run:{task.id}",
            "ok": False, "status": "blocked", "rc": None,
            "reason": decision.reason, "rule": decision.rule_id,
        })
        return 2

    variables = {}
    for item in args.var or []:
        if "=" in item:
            k, v = item.split("=", 1)
            variables[k.strip()] = v

    code, _run = _execute_run(
        policy=policy, target=target, task=task, mode=mode,
        confirm=args.yes, ticket=args.ticket, backup_done=args.backup_done,
        variables=variables, make_report=not args.no_report,
    )
    return code


def cmd_exec(args) -> int:
    policy = load_policy()
    inv = load_inventory(find_inventory_path())
    target = inv.get(args.target)
    mode = args.mode or policy.default_mode

    decision = policy_mod.evaluate_target(
        policy, target, mode, confirm=args.yes, ticket=args.ticket, backup_done=args.backup_done,
    )
    if not decision:
        _p(_fail(f"Выполнение запрещено политикой: {decision.reason}"))
        audit_mod.append(policy, {
            "run_id": audit_mod.new_run_id(), "task": "exec", "target": target.id,
            "contour": target.contour, "mode": mode, "cmd": args.cmd,
            "ok": False, "status": "blocked", "rc": None,
            "reason": decision.reason, "rule": decision.rule_id,
        })
        return 2

    task = tasks_mod.Task(
        id="exec",
        title=f"Команда на {target.id}",
        skill="",
        description="Разовая команда",
        mode=mode,
        stop_on_error=True,
        notes="",
        steps=[tasks_mod.Step(id="cmd", title="Команда", cmd=args.cmd, mode=mode)],
    )
    code, _run = _execute_run(
        policy=policy, target=target, task=task, mode=mode,
        confirm=args.yes, ticket=args.ticket, backup_done=args.backup_done,
        variables={}, make_report=not args.no_report,
    )
    return code


# ==========================================================================
# audit / report
# ==========================================================================
def cmd_audit(args) -> int:
    policy = load_policy()
    records = audit_mod.load(policy, limit=args.limit)
    if args.html:
        path = policy.report_dir / "audit_log.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report_mod.render_audit_html(records, policy.signature), encoding="utf-8")
        _p(_ok(f"Сводный HTML журнала: {path}"))
        return 0
    if not records:
        _p("Журнал аудита пуст.")
        return 0
    for r in records:
        status = r.get("status", "?")
        _p(
            f"{r.get('ts', ''):<26} {r.get('run_id', ''):<24} {r.get('target', ''):<16} "
            f"{r.get('mode', ''):<7} {status:<8} rc={r.get('rc', '—')}  {str(r.get('cmd', ''))[:90]}"
        )
    return 0


def cmd_report(args) -> int:
    policy = load_policy()
    records = audit_mod.find_run(policy, args.run_id)
    if not records:
        _p(_fail(f"Прогон '{args.run_id}' не найден в журнале."))
        return 1
    summary = next((r for r in records if r.get("summary")), None)
    steps = [r for r in records if not r.get("summary")]
    run = {
        "run_id": args.run_id,
        "task_id": (summary or records[0]).get("task", "run"),
        "title": f"Прогон {args.run_id}",
        "skill": "",
        "target": {"id": (summary or records[0]).get("target", ""), "name": "", "contour": (summary or records[0]).get("contour", ""), "transport": ""},
        "mode": (summary or records[0]).get("mode", ""),
        "ticket": (summary or records[0]).get("ticket", ""),
        "started": records[0].get("ts", ""),
        "finished": (summary or records[-1]).get("ts", ""),
        "duration_ms": (summary or {}).get("duration_ms", 0),
        "status": (summary or {}).get("status", "ok"),
        "steps": [
            {
                "title": s.get("step") or s.get("cmd", "")[:60],
                "cmd": s.get("cmd", ""),
                "ok": s.get("ok", False),
                "rc": s.get("rc"),
                "status": s.get("status", "ok"),
                "duration_ms": s.get("duration_ms", 0),
                "stdout": s.get("stdout", ""),
                "stderr": s.get("stderr", ""),
                "note": s.get("reason", ""),
            }
            for s in steps
        ],
        "notes": "",
    }
    path = report_mod.write_report(policy, run)
    _p(_ok(f"Отчёт: {path}"))
    return 0


# ==========================================================================
# selftest — проверка самого двойника без сети
# ==========================================================================
def cmd_selftest(_args) -> int:
    policy = load_policy()
    inv = load_inventory(find_inventory_path())
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))

    # 1. Политика: запреты
    d1 = policy_mod.check_command(policy, "rm -rf /", "change")
    check("deny: rm -rf / блокируется", not d1, d1.reason)

    d2 = policy_mod.check_command(policy, "systemctl stop auditd", "change")
    check("deny: отключение auditd блокируется", not d2, d2.reason)

    d3 = policy_mod.check_command(policy, "terraform force-unlock 123", "change")
    check("deny: terraform force-unlock блокируется", not d3, d3.reason)

    d4 = policy_mod.check_command(policy, "DROP DATABASE paylater", "change")
    check("deny: DROP DATABASE блокируется", not d4, d4.reason)

    # 2. Read-режим
    d5 = policy_mod.check_command(policy, "uptime && df -h", "read")
    check("read: uptime && df -h разрешено", d5, d5.reason)

    d6 = policy_mod.check_command(policy, "apt-get install nginx", "read")
    check("read: установка пакета запрещена", not d6, d6.reason)

    d7 = policy_mod.check_command(policy, "systemctl restart nginx", "change")
    check("change: рестарт сервиса разрешён (не в deny)", d7, d7.reason)

    # 3. Контуры и окно работ
    prod_any = next((t for t in inv.targets.values() if t.contour == "prod"), None)
    prod_real = next(
        (t for t in inv.targets.values()
         if t.contour == "prod" and not policy_mod.placeholder_fields(t)),
        None,
    )
    if prod_real is None and prod_any is not None:
        # В inventory прод может быть заглушками — тогда контурную логику
        # проверяем на синтетической цели, чтобы проверка не терялась.
        prod_real = dc_replace(prod_any, enabled=True, host="10.0.0.1", user="deploy",
                               key_file="~/.ssh/id_ed25519")
    if prod_real:
        d8 = policy_mod.evaluate_target(policy, prod_real, "change", confirm=False, ticket="", backup_done=False)
        check("prod: change без подтверждения запрещён", not d8, d8.reason)

    # 3a. Заглушка («рыба») в inventory блокируется, даже если enabled=true
    stub = next((t for t in inv.targets.values() if policy_mod.placeholder_fields(t)), None)
    if stub:
        d_stub = policy_mod.evaluate_target(policy, dc_replace(stub, enabled=True), "read")
        check(
            "placeholder: заглушка блокируется",
            not d_stub and d_stub.rule_id == "target-placeholder",
            d_stub.reason[:90],
        )
    lab = inv.targets.get("local-lab")
    if lab:
        d9 = policy_mod.evaluate_target(policy, lab, "read")
        check("lab: read разрешён", d9, d9.reason)
    opened, why = policy.prod_window_state()
    check("prod_window: состояние вычисляется", isinstance(opened, bool), why[:80])

    # 4. Локальное исполнение
    res = runner_mod.run_local("echo twin-ok && uname -s", timeout=30)
    check("local: bash выполняет команду", res.ok and "twin-ok" in res.stdout, res.error or res.stdout.strip()[:60])

    # 5. Навыки и задачи
    sk = skills_mod.list_skills()
    check("skills: реестр не пуст", len(sk) > 0, f"навыков: {len(sk)}")
    tk = tasks_mod.list_tasks()
    check("tasks: пакеты задач есть", len(tk) > 0, f"пакетов: {len(tk)}")

    # 6. Отчёт генерируется и содержит подпись
    demo = {
        "run_id": "selftest-0001", "task_id": "selftest", "title": "Самопроверка двойника",
        "skill": "—", "target": {"id": "local-lab", "name": "Локальный стенд", "contour": "lab", "transport": "local"},
        "mode": "read", "ticket": "", "started": datetime.now().isoformat(timespec="seconds"),
        "finished": datetime.now().isoformat(timespec="seconds"), "duration_ms": 42, "status": "ok",
        "steps": [{"n": 1, "id": "echo", "title": "Пробный шаг", "cmd": "echo twin-ok", "mode": "read",
                   "ok": True, "rc": 0, "duration_ms": 5, "stdout": "twin-ok", "stderr": "", "status": "ok"}],
        "notes": "Самопроверка.",
    }
    html_doc = report_mod.render_run_report(demo, policy.signature)
    check("report: HTML содержит подпись", policy.signature in html_doc and "<html" in html_doc)

    # 7. Временные файлы не остались
    tmp_left = list(Path(__import__("tempfile").gettempdir()).glob("twin-ssh-*.ps1"))
    check("cleanup: временные .ps1 удалены", len(tmp_left) == 0, f"осталось: {len(tmp_left)}")

    _p(f"{C_B}Самопроверка цифрового двойника{C_END}")
    failed = 0
    for name, cond, detail in checks:
        if cond:
            _p(f"  {_ok('PASS')}  {name}" + (f"  {C_DIM}({detail}){C_END}" if detail else ""))
        else:
            failed += 1
            _p(f"  {_fail('FAIL')}  {name}  {C_DIM}{detail}{C_END}")
    _p("")
    _p(_ok(f"Итог: {len(checks) - failed}/{len(checks)} проверок пройдено") if not failed else _fail(f"Провалено: {failed}"))
    return 0 if not failed else 1


# ==========================================================================
# main
# ==========================================================================
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="twin",
        description="Цифровой двойник Губина М.С. — оркестратор задач на конкретных серверах",
        epilog="Подпись: Михаил Губин",
    )
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("init", help="создать inventory.toml из шаблона")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("doctor", help="проверить инструменты, конфиги, навыки")
    sp.add_argument("--install", action="store_true", help="установить отсутствующие инструменты")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("targets", help="список целей из inventory")
    sp.add_argument("--contour")
    sp.add_argument("--tag")
    sp.set_defaults(func=cmd_targets)

    sp = sub.add_parser("skills", help="реестр навыков")
    sp.add_argument("query", nargs="?", default="")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_skills)

    sp = sub.add_parser("skill", help="показать навык целиком")
    sp.add_argument("name")
    sp.set_defaults(func=cmd_skill)

    sp = sub.add_parser("tasks", help="список пакетов задач")
    sp.set_defaults(func=cmd_tasks)

    sp = sub.add_parser("run", help="выполнить пакет задач на цели")
    sp.add_argument("task")
    sp.add_argument("--target", required=True)
    sp.add_argument("--mode", choices=["read", "change"])
    sp.add_argument("--yes", action="store_true", help="подтверждение владельца")
    sp.add_argument("--ticket", default="", help="номер задачи/окна работ")
    sp.add_argument("--backup-done", action="store_true", help="бэкап снят и проверен")
    sp.add_argument("--var", action="append", help="подстановка {{имя}}=значение")
    sp.add_argument("--no-report", action="store_true")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("exec", help="разовая команда на цели")
    sp.add_argument("--target", required=True)
    sp.add_argument("--cmd", required=True)
    sp.add_argument("--mode", choices=["read", "change"])
    sp.add_argument("--yes", action="store_true")
    sp.add_argument("--ticket", default="")
    sp.add_argument("--backup-done", action="store_true")
    sp.add_argument("--no-report", action="store_true")
    sp.set_defaults(func=cmd_exec)

    sp = sub.add_parser("audit", help="журнал действий")
    sp.add_argument("--limit", type=int, default=30)
    sp.add_argument("--html", action="store_true")
    sp.set_defaults(func=cmd_audit)

    sp = sub.add_parser("report", help="пересобрать HTML-отчёт по run-id")
    sp.add_argument("run_id")
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("selftest", help="самопроверка двойника без сети")
    sp.set_defaults(func=cmd_selftest)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        _p(_warn("\nПрервано пользователем."))
        return 130
    except Exception as exc:
        _p(_fail(f"Ошибка: {exc}"))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())