# Модель доступов цифрового двойника

> Как выдать двойнику доступ к конкретному серверу и что он с этим доступом
> может и не может делать. Владелец — Михаил Губин.

---

## 1. Принцип: доступ на цель, а не «на инфраструктуру»

Двойник не имеет «ключа от всего». Каждая цель описана в реестре
`twin/config/inventory.toml` (рабочий файл, в git не попадает; шаблон —
`inventory.example.toml`). Нет цели в реестре — нет доступа.

Цель = одна запись `[[target]]` с полями:

| Поле | Смысл | Пример |
|---|---|---|
| `id` | Короткий идентификатор для CLI | `prod-app-01` |
| `name` | Человекочитаемое имя | `Core API, узел 1` |
| `contour` | Контур — задаёт политику | `prod` \| `preprod` \| `admin` \| `test` \| `lab` |
| `tier` | Критичность: 1 — под SLO | `1` |
| `transport` | Как выполнять | `ssh` \| `local` |
| `host`, `port` | Адрес и порт SSH | `10.10.20.11`, `22` |
| `user` | Учётная запись | `deploy` |
| `key_file` | Приватный ключ; `~` раскрывается; пусто — ssh-agent | `~/.ssh/id_ed25519_paylater` |
| `sudo` | Префикс для изменяющих команд | `sudo ` |
| `allowed_modes` | Что вообще разрешено цели | `["read", "change"]` |
| `tags` | Метки для отбора | `["core-api", "docker"]` |
| `enabled` | `false` — цель в реестре, но недоступна | `true` |
| `notes` | Что знать перед работой | `Прод. Только окно работ.` |

---

## 2. Контуры и что в них разрешено

Политика — `twin/config/policy.toml`, раздел `[contour.*]`.

| Контур | Режимы | Подтверждение (`--yes`) | Окно работ | Бэкап (`--backup-done`) | Тикет |
|---|---|---|---|---|---|
| `prod` | read, change | да | **да** | **да** | **да** |
| `preprod` | read, change | да | нет | нет | нет |
| `admin` | read, change | да | нет | да | нет |
| `test` | read, change | нет | нет | нет | нет |
| `lab` | read, change | нет | нет | нет | нет |

**Окно работ для прода** (`[prod_window]`, часовой пояс `Asia/Tashkent`):

| День | Время | Назначение |
|---|---|---|
| Воскресенье (6) | 02:00–06:00 | Ночь вс→пн, основное окно релизов и работ с БД |
| Четверг (3) | 01:00–03:00 | Экстренные работы, только с согласованием |

Вне окна изменение в `prod` не выполняется — оркестратор откажет и запишет
блокировку в аудит-журнал. Окно меняется правкой `policy.toml` — сознательно.

---

## 3. Режимы: read и change

### `read` — по умолчанию
- Диагностика и сбор фактов. Разрешён по белому списку (`[allow_read].prefixes`).
- Составная команда (`&&`, `||`, `;`, `|`) проверяется **по каждому сегменту**.
- Что разрешено: `uptime`, `df`, `free`, `ps`, `ss`, `ip`, `cat /proc/`, `journalctl`,
  `systemctl status`, `docker ps/logs`, `nginx -t`, `openssl`, `curl -sS -I`, `ss -tlnp`,
  `sqlcmd -Q`, `vault kv get`, `terraform plan` и т. п.
- Что не разрешено в read: установка пакетов, рестарт сервисов, запись в файлы,
  любые изменяющие операции. Нужно изменить — `--mode change`.

### `change` — изменяющие действия
Требует явного запроса: `--mode change`. Дальше — по контуру:
- `--yes` — подтверждение владельца (для `prod`, `preprod`, `admin`);
- `--backup-done` — владелец подтвердил, что бэкап снят и проверен (`prod`, `admin`);
- `--ticket <номер>` — номер задачи/окна, попадёт в аудит (`prod`).

---

## 4. Как выдать доступ: пошагово

### Шаг 1. Создать inventory
```bash
python twin/twin.py init
# twin/config/inventory.example.toml -> twin/config/inventory.toml
```

### Шаг 1а. Рыба в inventory: заглушки вместо реальных адресов
`inventory.toml` создаётся сразу заполненным заглушками по всем контурам
(prod — 10 целей, preprod — 3, admin — 6, test — 2, плюс рабочий `local-lab`),
чтобы структура реестра была видна до выдачи доступов.

Как устроена защита от случайного запуска по заглушке:

- маркер `REPLACE_ME` в полях `host`, `user` или `key_file` — признак рыбы;
- `enabled = false` у всех заглушек — двойник откажет ещё на входе;
- даже если поднять `enabled = true`, политика вернёт `target-placeholder`
  (правило в `twin/lib/policy.py`, функция `placeholder_fields`);
- `targets` помечает такие цели словом **рыба**.

Найти все заглушки и заменить на реальные значения:

```bash
grep -n "REPLACE_ME" twin/config/inventory.toml
# затем: host, user, key_file, tags, notes -> реальные; enabled = true
python twin/twin.py targets
```

Адреса-заглушки взяты из диапазонов RFC 5737 (`192.0.2.0/24`, `198.51.100.0/24`,
`203.0.113.0/24`) — они зарезервированы для документации и в сети не существуют,
поэтому случайное подключение по ним невозможно.

### Шаг 2. Добавить цель
```toml
[[target]]
id = "prod-app-01"
name = "Core API, узел 1"
contour = "prod"
tier = 1
host = "10.10.20.11"
user = "deploy"
key_file = "~/.ssh/id_ed25519_paylater"
tags = ["core-api", "docker"]
notes = "Прод. Изменения только в окно работ."
```

### Шаг 3. Подготовить ключ
- Отдельный ключ на контур или на группу серверов. Не переиспользовать личный ключ.
- Права на файл ключа — только владелец (на Windows: папка `%USERPROFILE%\.ssh`,
  доступ только текущему пользователю).
- Публичная часть — в `authorized_keys` на сервере.
- `key_file` в inventory — путь к приватному ключу. В git ключи не попадают (`.gitignore`).

### Шаг 4. Проверить доступ
```bash
python twin/twin.py targets
python twin/twin.py exec --target prod-app-01 --cmd "uptime && hostnamectl"
```

### Шаг 5. Работать

```bash
# read — всегда
python twin/twin.py run incident-triage --target prod-app-01

# change в prod — только в окно, с тикетом и бэкапом
python twin/twin.py run bluegreen-switch --target prod-lb-01 \
  --mode change --yes --ticket PAY-1234 --backup-done \
  --var upstream_file=/etc/nginx/conf.d/upstream.conf \
  --var from=blue:8081 --var to=green:8082 \
  --var health_url=http://127.0.0.1/health
```

---

## 5. Как двойник подключается по SSH

Стандарт проекта — **через PowerShell с игнорированием ключей хоста**:

```powershell
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes user@host 'command'
```

Что это значит:
- `StrictHostKeyChecking=no` и `UserKnownHostsFile=NUL` — ключ хоста не проверяется
  и не пишется в `known_hosts` (требование владельца; удобно для динамических ВМ
  в облаке и пересоздаваемых стендов).
- `BatchMode=yes` — никаких интерактивных запросов пароля: только ключ. Если ключ
  не подошёл — сразу ошибка, а не зависание.
- Команда кодируется в base64 и исполняется через `bash -s` на цели: кавычки
  и спецсимволы не ломаются по дороге.
- Временный `.ps1` для запуска создаётся в `%TEMP%` и удаляется сразу после
  выполнения (проверено self-тестом).

Реализация — `twin/lib/runner.py` (функции `run_ssh`, `_build_ssh_args`, `run_local`).

---

## 6. Что гарантированно не выполнится

Запреты (`[[deny]]` в `policy.toml`) срабатывают **до** запуска, в любом режиме,
и фиксируются в журнале как `blocked`:

| Правило | Что ловит |
|---|---|
| `rm-force` | `rm -rf /`, системные каталоги |
| `mkfs` | создание файловой системы |
| `dd-device` | запись на блочное устройство |
| `power-off` | shutdown / reboot / poweroff / halt |
| `fw-flush` | `iptables -F`, `nft flush`, `ufw disable` |
| `drop-db` | `DROP DATABASE`, `DROP TABLE`, `TRUNCATE TABLE` |
| `user-remove` | `userdel`, `deluser`, `groupdel` |
| `chmod-777` | `chmod -R 777` |
| `audit-off` | остановка/отключение `auditd` |
| `history-clear` | `history -c` |
| `tf-state-danger` | `terraform force-unlock`, `state push`, `state rm` |
| `monitor-off` | отключение мониторинга и алертов |
| `curl-pipe-bash` | `curl … \| bash` |
| `ssh-keys-wipe` | удаление `~/.ssh` |

Обход запрета флагами CLI невозможен: правила живут в `policy.toml`, а не в аргументах.
Осознанное исключение — только правкой `policy.toml` владельцем.

---

## 7. Аудит и секреты

- Каждое действие пишется в `twin/audit/runs.jsonl`: время, run-id, цель, контур, режим,
  команда, код возврата, длительность, тикет, статус (`ok`/`failed`/`blocked`).
- Секреты маскируются перед записью: пароли, токены, `Authorization`, приватные ключи
  (`[audit].redact_patterns`). Длинный вывод обрезается до `max_output_chars`.
- Сводный HTML по журналу: `python twin/twin.py audit --html` → `reports/audit_log.html`.
- Временные файлы: локальные `.ps1` удаляются сразу; на цели — `/tmp/twin-*`
  (проверяются шагом `cleanup-temp` в `bluegreen-switch`).

---

## 8. Чек-лист перед выдачей доступа

- [ ] Цель добавлена в `inventory.toml`, контур указан верно (не `lab` вместо `prod`).
- [ ] Маркер `REPLACE_ME` из цели убран (`grep -n "REPLACE_ME" twin/config/inventory.toml` пуст для неё).
- [ ] Ключ отдельный, лежит вне git, права ограничены.
- [ ] `python twin/twin.py targets` показывает цель как `вкл`.
- [ ] `python twin/twin.py exec --target <id> --cmd "uptime"` проходит в режиме read.
- [ ] Для `prod`: окно работ и тикет согласованы, бэкап снят и проверен.
- [ ] План отката описан до начала работ.

---

*Владелец модели доступов — Михаил Губин.*