# Цифровой двойник — Губин Михаил Сергеевич

Инженерная копия того, что делал Михаил на местах работы: DevOps/SRE в финтехе
(paylater.uz), SRE в системном интеграторе, системный администратор с PKI и ГОСТ,
специалист поддержки L2/L3. Двойник получает **доступы к конкретным серверам** и
выполняет задачи локально — по тем же регламентам, что и человек.

```
Ядро      AGENTS.md          — кто двойник, как думает, что запрещено, чем заканчивается
Навыки    skills/<имя>/      — 20+ навыков: эксплуатация, доставка, данные, ИБ, поддержка
Задачи    tasks/*.toml       — исполняемые сценарии (триаж, ёмкость, TLS, бэкапы, Blue-Green)
Оркестр.  twin/twin.py       — выбор цели, проверки политики, SSH через PowerShell, аудит, отчёты
Политика  twin/config/       — inventory (цели) и policy (контуры, окна, запреты)
Процедуры runbooks/          — регламенты: инциденты, прод-работы, релизы, восстановление
Отчёты    reports/*.html     — HTML-отчёты по-русски, подпись «Михаил Губин»
```

---

## Быстрый старт

```bash
# 1. Проверить окружение: инструменты, конфиги, навыки
python twin/twin.py doctor

# 2. Создать рабочий inventory (цели) из шаблона
python twin/twin.py init
#    -> отредактируйте twin/config/inventory.toml, заполнив свои серверы
#    -> сейчас там «рыба»: 22 заглушки по контурам + рабочий local-lab.
#       Найти заглушки:  grep -n "REPLACE_ME" twin/config/inventory.toml
#       Заглушка блокируется политикой (target-placeholder), пока в host/user/key_file
#       остаётся маркер REPLACE_ME, — даже при enabled = true.

# 3. Самопроверка двойника (без сети, локально)
python twin/twin.py selftest

# 4. Посмотреть, что умеет
python twin/twin.py targets
python twin/twin.py skills
python twin/twin.py tasks
```

Требования: Windows 10/11, PowerShell 5.1+, Python 3.11+ (используется stdlib `tomllib`,
внешних зависимостей нет), OpenSSH. Никто не ставится автоматически без явного
`doctor --install`.

---

## Как дать двойнику доступы к серверу

Доступ выдаётся **на конкретную цель**, не «на инфраструктуру вообще».

1. `python twin/twin.py init` — создаёт `twin/config/inventory.toml`
   (файл в git не попадает: реальные адреса и пути к ключам не утекают).
2. Добавьте цель:

```toml
[[target]]
id = "prod-app-01"
name = "Core API, узел 1"
contour = "prod"          # prod | preprod | admin | test | lab
tier = 1                  # 1 = критичный, под SLO
transport = "ssh"         # ssh | local
host = "10.10.20.11"
user = "deploy"
key_file = "~/.ssh/id_ed25519_paylater"
tags = ["core-api", "docker"]
notes = "Прод. Изменения только в окно работ."
```

3. Проверьте доступ: `python twin/twin.py targets`
4. Работайте:

```bash
# Диагностика (read) — можно всегда
python twin/twin.py run incident-triage --target prod-app-01

# Ёмкость
python twin/twin.py run capacity-check --target prod-app-01

# Здоровье конкретного сервиса
python twin/twin.py run service-health --target prod-app-01 \
  --var service=nginx --var url=http://127.0.0.1/health

# Разовая команда
python twin/twin.py exec --target prod-app-01 --cmd "uptime && df -h"

# Изменение (change) — только с подтверждением
python twin/twin.py run bluegreen-switch --target prod-lb-01 \
  --mode change --yes --ticket PAY-1234 --backup-done \
  --var upstream_file=/etc/nginx/conf.d/upstream.conf \
  --var from=blue:8081 --var to=green:8082 \
  --var health_url=http://127.0.0.1/health
```

Подключение идёт **через PowerShell с игнорированием ключей хоста** — стандарт проекта:

```powershell
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes user@host 'command'
```

---

## Что двойник не сделает молча

Политика (`twin/config/policy.toml`) блокирует на уровне оркестратора:

| Требование | Правило |
|---|---|
| Контуры | `prod` — только в окно работ, с подтверждением, тикетом и бэкапом |
| Режимы | `read` по умолчанию; `change` — только с `--mode change` и `--yes` |
| Запреты | `rm -rf /`, `mkfs`, `dd of=/dev/*`, `shutdown`, `iptables -F`, `DROP DATABASE`, `userdel`, отключение `auditd` и мониторинга, `terraform force-unlock`, `curl \| bash` |
| read-режим | только белый список диагностических команд |
| Секреты | маскируются в командах и выводе перед записью в журнал |
| Временные файлы | удаляются локально и на цели — часть Definition of Done |

Каждое действие (включая блокировки) пишется в `twin/audit/runs.jsonl`.

---

## Отчёты

После каждого прогона создаётся HTML-отчёт в `reports/`:

```bash
python twin/twin.py report <run-id>     # пересобрать отчёт по прогону
python twin/twin.py audit --html        # сводка по журналу аудита
```

В отчёте: задача, цель, контур, режим, ход выполнения по шагам, выводы.
Подпись во всех отчётах — **Михаил Губин**.

---

## Структура

| Путь | Что там |
|---|---|
| `AGENTS.md` | Ядро: персона, принципы, guardrails, рабочий цикл |
| `skills/<имя>/SKILL.md` | Навыки в формате Agent Skills |
| `tasks/*.toml` | Пакеты задач для исполнителя |
| `twin/twin.py` | Оркестратор (CLI) |
| `twin/lib/` | config, policy, runner, audit, report, skills, tasks |
| `twin/config/policy.toml` | Политика: контуры, окна, запреты, инструменты |
| `twin/config/inventory.toml` | Цели (в git не попадает) |
| `runbooks/` | Регламенты работ |
| `docs/profile.md` | Профиль компетенций: опыт → навык → артефакт |
| `docs/access-model.md` | Модель доступов и разграничения прав |
| `reports/` | HTML-отчёты |
| `twin/final_report.py` | Сборка итогового отчёта о двойнике (`reports/digital-twin-report.html`) |

Итоговый отчёт о сборке двойника:

```bash
python twin/final_report.py
```

---

## Git

```
main      — рабочее состояние двойника (прямых коммитов нет)
develop   — интеграция
feature/* — работа над частью
```

Коммиты — Conventional Commits по-русски. Перед мержем — `python twin/twin.py selftest`.

---

*Владелец и автор — Михаил Губин.*