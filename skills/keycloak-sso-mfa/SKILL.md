---
name: keycloak-sso-mfa
description: Keycloak как единый центр идентификации — realm, clients, OIDC/SAML, MFA (OTP/WebAuthn), RBAC через роли и группы, обязательные действия при входе, аудит входов. Применять при подключении приложения или админ-панели к SSO, при включении MFA для VPN и админок, при разборе «не пускает / пускает не туда / украли учётку» и при подготовке контура идентификации к аудиту ИБ.
owner: Михаил Губин
---

# Keycloak: SSO, MFA и RBAC

## Когда применять

- Приложению нужен вход через единый центр: OIDC (web, SPA, мобильные) или SAML (старые корпоративные системы).
- Нужно включить MFA для админ-панелей и VPN-доступа и доказать это выгрузкой для регулятора.
- Нужно раздать права через роли и группы, а не через локальные учётки на каждом сервисе.
- Инцидент: скомпрометированная учётка, массовые неудачные входы, «пользователь видит чужие данные».
- Аудит ИБ: нужен журнал входов, политика паролей, блокировки за брутфорс, ротация client secret.

## Что это даёт (подтверждённый опыт)

- Keycloak внедрён в контур paylater.uz (ИТС, Сен 2025 – Окт 2026) как часть аудита ИБ по требованиям ЦБ РУз; MFA включена для VPN и админ-панелей, RBAC настроен. Каждая мера подтверждена сканом, логом или отчётом для регулятора.
- Keycloak шёл в одном пакете с Vault KV v2, внутренним CA/PKI, CrowdSec и Trivy в CI — то есть идентификация завязана на единый контур, а не на локальные учётки сервисов.
- Матрица доступов и реестр сервисов велись как артефакты аудита: по ним проверялось, что роль у сервиса ровно та, что нужна.

## Границы компетенции

- **Делал сам:** realm и clients, OIDC/SAML-подключение приложений, MFA (OTP, WebAuthn), обязательные действия при входе, роли и группы, аудит событий, ротация client secret.
- **На уровне проектирования:** федерация с LDAP/AD, многоуровневые realm'ы, high-availability кластер Keycloak, кастомные SPI-провайдеры, external storage пользователей.
- **Проверять на месте:** версия Keycloak (в 25+ изменился способ bootstrap-администратора и пути `/auth` убраны по умолчанию), конкретный VPN-шлюз и способ его связки с Keycloak (SAML vs OIDC vs RADIUS), есть ли у вас аппаратные MFA-ключи (WebAuthn/Passkeys).
- **Kubernetes** — средний уровень: проектирование и тестовые контуры, не прод-эксплуатация.

## Предусловия и доступы

1. Адрес Keycloak и учётка с правами realm-admin (или service-account client с ролью `realm-admin`).
2. `kcadm.sh` лежит в дистрибутиве сервера: `/opt/keycloak/bin/kcadm.sh` — отдельно ничего не скачивается.
3. Проверить, что сервер жив и сессия не протухла:

```bash
KC=/opt/keycloak/bin/kcadm.sh
$KC config credentials --server https://sso.example.internal --realm master \
   --user admin            # без --password спросит интерактивно, не светя пароль в истории
$KC config credentials --status
$KC get serverinfo --fields systemInfo > /dev/null   # реальная проверка, а не --status
```

`--status` **всегда возвращает 0**, даже когда вы не залогинены — это отчёт, не тест. Гейтите CI на реальной команде (`get serverinfo`), а не на `--status`.

4. Логин сессия хранится в `~/.keycloak/kcadm.config` (режим 0600) и содержит access- и refresh-токен. Это учётные данные: два скрипта на одном конфиге будут драться за refresh-токен. Каждой задаче — свой `--config /path/to/its.config`.

Подключение к хосту с Keycloak с рабочей машины:

```powershell
powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes ops@sso01 '/opt/keycloak/bin/kcadm.sh get serverinfo --fields systemInfo'"
```

## Порядок работ

### 1. Ментальная модель: каждая команда — это URL

`ENDPOINT` приклеивается к `SERVER/admin/realms/REALM/`. `kcadm.sh get users` — это GET на `/admin/realms/<realm>/users`. Относительный путь резолвится относительно realm, абсолютный (начинается с `http`) используется как есть. `-r REALM` переключает realm внутри пути.

Четыре команды покрывают почти всё:

```bash
kcadm.sh create ENDPOINT [-s field=value ...]   # POST
kcadm.sh get    ENDPOINT                        # GET
kcadm.sh update ENDPOINT [-s field=value ...]   # PUT
kcadm.sh delete ENDPOINT                        # DELETE
```

Флаги, которые реально нужны:

| Флаг | Где | Что делает |
|---|---|---|
| `-s name=value` | create, update | Одно поле. Значение парсится как JSON, если может |
| `-f FILE` / `-f -` | create, update | Тело из файла или stdin |
| `-i` | create | Напечатать только новый id — для `$(...)` |
| `-o N` | get | first=N, смещение страницы |
| `-l N` | get | max=N, размер страницы (по умолчанию 100!) |
| `-q name=value` | get | Query-параметр |
| `--fields a,b` | get | Обрезать ответ до нужных полей |
| `--format csv --noquotes` | get | Голые значения для shell-переменных |
| `-n` | update | Пропустить read-before-write (GET→merge→PUT) |
| `-r REALM` | все | Целевой realm |
| `--config PATH` / `--no-config` | все | Файл сессии или без него |

**Ловушка `-o`:** у `create` это «вывести результат», у `get` — «смещение». Разные команды, разные парсеры.

### 2. Найти id по имени (где на самом деле уходит время)

Почти любой путь хочет внутренний UUID, а вы знаете имя. Это главный источник 404.

```bash
# 1. Захватить при создании
CID=$(kcadm.sh create clients -r demo -s clientId=demo-app -s publicClient=true -i)

# 2. Найти по бизнес-ключу
CID=$(kcadm.sh get clients -r demo -q clientId=demo-app --fields id --format csv --noquotes)

# 3. Дать это специализированным командам
kcadm.sh add-roles -r demo --uusername service-account-ci \
   --cclientid realm-management --rolename view-users
```

Две ловушки при поиске пользователя:

```bash
# Поиск по username — это ПРЕФИКСНЫЙ поиск, пока не сказали иначе
kcadm.sh get users -r demo -q username=u1 -q exact=true --fields id,username --format csv --noquotes

# get users возвращает 100 строк и молчит о остальных
kcadm.sh get users -r demo --fields username --format csv --noquotes | wc -l   # 100
kcadm.sh get users -r demo -l 500 --fields username --format csv --noquotes | wc -l
kcadm.sh get users/count -r demo                                               # 112
```

Скрипт удаления на `| head -1` без `exact=true` удалит не того пользователя.

### 3. Идемпотентный скрипт: create-если-нет, потом update

`create` не идемпотентен и падает с `Client demo-app already exists`, код возврата 1. Desired state держите в `update`, а не в `create`:

```bash
#!/usr/bin/env bash
set -euo pipefail

REALM=demo
CLIENT_ID=web-app
KC=/opt/keycloak/bin/kcadm.sh

id=$($KC get clients -r "$REALM" -q clientId="$CLIENT_ID" --fields id --format csv --noquotes || true)

if [ -z "$id" ]; then
  id=$($KC create clients -r "$REALM" -s clientId="$CLIENT_ID" -s publicClient=true -i)
  echo "created $CLIENT_ID ($id)"
else
  echo "exists  $CLIENT_ID ($id)"
fi

$KC update "clients/$id" -r "$REALM" \
  -s 'redirectUris=["https://app.example.com/*"]' \
  -s 'webOrigins=["https://app.example.com"]' \
  -s enabled=true
```

JSON-массив через `-s` оборачивайте в одинарные кавычки целиком: `-s 'redirectUris=["https://app.example.com/*"]'`. Для всего больше пары полей шлите документ:

```bash
kcadm.sh create roles -r demo -f - <<'EOF'
{ "name": "editor", "description": "can edit" }
EOF
```

### 4. OIDC-клиент для приложения

```bash
# Confidential client (серверное приложение)
CID=$(kcadm.sh create clients -r demo \
  -s clientId=payroll-api \
  -s protocol=openid-connect \
  -s publicClient=false \
  -s serviceAccountsEnabled=true \
  -s standardFlowEnabled=false \
  -s directAccessGrantsEnabled=false \
  -i)

SECRET=$(kcadm.sh get "clients/$CID/client-secret" -r demo --fields value --format csv --noquotes)

kcadm.sh update "clients/$CID" -r demo \
  -s 'redirectUris=["https://payroll.example.internal/callback"]' \
  -s 'webOrigins=["https://payroll.example.internal"]' \
  -s 'attributes["post.logout.redirect.uris"]="https://payroll.example.internal/*"'
```

Правила безопасности, которые стоит соблюдать всегда:

- `redirectUris` — конкретный URI, не `*`. Wildcard в redirect URI — открытая дверь для подмены кода.
- `webOrigins` — конкретный origin, не `+`.
- Для сервисных интеграций — `serviceAccountsEnabled=true` и `standardFlowEnabled=false`, чтобы не было human-логина в обход.
- Secret клиента хранится в Vault, а не в конфиге в git (см. навык `vault-kv-secrets`).

### 5. SAML-клиент для старой корпоративной системы

```bash
SID=$(kcadm.sh create clients -r demo -s clientId=legacy-erp -s protocol=saml -i)

# Экспорт дескриптора SP — отдать владельцу системы
kcadm.sh get "clients/$SID/descriptor" -r demo > /tmp/legacy-erp-saml-metadata.xml
```

Дальше по стороне Keycloak: Keys (подпись/шифрование assertion), Advanced (NameID policy, sign assertions), Mappers (какие claims уходят в assertion).

### 6. MFA: OTP и WebAuthn

**Включить OTP-политику realm'а и required action:**

```bash
# Посмотреть, какие required actions доступны
kcadm.sh get authentication/required-actions -r demo --fields id,priority,type --format csv

# Включить WebAuthn (passwordless / passkeys) как required action, если нужен
kcadm.sh update required-actions/webauthn-register-passwordless -r demo -s enabled=true

# Сбросить OTP конкретному пользователю, чтобы он перенастроил токен
UID=$(kcadm.sh get users -r demo -q username=m.gubin -q exact=true --fields id --format csv --noquotes)
kcadm.sh update "users/$UID/credentials" -r demo 2>/dev/null || true
```

**MFA через conditional/step-up flow** — правильный путь для «админки под MFA, обычный вход без»:

1. Admin Console → Authentication → создайте subflow с условием (например, `User Attribute` или `User Configured by Organization`) и шагом `OTP Form`.
2. Либо используйте step-up: клиент запрашивает более высокий уровень аутентификации через ACR, а ACR маппится на Level of Authentication в настройках realm.
3. Проверьте маппинг ACR → LoA в настройках realm, иначе клиент будет получать не тот уровень.

**Recovery codes** — обязательны, иначе потеря телефона = потеря доступа без процесса:

```bash
kcadm.sh update required-actions/configure-recovery-authn-codes -r demo -s enabled=true
```

### 7. RBAC: роли и группы

```bash
# Realm-роль
kcadm.sh create roles -r demo -f - <<'EOF'
{ "name": "payroll-operator", "description": "Оператор расчёта payroll" }
EOF

# Клиентская роль (для конкретного приложения)
kcadm.sh create "clients/$CID/roles" -r demo -f - <<'EOF'
{ "name": "read-secrets", "description": "Только чтение" }
EOF

# Назначить роль пользователю
UID=$(kcadm.sh get users -r demo -q username=m.gubin -q exact=true --fields id --format csv --noquotes)
kcadm.sh add-roles -r demo --uusername m.gubin --rolename payroll-operator

# Группы: удобно, когда право даётся пачке людей
GID=$(kcadm.sh create groups -r demo -f - <<'EOF'
{ "name": "payroll", "path": "/payroll" }
EOF
)
kcadm.sh update "groups/$GID" -r demo -s 'attributes={}' 2>/dev/null || true
```

Правило: право выдаётся **группе**, а не человеку. Индивидуальные назначения — исключение, и его надо уметь найти в аудите.

### 8. Брутфорс и политика паролей

```bash
# Текущие таймауты сессий
kcadm.sh get realms/demo --fields ssoSessionIdleTimeout,ssoSessionMaxLifespan,accessTokenLifespan

# Включить временную блокировку за неудачные попытки (Admin Console → Realm Settings → Security → Brute Force Detection)
# Параметры: permanentLockout, temporaryLockoutDuration, waitIncrement, maxFailureWait, quickCheckLoginDelay
```

Политику паролей настраивайте через Realm Settings → Login → Password Policy (типы: length, digits, forceExpiredPasswordChange, notUsername, passwordHistory и др.). Для контура с требованиями регулятора фиксируйте, какие именно типы включены, — это артефакт аудита.

### 9. Аудит входов

```bash
# Типы событий и настройки realm'а
kcadm.sh get realms/demo --fields eventsEnabled,eventsExpiration,enabledEventTypes

# Административные события
kcadm.sh get admin-events -r demo 2>/dev/null | head -50
```

Для регулятора выгружайте: включённость аудита, срок хранения, список включённых типов событий, а также выборку по неудачным входам за период.

### 10. Ротация client secret

```bash
# Ротация через Admin Console: Clients → <client> → Client secret Rotation
# Либо вручную: сгенерировать новый secret, переключить потребителя, отозвать старый
kcadm.sh get "clients/$CID/client-secret" -r demo --fields value --format csv --noquotes
```

В Keycloak есть механизм Client Secret Rotation Policy (создаётся в Admin Console) — он даёт период наложения двух секретов, чтобы потребители не отвалились в момент ротации. Используйте его, а не «перевыпусти и молись».

## Проверка результата

```bash
# 1. Сервер отвечает, сессия живая
kcadm.sh get serverinfo --fields systemInfo > /dev/null && echo OK

# 2. Клиент существует и включён
kcadm.sh get clients -r demo -q clientId=payroll-api --fields clientId,enabled,publicClient,protocol

# 3. Redirect URI конкретный, не wildcard
kcadm.sh get "clients/$CID" -r demo --fields redirectUris,webOrigins

# 4. MFA-политика на месте: required actions включены
kcadm.sh get authentication/required-actions -r demo --fields id,enabled --format csv | grep -E 'webauthn|recovery'

# 5. Роли назначены
kcadm.sh get users/m.gubin/role-mappings -r demo 2>/dev/null || \
  kcadm.sh get users -r demo -q username=m.gubin -q exact=true --fields username

# 6. Реальный OIDC-флоу: получить токен и прочитать claims
curl -s -X POST https://sso.example.internal/realms/demo/protocol/openid-connect/token \
  -d grant_type=password -d client_id=payroll-api -d client_secret=$SECRET \
  -d username=testuser -d password=... | jq .

# 7. Discovery-документ доступен
curl -s https://sso.example.internal/realms/demo/.well-known/openid-configuration | jq .issuer
```

Результат зафиксировать: что сделано, чем подтверждено, что осталось, какие риски. Отчёт — в `reports/`, подпись Михаил Губин.

## Откат

- **Не тот клиент:** `kcadm.sh delete clients/$CID -r demo`. Перед удалением выгрузите определение: `kcadm.sh get clients/$CID -r demo > /tmp/client-backup.json`.
- **Сломали flow:** в Admin Console → Authentication → Breached/Disabled flows включите обратно `browser flow`. Не правьте production-flow «на живую» без копии: выгрузите JSON flow до правки.
- **MFA заперла админов:** это самый частый инцидент. Держите заранее заготовленного break-glass-администратора с recovery codes, выданными вне Keycloak (в конверте/менеджере секретов), и проверенный путь восстановления. Никогда не включайте обязательный MFA на всех, не проверив вход под новой политикой.
- **Не та роль:** `kcadm.sh delete-roles -r demo --uusername m.gubin --rolename payroll-operator`.
- **Сессия протухла посреди скрипта:** `Failed to refresh access token - Session not active [invalid_grant]` — перелогиньтесь. Для длинных задач делайте перелогин по расписанию или используйте service-account client.

## Типовые ошибки и как их отличить

| Сообщение | Код | Что значит |
|---|---|---|
| `Resource not found for url: ...` | 1 | В URL напечатано имя там, где нужен UUID, или опечатка в ENDPOINT. В сообщении — точный URL, сверьте его с REST API |
| `HTTP 403 Forbidden` | 1 | Аутентифицирован, но не авторизован. Добавьте роль из `realm-management` |
| `HTTP 401 Unauthorized` | 1 | Не аутентифицирован вовсе. С `--no-config` проверьте флаги учётных данных |
| `Client X already exists` | 1 | `create` не идемпотентен. Сделайте «создай-если-нет → обнови» |
| `Failed to refresh access token - Session not active` | 1 | SSO-сессия за конфигом закончилась. Перелогиньтесь |
| `Session has expired. Login again with 'kcadm.sh config credentials'` | 1 | То же, сообщено до отправки запроса |
| `No server specified. Use --server, or 'kcadm.sh config credentials'.` | 1 | Нет конфига или неверный `--config` |
| `Invalid json representation for UserRepresentation` | 1 | Не то поле в теле; сверьте с UserRepresentation |
| Пользователь «не найден» | — | Поиск по username префиксный. Добавьте `-q exact=true` |
| «Пользователей 100, а должно быть 112» | — | `get` по умолчанию отдаёт 100. Ставьте `-l` и сверяйтесь с `users/count` |

Отдельно: `--status` всегда exit 0 — не используйте его как проверку в CI.

## Эскалация и стоп-условия

**Остановиться и позвать человека, если:**

- Есть риск запереть администраторов: включение обязательного MFA на всех, правка `browser flow`, удаление required actions.
- Нужно тронуть master realm, глобальные роли (`realm-admin`, `admin`) или federation с LDAP/AD.
- Скомпрометирована учётка с правами realm-admin: сначала отозвать сессии и сменить secret, потом разбираться.
- Требуется удалить client, который использует прод-сервис, а владельца вы не нашли.
- Версия Keycloak отличается от той, на которой проверялись команды (пути `/auth`, bootstrap-админ, набор required actions менялись между мажорами).

**Правило остановки:** два неудачных одинаковых действия подряд — стоп. Меняйте гипотезу, а не повторяйте команду.

**Кто нужен:** владелец подключаемого приложения (redirect URI, где хранится secret), ИБ/аудитор (что именно прикладывать как доказательство MFA и RBAC), администратор Keycloak с realm-admin (правки master realm и federation).

**Нормативка:** требования к MFA, журналированию входов и хранению паролей берите из действующей редакции требований регулятора вашего контура (для paylater.uz — ЦБ РУз). Номера пунктов по памяти не цитируйте — **уточнить формулировку в действующей редакции документа**.