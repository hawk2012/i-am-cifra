---
name: vault-kv-secrets
description: Настройка и эксплуатация HashiCorp Vault KV v2 — политики, AppRole и Kubernetes auth, ротация секретов, версии и лимиты хранения, аудит-устройство, перенос секретов из «конвертика». Применять при выдаче и отзыве доступов к секретам, при подключении сервиса к Vault, при подготовке Vault к аудиту ИБ и при разборе «секрет утекает / не читается / не ротируется».
owner: Михаил Губин
---

# HashiCorp Vault KV v2: секреты, доступы, ротация

## Когда применять

- Сервису нужен секрет (пароль БД, токен провайдера, ключ подписи), который нельзя держать в env-файле, в git или в переменной CI.
- Нужно выдать доступ по принципу «только свой путь», отозвать его и доказать это сканом или логом.
- Секрет скомпрометирован или истёк срок — нужна ротация без простоя сервиса.
- Секреты лежат в «конвертике» (`.env`, зашитые в образы, пароли в скриптах) и их надо перевести в Vault.
- Готовитесь к аудиту ИБ: нужен аудит-лог всех обращений к секретам и матрица «кто что читает».

## Что это даёт (подтверждённый опыт)

- HashiCorp Vault KV v2 с ротацией внедрён в контур paylater.uz (ИТС, Сен 2025 – Окт 2026) как часть аудита ИБ по требованиям ЦБ РУз; каждая мера подтверждена сканом, логом или отчётом для регулятора.
- Матрица доступов и реестр сервисов велись как артефакты аудита — по ним проверялось, что у сервиса нет доступа к чужому пути.
- Vault входил в один пакет с Keycloak, внутренним CA/PKI, CrowdSec и MFA для VPN и админ-панелей: секреты завязаны на единый контур идентификации, а не живут отдельно.

## Границы компетенции

- **Делал сам:** политика KV v2 под конкретный сервис, AppRole и Kubernetes auth, ротация значений, аудит-устройство, выгрузка доказательств для аудита.
- **На уровне проектирования:** топология кластера (Raft/Consul/HCP), процедура unseal и auto-unseal, Shamir-ключи, rekey, replication, performance/DR-кластеры. Конкретную схему развёртывания проверяйте по вашему стенду — в опыте она не зафиксирована.
- **Проверять на месте:** версия Vault (флаг `-mount` у `vault kv` требует Vault ≥ 1.11; на старых — путь `secret/data/...`), включён ли KV v2 или KV v1 в вашем маунте, есть ли Enterprise-фичи (templated policies, sentinel).
- **Kubernetes** — средний уровень: проектирование и тестовые контуры, не прод-эксплуатация. Манифесты для теста пишите уверенно, прод-миграцию не обещайте.

## Предусловия и доступы

1. Сеть до Vault: адрес и порт (по умолчанию 8200), TLS-сертификат. `VAULT_SKIP_VERIFY` — только для отладки, не в проде.
2. Токен с правами на создание политик и auth-методов (root или отдельная admin-политика). Root в проде — только с записью в журнал изменений.
3. Проверить состояние: sealed/unsealed, HA, версия.
4. Для Kubernetes auth — доступ к `kubectl` и право создавать ClusterRoleBinding с `system:auth-delegator`.
5. Зафиксировать переменные, чтобы не путать стенды:

```bash
export VAULT_ADDR="https://vault.example.internal:8200"
export VAULT_NAMESPACE=""            # если используете namespaces
vault status
vault secrets list -detailed
```

Подключение к Linux-узлу с Vault с рабочей машины (Windows, Git Bash/MSYS2):

```powershell
powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes ops@vault01 'vault status; vault secrets list -detailed'"
```

Режим по умолчанию — `read` (только диагностика). Всё из раздела «Порядок работ», что меняет состояние, — это `change`: нужно подтверждение, а для `prod` — окно работ.

## Порядок работ

### 1. Включить KV v2 и задать дефолты маунта

```bash
# Проверить, нет ли уже KV v1 на этом пути — иначе конфликт
vault secrets list -detailed | grep -i kv

vault secrets enable -path=secret -version=2 kv

# Дефолты маунта: сколько версий хранить и через какое время удалять версию
vault secrets tune -max-versions=10 -delete-version-after=720h secret
```

`-delete-version-after` принимает формат длительности (`720h`, `3h25m19s`). Значение больше, чем задано в маунте, будет ограничено значением маунта.

### 2. Политика под сервис (минимальные права)

Для KV v2 в политике **два разных пути**: данные лежат в `secret/data/...`, метаданные и список — в `secret/metadata/...`. Без `metadata` не работают `list` и `metadata get`.

```bash
cat > /tmp/app-payroll.hcl <<'EOF'
# Чтение своих секретов
path "secret/data/payroll/*" {
  capabilities = ["read"]
}

# Метаданные и список ключей — иначе list/metadata не работают
path "secret/metadata/payroll/*" {
  capabilities = ["list", "read"]
}

# Явный запрет на всё остальное в движке — страховка от широкой политики по наследству
path "secret/data/*" {
  capabilities = ["deny"]
}
EOF

vault policy write app-payroll /tmp/app-payroll.hcl
vault policy read app-payroll
```

Capabilities: `create`, `read`, `update`, `patch`, `delete`, `list`, `sudo`, `deny`. `deny` перекрывает всё остальное в совпадающем пути — используйте как страховку, а не как единственный механизм.

### 3. AppRole для машин и сервисов без Kubernetes

```bash
vault auth enable approle

vault write auth/approle/role/app-payroll \
    token_type=batch \
    secret_id_ttl=10m \
    token_ttl=20m \
    token_max_ttl=30m \
    secret_id_num_uses=40 \
    policies=app-payroll

# RoleID — не секрет, передавать открыто можно
vault read -field=role_id auth/approle/role/app-payroll/role-id

# SecretID — секрет. Выдавать response-wrapped, чтобы не светился в логах
vault write -format=json -f auth/approle/role/app-payroll/secret-id \
    | jq -r '.wrapped_token'
```

Логин приложения:

```bash
vault write -field=token auth/approle/login role_id=<ROLE_ID> secret_id=<SECRET_ID>
```

Что соблюдать: `token_type=batch` (нет lease и продления, дешевле по памяти), короткий `secret_id_ttl`, `secret_id_num_uses` как ограничитель украденного SecretID, `secret_id_bound_cidrs` — если знаете IP нод.

### 4. Kubernetes auth для подов

```bash
vault auth enable kubernetes

# Вариант «Vault внутри кластера»: reviewer-токен и CA берутся из смонтированного
# ServiceAccount и можно не указывать (Vault >= 1.9.3 перечитывает файл сам)
vault write auth/kubernetes/config \
    kubernetes_host="https://$KUBERNETES_SERVICE_HOST:$KUBERNETES_SERVICE_PORT"

# Либо явно:
vault write auth/kubernetes/config \
    token_reviewer_jwt="<REVIEWER_JWT>" \
    kubernetes_host=https://kube-api.internal:6443 \
    kubernetes_ca_cert=@/etc/kubernetes/pki/ca.crt

vault write auth/kubernetes/role/app-payroll \
    bound_service_account_names=payroll \
    bound_service_account_namespaces=payroll \
    policies=app-payroll \
    audience=payroll \
    ttl=1h
```

На Kubernetes ≥ 1.21 проверьте `disable_iss_validation`: для новых маунтов по умолчанию `true`, для старых нужно ставить явно.

```bash
vault read -field=disable_iss_validation auth/kubernetes/config
```

Логин пода:

```bash
vault write -field=token auth/kubernetes/login role=app-payroll \
    jwt="$(cat /var/run/secrets/kubernetes.io/serviceaccount/token)"
```

### 5. Запись и чтение секретов

```bash
# Запись — создаёт новую версию
vault kv put -mount=secret payroll/db password='S0me-Str0ng-Pass' user=payroll_app

# Чтение текущей версии
vault kv get -mount=secret payroll/db

# Конкретная версия и отдельный ключ
vault kv get -mount=secret -version=1 payroll/db
vault kv get -mount=secret -field=password payroll/db

# Точечное обновление без перезаписи остальных полей
vault kv patch -mount=secret payroll/db user=payroll_app_v2

# Сравнение-и-запись (защита от потерянного обновления)
vault kv metadata put -mount=secret -cas-required payroll/db
vault kv put -mount=secret -cas=2 payroll/db password='New-Pass'
```

### 6. Ротация

Ротация в KV v2 — это запись нового значения (новая версия) плюс перечитывание приложения. **KV v2 сам пароли не генерирует**: для автоматической генерации нужен движок `database` (dynamic secrets) или внешний генератор.

```bash
# 1. Новое значение — старая версия остаётся доступной
NEW=$(openssl rand -base64 24)
vault kv put -mount=secret payroll/db password="$NEW"

# 2. Убедиться, что версия сменилась
vault kv metadata get -mount=secret payroll/db | grep -E 'current_version|oldest_version'

# 3. Перезапустить приложение / перечитать секрет через Vault Agent

# 4. Только после подтверждения, что сервис работает, удалить старые версии
vault kv delete -mount=secret -versions=1 payroll/db
```

Лимит времени жизни версии:

```bash
vault kv metadata put -mount=secret -delete-version-after=168h payroll/db
```

**Важно и честно:** у KV v2 **нет lease и TTL у самого секрета** — KV хранит статические значения. Понятия lease/TTL в Vault относятся к (а) токенам доступа и (б) dynamic secrets (движки `database`, `aws`, `pki`, `transit`). Если нужна автоматическая ротация с истечением срока жизни учётки БД — это движок `database`, а не KV.

### 7. Аудит-устройство

```bash
# Минимум два устройства: если все недоступны, Vault перестаёт обслуживать API
vault audit enable file file_path=/var/log/vault_audit.log
vault audit list
```

Опции устройства: `hmac_accessor=false` (не хешировать accessor — удобно для разбора, менее безопасно), `elide_list_responses=true` (не писать тела LIST-ответов — экономит место).

Разбор: в audit-логе по умолчанию хешируются (HMAC-SHA256) строковые значения. Ищите не по значению секрета, а по `request.path`, `request.operation`, `auth.display_name`.

```bash
grep -F 'payroll/db' /var/log/vault_audit.log | tail -50 \
  | jq -c '{op:.request.operation, path:.request.path, who:.auth.display_name, t:.time}'
```

### 8. Миграция секретов из «конвертика»

Порядок, который не роняет прод:

1. **Инвентаризация.** Найти все места, где секрет лежит вне Vault:

```bash
grep -rInE '(password|passwd|secret|token|api_key|apikey)[[:space:]]*[:=]' \
  --include='*.yml' --include='*.yaml' --include='*.env' --include='*.json' \
  --include='*.sh' --include='*.go' --include='*.py' . \
  | grep -viE '(example|placeholder|changeme|<|\$\{)' > /tmp/secrets-inventory.txt
```

2. **Один секрет — одна запись:** `secret/data/<service>/<purpose>`.
3. **Переключение потребителя** — приложение читает из Vault (Vault Agent template или SDK). Старый источник оставить на время отладки.
4. **Проверить, что старый источник не используется** — по логам приложения и по audit-логу Vault.
5. **Уничтожить старый секрет и отротировать значение** — старое значение уже было в открытом виде, простого удаления мало.
6. **Доказательство для аудита:** инвентаризация «до», лог переключения, audit-лог Vault с чтением нового пути, отчёт об отзыве старых доступов.

```bash
# Массовая запись из подготовленного env-файла (один сервис)
while IFS='=' read -r key value; do
  [ -z "$key" ] && continue
  vault kv put -mount=secret "payroll/$key" "$key=$value"
done < /tmp/payroll-secrets.env
```

## Проверка результата

```bash
# 1. Политика действует: чужой путь под этой политикой не читается
VAULT_TOKEN=$(vault token create -policy=app-payroll -ttl=5m -format=json | jq -r .auth.client_token)
VAULT_TOKEN=$VAULT_TOKEN vault kv get -mount=secret payroll/other-service
# Ожидаемо: permission denied

# 2. Свой путь читается
VAULT_TOKEN=$VAULT_TOKEN vault kv get -mount=secret -field=password payroll/db

# 3. Версии и лимиты на месте
vault kv metadata get -mount=secret payroll/db

# 4. Аудит пишет
vault audit list
tail -1 /var/log/vault_audit.log | jq .

# 5. Оба auth-метода логинятся
vault write -field=token auth/approle/login role_id=... secret_id=...
vault write -field=token auth/kubernetes/login role=app-payroll jwt=...

# 6. Секрета нет в открытом виде в репозитории
grep -rInE '(password|secret|token)[[:space:]]*[:=][[:space:]]*[^$<{]' --include='*.yml' . | wc -l
```

Результат зафиксировать: что сделано, чем подтверждено, что осталось, какие риски. Отчёт — в `reports/`, подпись Михаил Губин.

## Откат

- **Не та политика:** `vault policy delete app-payroll`, пересоздать из предыдущей версии `.hcl` (храните в git). Токены, выданные под старой политикой, отозвать: `vault token revoke -accessor <accessor>`.
- **Записали не то значение:** KV v2 хранит версии — `vault kv rollback -mount=secret -version=<N> payroll/db` или `vault kv get -version=<N>` + `vault kv put` со старым значением.
- **Случайно удалили версию:** `vault kv undelete -mount=secret -versions=<N> payroll/db` — пока не истёк `delete_version_after` и версия не уничтожена через `destroy`.
- **Сломали auth-метод:** `vault auth disable approle` убирает метод целиком; безопаснее отозвать роль: `vault delete auth/approle/role/app-payroll`.
- **Аудит-устройство забивает диск:** `vault audit disable file/<path>`. После отключения пересчитать хеши старых записей нельзя.
- **Vault недоступен, а сервису нужны секреты:** аварийный путь — Vault Agent с закешированными секретами на диске (`cache` в конфиге агента). Это осознанное временное решение, фиксируйте в журнале инцидента.

## Типовые ошибки и как их отличить

| Симптом | Причина | Как отличить |
|---|---|---|
| `permission denied` при `list`, но `get` работает | В политике нет `secret/metadata/...` | `vault token capabilities -mount=secret secret/metadata/payroll/db` |
| `permission denied` при записи | Дана только `read`; для записи нужны `create`+`update` (или `patch`) | `vault token capabilities` по пути `secret/data/...` |
| `path-not-found` на `vault kv get secret/foo` | Путь без `/data/` — синтаксис KV v1 | `vault kv get -mount=secret foo` или `secret/data/foo` |
| Секрет читается, но приложение не видит изменений | Приложение читает секрет один раз при старте | Проверить перечитывание конфига; Vault Agent template перезаписывает файл |
| Vault отказывает API (503) | Недоступно **все** audit-устройства | `vault audit list` + проверка диска и прав на файл лога |
| Скрипт падает на повторном запуске | `vault policy write` / `auth enable` падают на существующем пути | Делать «создай-если-нет → обнови» |
| Секрет «утёк», но в audit-логе не видно | Значение хешируется HMAC; либо читали по старому пути вне Vault | Искать по `request.path`, а не по значению |
| Kubernetes auth: `permission denied` при логине | У ServiceAccount нет доступа к TokenReview API | ClusterRoleBinding на `system:auth-delegator` |

## Эскалация и стоп-условия

**Остановиться и позвать человека, если:**

- Нужно отозвать или пересоздать root-токен, тронуть unseal-процедуру, Shamir-ключи, rekey.
- Есть подозрение на компрометацию Vault: неизвестные чтения чужих путей в audit-логе, неизвестный AppRole/K8s-role, аномальный рост обращений.
- Ротация затрагивает секреты платёжного контура, а окна обслуживания нет.
- Требуется удалить версию секрета, которая может понадобиться для расшифровки исторических данных.
- Политика даёт доступ к `*` или к чужому пути — это не «настроить», это инцидент доступа: эскалировать владельцу сервиса и ИБ.

**Правило остановки:** два неудачных одинаковых действия подряд — стоп. Меняйте гипотезу, а не повторяйте команду.

**Кто нужен:** владелец сервиса-потребителя (подтвердить переключение), ИБ/аудитор (формулировки мер и что прикладывать к отчёту), администратор Vault с root-доступом (операции из первого списка).

**Нормативка:** конкретные требования к хранению и ротации секретов берите из действующей редакции требований регулятора вашего контура (для paylater.uz — ЦБ РУз). Номера пунктов по памяти не цитируйте — **уточнить формулировку в действующей редакции документа** и сверять с тем, что уже принято аудитором.