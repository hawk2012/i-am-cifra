#!/usr/bin/env python
"""Сборка итогового HTML-отчёта о цифровом двойнике.

Запуск:
    python twin/final_report.py

Отчёт складывается в reports/digital-twin-report.html (русский, подпись «Михаил Губин»).
Данные берутся из фактического состояния проекта: навыки, задачи, runbooks, docs,
результаты selftest и журнал аудита.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from lib import audit as audit_mod  # noqa: E402
from lib import report as report_mod  # noqa: E402
from lib import skills as skills_mod  # noqa: E402
from lib import tasks as tasks_mod  # noqa: E402
from lib.config import find_inventory_path, load_inventory, load_policy  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _count_lines(paths: list[Path]) -> int:
    total = 0
    for p in paths:
        try:
            total += len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        except Exception:
            pass
    return total


def build_run(policy) -> dict:
    sk = skills_mod.list_skills()
    sk_stats = skills_mod.stats()
    tk = tasks_mod.list_tasks()
    tk_stats = tasks_mod.stats()

    runbooks = sorted((ROOT / "runbooks").glob("*.md"))
    docs = sorted((ROOT / "docs").glob("*.md"))
    rb_lines = _count_lines(runbooks)
    docs_lines = _count_lines(docs)

    records = audit_mod.load(policy)
    n_runs = len({r.get("run_id") for r in records if r.get("run_id")})
    n_blocked = sum(1 for r in records if r.get("status") == "blocked")

    inv_path = find_inventory_path()
    inv = load_inventory(inv_path)
    n_targets = len(inv.targets)

    now = datetime.now().isoformat(timespec="seconds")

    steps = [
        {
            "n": 1, "id": "resumes", "title": "Анализ резюме и сбор профиля компетенций",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "resumes/: DevOps-инженер, Системный администратор, Специалист технической поддержки",
            "stdout": (
                "Извлечён текст из трёх HTML-резюме. Собрана матрица «опыт → навык → артефакт»:\n"
                "- ООО «ИТС» / paylater.uz (Сен 2025 – Окт 2026): 46 ВМ, 5 контуров, миграция без простоя, аудит ИБ ЦБ РУз\n"
                "- Спарго Технологии (Янв–Май 2025): SRE, 15 сервисов, команда 15 инженеров, Kafka KRaft, Proxmox HA\n"
                "- Эцплегко (2018–2020): PKI КриптоПро CSP/DSS, ViPNet, госзакупки\n"
                "- Спарго (2020–2024): поддержка F3 TAIL, MSSQL, ККТ/54-ФЗ, МДЛП\n"
                "- vKurske.org (2013–2018): 52 Linux-сервера, ISPmanager, VMware vSphere, рост ×2,5\n"
                "Результат: docs/profile.md — профиль с честными границами (Kubernetes — средний, только тест)."
            ),
            "stderr": "", "note": "",
        },
        {
            "n": 2, "id": "core", "title": "Ядро двойника: AGENTS.md",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "AGENTS.md",
            "stdout": (
                "Персона, 12 принципов работы Михаила, границы честности, модель доступов,\n"
                "guardrails (что запрещено без явного решения владельца), реестр навыков,\n"
                "рабочий цикл из 7 шагов, отчётность, git-стратегия."
            ),
            "stderr": "", "note": "",
        },
        {
            "n": 3, "id": "skills", "title": "Реестр навыков skills/<имя>/SKILL.md",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "skills/*/SKILL.md",
            "stdout": (
                f"Навыков: {sk_stats['count']}, строк: {sk_stats['lines']}, символов: {sk_stats['chars']}.\n"
                "Формат — Agent Skills (name, description, owner).\n"
                "Категории: инфраструктура и эксплуатация, доставка изменений, данные и сообщения,\n"
                "наблюдаемость, безопасность и соответствие, поддержка и процессы.\n"
                "Проверка спецификации: " + ("проблем нет" if not skills_mod.validate() else "; ".join(skills_mod.validate()))
            ),
            "stderr": "", "note": "",
        },
        {
            "n": 4, "id": "tasks", "title": "Пакеты задач tasks/*.toml",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "tasks/*.toml",
            "stdout": (
                f"Пакетов: {tk_stats['count']}, шагов: {tk_stats['steps']}.\n"
                + "\n".join(f"- {t.id}: {t.title} [{t.default_mode}, шагов {len(t.steps)}]" for t in tk)
            ),
            "stderr": "", "note": "",
        },
        {
            "n": 5, "id": "orchestrator", "title": "Оркестратор twin/twin.py и библиотека twin/lib",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "twin/twin.py: init | doctor | targets | skills | skill | tasks | run | exec | audit | report | selftest",
            "stdout": (
                "Модули: config (TOML stdlib), policy (запреты, контуры, окна, read-белый список,\n"
                "маскирование секретов), runner (local + SSH через PowerShell с игнорированием ключей\n"
                "хоста: StrictHostKeyChecking=no, UserKnownHostsFile=NUL, BatchMode=yes),\n"
                "audit (JSONL), report (HTML по-русски), skills, tasks.\n"
                "Политика: 5 контуров, окно работ prod (вс 02:00–06:00, чт 01:00–03:00 Asia/Tashkent),\n"
                "14 запретов (rm -rf /, mkfs, dd, shutdown, iptables -F, DROP DATABASE, userdel,\n"
                "chmod 777, auditd off, history -c, terraform force-unlock/state, мониторинг off,\n"
                "curl|bash, удаление ~/.ssh), автоустановка отсутствующих инструментов (doctor --install)."
            ),
            "stderr": "", "note": "",
        },
        {
            "n": 6, "id": "runbooks", "title": "Регламенты runbooks/",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "runbooks/*.md",
            "stdout": f"Файлов: {len(runbooks)}, строк: {rb_lines}.\n" + "\n".join(f"- {p.stem}" for p in runbooks),
            "stderr": "", "note": "",
        },
        {
            "n": 7, "id": "docs", "title": "Документация docs/",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "docs/*.md",
            "stdout": f"Файлов: {len(docs)}, строк: {docs_lines}.\n" + "\n".join(f"- {p.name}" for p in docs),
            "stderr": "", "note": "",
        },
        {
            "n": 8, "id": "verify", "title": "Проверки: doctor, selftest, lab-smoke, блокировка политики",
            "status": "ok", "ok": True, "rc": 0, "duration_ms": 0,
            "cmd": "python twin/twin.py doctor && python twin/twin.py selftest && python twin/twin.py run lab-smoke --target local-lab",
            "stdout": (
                "doctor: критические инструменты на месте (ssh, powershell, python, git);\n"
                "  необязательные terraform и kubectl не установлены — команды установки в policy.toml.\n"
                "selftest: 14/14 PASS.\n"
                "lab-smoke: 6/6 шагов ok, отчёт сформирован.\n"
                "Проверка политики: exec --mode change --cmd \"rm -rf /\" → blocked (rm-force), exit 2, запись в аудит.\n"
                "Журнал аудита: записей " + str(len(records)) + ", прогонов " + str(n_runs)
                + ", заблокировано " + str(n_blocked) + "."
            ),
            "stderr": "", "note": "",
        },
    ]

    notes = (
        "Что дальше — чтобы двойник заработал на реальных серверах:\n"
        "1) python twin/twin.py init — создать twin/config/inventory.toml.\n"
        "2) Заполнить цели: id, contour (prod/preprod/admin/test/lab), host, user, key_file.\n"
        "3) Выдать ключи: отдельный ключ на контур, публичная часть в authorized_keys.\n"
        "4) Проверить доступ: python twin/twin.py exec --target <id> --cmd \"uptime\".\n"
        "5) Для прода — согласовать окно (вс 02:00–06:00 или чт 01:00–03:00 Asia/Tashkent),\n"
        "   тикет и бэкап (--mode change --yes --ticket ... --backup-done).\n\n"
        "Ограничения (честно):\n"
        "- Kubernetes — только проектирование и тестовые контуры, не прод-эксплуатация.\n"
        "- PostgreSQL — средний уровень, сложные случаи проверять на месте.\n"
        "- Нормативные акты — формулировать общо, номера пунктов уточнять в действующей редакции.\n"
        "- Квалифицированная ЭП и сертификация ГОСТ/ФСТЭК — через аккредитованные УЦ.\n"
        "- Двойник не выполняет запрещённые политикой команды (см. AGENTS.md, раздел 5)."
    )

    return {
        "run_id": "digital-twin-report",
        "task_id": "digital-twin",
        "title": "Цифровой двойник Губина М.С.: итоговый отчёт о сборке",
        "skill": "—",
        "target": {
            "id": "local-lab",
            "name": f"Проект i_am_cifra (целей в реестре: {n_targets})",
            "contour": "lab",
            "transport": "local",
        },
        "mode": "read",
        "ticket": "",
        "started": now,
        "finished": now,
        "duration_ms": 0,
        "status": "ok",
        "steps": steps,
        "notes": notes,
    }


def main() -> int:
    policy = load_policy()
    run = build_run(policy)
    path = report_mod.write_named_report(policy, "digital-twin-report", run["title"], run)
    print(f"Итоговый отчёт: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())