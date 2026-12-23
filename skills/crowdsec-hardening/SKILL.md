---
name: crowdsec-hardening
description: Развёртывание и эксплуатация CrowdSec на парке серверов — установка агента и bouncer'ов, локальные сценарии, интеграция с firewall (iptables/nftables), разбор ложных срабатываний, allowlist, выгрузка решений и метрик как доказательство для аудита. Применять при внедрении защиты от сканирования и подбора на серверах, при разборе блокировок «клиент не может достучаться», при проверке конфигурации перед аудитом ИБ.
owner: Михаил Губин
---

# CrowdSec на парке серверах: bouncer, сценарии, ложные срабатывания

## Когда применять

- Нужно поставить защиту от сканирования, брутфорса и подбора на всех серверах (Linux).
- Аудитор требует подтверждение: решения, метрики, конфигурация.
- «Клиент не может достучаться» — подозрение, что его заблокировал CrowdSec.
- Нужно добавить/подкрутить локальный сценарий или парсер, убрать ложные срабатывания.
- Нужно отчитаться: сколько решений, какие IP, какие сценарии, что за период.

## Что это даёт (подтверждённый опыт)

- paylater.uz (ИТС, Сен 2025 – Окт 2026): CrowdSec развёрнут на всех серверах в рамках аудита ИБ по требованиям ЦБ РУз; мера подтверждена сканом, логом или отчётом для регулятора.
- В том же контуре — единый контур идентификации и секретов (Keycloak, Vault, внутренний CA/PKI), то есть CrowdSec встроен в общую матрицу мер, а не живёт отдельным скриптом.
- Решения и метрики выгружаются как доказательства: список банов, метрики парсера/сценариев, конфигурация bouncer.

## Границы компетенции

- **Делал сам:** установка агента, настройка LAPI, bouncer для firewall, локальные сценарии (например, по SSH-неудачным входам и HTTP-сканам), allowlist, разбор ложных срабатываний, выгрузка отчётов.
- **На уровне проектирования:** централизованная архитектура (CrowdSec Security Engine + LAPI + несколько bouncer-точек), обмен между машинами, crowdsec-облако/кастомные коллекции, capacity-планирование.
- **Проверять на месте:** версия CrowdSec (`cscli version`), тип firewall (iptables vs nftables), какие коллекции/сценарии установлены (`cscli collections list`, `cscli scenarios list`), куда пишутся логи (syslog/journald/файл).
- **Не обещаю:** 100% защиту, не выдумываю имена коллекций и флаги; если сомневаетесь в команде — сверяйтесь с `cscli <cmd> --help` и документацией вашей версии.

## Предусловия и доступы

1. Root на целевом узле (установка и правка firewall).
2. Знание, какой firewall управляет узлом: `iptables -L -n | head` или `nft list ruleset | head`.
3. Доступ к логам сервисов, которые будут анализироваться (SSH, nginx, приложение).
4. Наличие доступа к хабу (интернет) для `cscli hub update` или заранее скачанные коллекции, если контур закрыт.
5. Согласование: блокировки — это `change`; массовое развёртывание — одной целью за раз с отчётом.

```bash
cscli version
cscli hub list | head
cscli collections list
cscli scenarios list
cscli parsers list
cscli bouncers list
```

Подключение к узлу:

```powershell
powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes root@node01 'cscli version; cscli bouncers list; cscli decisions list -l 20'"
```

## Порядок работ

### 1. Установка агента

```bash
# Debian/Ubuntu-подобные: по инструкции с официального репозитория CrowdSec
# (ключ и репозиторий — см. docs.crowdsec.net; команды ниже — типовая последовательность)
curl -s https://install.crowdsec.net | sudo sh
sudo apt-get install -y crowdsec

# RHEL-подобные
# sudo dnf install -y crowdsec

systemctl enable --now crowdsec
cscli version
```

После установки проверить сервис и логи:

```bash
systemctl status crowdsec --no-pager
journalctl -u crowdsec -n 50 --no-pager
```

### 2. Локальные сценарии и коллекции

Коллекции — готовые наборы «парсер + сценарий». Подтягивание и обновление:

```bash
cscli hub update
cscli hub upgrade
cscli collections list
```

Устанавливайте то, что соответствует реальным сервисам на узле (nginx, sshd, приложение). Не ставьте «всё подряд»: лишние сценарии = больше ложных срабатываний.

Проверка локального сценария «много неудачных SSH-входов» — по логам sshd или journald. Создать сценарий в `/etc/crowdsec/scenarios/local-ssh-bf.yaml`:

```yaml
name: local/ssh-bruteforce
description: "Много неудачных SSH-входов с одного IP за короткое окно"
filter: "evt.Meta.log_type == 'ssh_failed-auth'"
type: leaky
# leaky: счётчик убывает, порог — накопление; для brute-force удобен leaky
capacity: 10
leakspeed: 10s
duration: 1h
remediation:
  scope: Ip
  type: ban
  duration: 4h
```

После создания — перезагрузка агента и проверка, что сценарий виден:

```bash
cscli scenarios list | grep -i local
systemctl reload crowdsec
cscli metrics show scenarios 2>/dev/null || cscli metrics
```

Имена полей и метаданных (`evt.Meta.log_type`) зависят от парсера (syslog/sshd): проверьте на месте `cscli inspect <parser>` и метрики парсинга.

### 3. Bouncer для firewall

Bouncer — компонент, который применяет решения к firewall. Для Linux — iptables/nftables.

```bash
# Установка bouncer (пакет/репозиторий CrowdSec — по вашей ОС)
apt-get install -y crowdsec-firewall-bouncer-iptables   # для iptables
# или
apt-get install -y crowdsec-firewall-bouncer-nftables   # для nftables
```

Регистрация bouncer'а в LAPI:

```bash
cscli bouncers add firewall-bouncer-node01
# Команда выведет ключ (API key). Скопировать в /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml
# в поле api_key. Ключ — секрет, не коммитить в git.
```

Проверить, что bouncer виден и активен:

```bash
cscli bouncers list
systemctl status crowdsec-firewall-bouncer --no-pager
```

### 4. Ручные решения (ban / captcha / throttle)

```bash
# Забанить IP на 4 часа
cscli decisions add --ip 203.0.113.10 --duration 4h --type ban --reason "manual: bf ssh"

# Забанить подсеть
cscli decisions add --range 203.0.113.0/24 --duration 24h --type ban -R "manual: subnet"

# Посмотреть активные решения
cscli decisions list

# Список именно этого IP
cscli decisions list -i 203.0.113.10

# Снять бан
cscli decisions delete --ip 203.0.113.10
```

Флаги `decisions add`: `-i/--ip`, `-r/--range`, `-d/--duration` (по умолчанию 4h), `-t/--type` (`ban`, `captcha`, `throttle`; по умолчанию ban), `-R/--reason`, `--scope`, `-v/--value`, `-B/--bypass-allowlist`.
Флаги `decisions list`: `-i`, `-r`, `-s` (scope), `--origin`, `-l/--limit`, `--since`, `--until`, `-m/--machine`.

### 5. Allowlist — не банить своё

Обязательно до-massовых запусков: внести доверенные диапазоны (офис, VPN, мониторинг, сканеры).

```bash
# Посмотреть текущие allowlist-парсеры/правила
cscli allowlists list 2>/dev/null || cscli parsers list | grep -i allow

# Правка allowlist: файл в /etc/crowdsec/parsers/s02-enrich/<name>.yaml
cat > /etc/crowdsec/parsers/s02-enrich/local-allowlist.yaml <<'EOF'
name: local/allowlist
description: "Доверенные сети — не банить"
whitelist:
  reason: "trusted internal"
  ip:
    - "10.0.0.0/8"
    - "192.168.0.0/16"
    - "172.16.0.0/12"
EOF
systemctl reload crowdsec
```

Проверьте, что ваши сети действительно не попадают в решения: `cscli decisions list | grep -E '10\.|192\.168\.'` — пусто.

### 6. Разбор ложных срабатываний

Симптом: сервис/пользователь перестал работать, в решениях его IP.

```bash
# 1. Найти решение по IP
cscli decisions list -i 10.10.20.5

# 2. Найти алерт, который его создал (по IP)
cscli alerts list --ip 10.10.20.5 2>/dev/null || cscli alerts list | grep 10.10.20.5

# 3. Увидеть детали алерта (сценарий, события)
cscli alerts inspect <ID>
```

Дальше:
- **Если это внутренний сервис/сканер** → добавить в allowlist (см. п. 5) и снять решение (`cscli decisions delete -i <IP>`).
- **Если сценарий ложный по природе** (например, слишком низкий порог) → скорректировать порог, не отключать сценарий целиком.
- **Если это чужой IP, но реальная атака** → оставить бан, зафиксировать в отчёте.
- **Правило:** не отключать сценарий без записи «почему», не снимать бан «на всякий случай» — сначала алерт.

### 7. Отчёт для регулятора / аудита

Что выгружать:
1. Установленные коллекции/сценарии: `cscli collections list`, `cscli scenarios list`.
2. Активные решения: `cscli decisions list -l 1000` (или `-o json`).
3. Метрики: `cscli metrics` (парсинг, scenarios, buckets).
4. Конфигурация bouncer: файл `/etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml` (без API-ключа! ключ вычистить).
5. Подтверждение, что сервис работает: `systemctl is-active crowdsec`, `systemctl is-active crowdsec-firewall-bouncer`.

```bash
# Выгрузка набора доказательств в один каталог
OUT=/tmp/twin-crowdsec-$(hostname)-$(date +%Y%m%d)
mkdir -p "$OUT"
cscli version > "$OUT/version.txt" 2>&1
cscli bouncers list > "$OUT/bouncers.txt" 2>&1
cscli decisions list -l 1000 > "$OUT/decisions.txt" 2>&1
cscli metrics > "$OUT/metrics.txt" 2>&1
cscli collections list > "$OUT/collections.txt" 2>&1
systemctl is-active crowdsec > "$OUT/service.txt" 2>&1
echo "$OUT"
```

## Проверка результата

```bash
# 1. Агент и bouncer активны
systemctl is-active crowdsec crowdsec-firewall-bouncer

# 2. Решения применяются (IP из тестового ban реально блокируется)
cscli decisions add --ip 198.51.100.77 --duration 1m -R "test"
# с другой машины: ping/curl к сервису должны упасть в timeout
cscli decisions delete --ip 198.51.100.77

# 3. Метрики не пустые: парсер видит события
cscli metrics

# 4. Allowlist работает: внутренние сети не в банах
cscli decisions list | grep -cE '10\.|192\.168\.'   # ожидаемо 0

# 5. Bouncer зарегистрирован и с ключом
cscli bouncers list

# 6. Сценарий локальный виден
cscli scenarios list | grep local
```

## Откат

- **CrowdSec забанил своих / сервис недоступен:** немедленно снять решение `cscli decisions delete -i <IP>`; если банов много — `cscli decisions list` и удалить по одному. Затем добавить диапазон в allowlist.
- **Bouncer сломал сеть после установки:** `systemctl stop crowdsec-firewall-bouncer`, восстановить правила firewall (iptables/nftables из сохранённого дампа или перезагрузка правил), разбираться с конфигом bouncer.
- **Ошибочно установленная коллекция:** `cscli collections remove <name>`, `systemctl reload crowdsec`.
- **Правка сценария сломала парсинг:** вернуть предыдущую версию файла из копии (`/etc/crowdsec/scenarios/`), reload; проверять `cscli metrics` до/после.
- **Перед любым изменением** — копия `/etc/crowdsec` с таймстампом: `cp -a /etc/crowdsec /etc/crowdsec.bak.$(date +%Y%m%d-%H%M%S)`.

## Типовые ошибки и как их отличить

| Симптом | Причина | Как отличить |
|---|---|---|
| `cscli decisions list` пуст, а клиент заблокирован | Блокирует не CrowdSec (fail2ban, firewall) | Проверить firewall и `iptables -L -n`/`nft list ruleset`, `systemctl status fail2ban` |
| Bouncer `list` пуст | Bouncer не зарегистрирован | `cscli bouncers add ...`, проверить `api_key` в конфиге bouncer |
| Агент работает, решений нет | Нет событий в логах/парсер не видит | `cscli metrics` → parsers «lines read» = 0 |
| Все решения только с локального IP | Ложный сценарий/порог | `cscli alerts inspect <id>` → посмотреть сценарий и события |
| `cscli hub update` падает | Нет интернета/закрыт контур | Использовать офлайн-обновление или зеркало; проверить `curl -I https://hub.crowdsec.net` |
| Ошибка после правки YAML | Синтаксис/неизвестное поле | `systemctl status crowdsec`, `journalctl -u crowdsec -n 100` |
| Решение есть, но IP не блокируется | Bouncer не тот (iptables vs nftables) | `cscli bouncers list` показывает `type`; проверить нужный пакет |
| Скрипт разворачивания падает на втором узле | Ключ bouncer одноразовый/уже использован | Выпускать отдельный bouncer и ключ на каждый узел |

## Эскалация и стоп-условия

**Остановиться и позвать человека, если:**

- Заблокирован критичный сервис/мониторинг/сканер/свой офис — сначала снять бан, потом разбираться; фиксировать инцидент.
- Разворачивание на парке идёт вне окна или без списка хостов — остановиться (массовые действия только по явному списку с отчётом по каждому хосту).
- Нужно отключить/ослабить сценарий, чтобы «прошло», — решение ИБ, не исполнителя.
- Правишь firewall-правила напрямую (не через bouncer) — риск потерять доступ, только с консолью/резервным доступом и в окно.
- Требуют выдать API-ключ bouncer или доступ к LAPI — секрет передавать нельзя, только через Vault/менеджер секретов.

**Правило остановки:** два неудачных одинаковых действия подряд — стоп, меняйте гипотезу.

**Кто нужен:** ИБ/аудитор (что прикладывать как доказательство), владелец сервиса (если ложное срабатывание задело пользователей), администратор сети (allowlist для офиса/VPN).

**Нормативка:** требования к защите от сканирования/подбора и журналированию берите из действующей редакции требований регулятора (для paylater.uz — ЦБ РУз). Номера пунктов по памяти не цитируйте — **уточнить формулировку в действующей редакции документа**.