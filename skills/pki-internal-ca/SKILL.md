---
name: pki-internal-ca
description: Внутренний удостоверяющий центр и PKI на OpenSSL — Root и Intermediate CA, выпуск и отзыв сертификатов по CSR, CRL и OCSP, контроль сроков и lifecycle, хранение ключей, автоматизация выпуска для сервисов. Применять при создании собственного CA, при выдаче сертификата внутреннему сервису или клиенту, при настройке отзыва и проверке цепочки доверия, при разборе «сертификат не принимается / истёк / отозван».
owner: Михаил Губин
---

# Внутренний CA и PKI на OpenSSL

## Когда применять

- Нужен собственный удостоверяющий центр для внутренних сервисов (mTLS между сервисами, порталы, VPN, внутренние адреса).
- Нужно выпустить, перевыпустить или отозвать сертификат; нужен CRL или OCSP-ответчик.
- Сервис не принимает сертификат: ошибка цепочки, `unable to get local issuer certificate`, `certificate has expired`, `certificate revoked`.
- Готовитесь к аудиту ИБ: нужны политика выпуска, учёт сертификатов, сроки жизни, обращение с ключами.
- Надо автоматизировать выпуск: сервис при старте получает сертификат по CSR без ручной работы.

## Что это даёт (подтверждённый опыт)

- Внутренний CA и PKI развёрнуты и внедрены в контур paylater.uz (ИТС, Сен 2025 – Окт 2026) как часть аудита ИБ по требованиям ЦБ РУз; мера подтверждена выгрузкой конфигурации, журналом выпуска и сканом.
- В Эцплегко (Июл 2018 – Сен 2020) — практика PKI на КриптоПро CSP/DSS: выпуск, замена и валидация сертификатов на Windows, macOS, РЕД ОС и Astra Linux; цепочки доверия, OCSP/CRL; массовая валидация Bash-скриптами (до 100 сертификатов в месяц).
- Там же — ViPNet-туннели и клиентские сертификаты: понимание, как сертификат встраивается в туннель и в проверку подлинности узла.

## Границы компетенции

- **Делал сам:** Root/Intermediate CA на OpenSSL, политика выпуска по CSR, SAN-расширения, CRL, OCSP-проверка, учёт сроков, автоматизация через bash/Ansible, проверка цепочек.
- **На уровне проектирования:** HSM и защищённое хранение корневого ключа (PKCS#11, YubiHSM, КриптоПро DSS), дизайн двухуровневой PKI с geographically separated root, cross-certification.
- **Проверять на месте:** какая версия OpenSSL (в 3.x поменялись провайдеры и часть флагов), нужен ли ГОСТ-профиль (это отдельный навык `gost-kriptopro-vipnet`), какая целевая среда доверяет CA: только Linux, или ещё Windows/ESXi/Android.
- **Не обещаю:** сертификацию по ГОСТ/ФСТЭК, выдачу квалифицированных ЭП — это через КриптоПро УЦ и аккредитованных УЦ, не самодельный OpenSSL.

## Предусловия и доступы

1. Узел/машина для CA с закрытым доступом (отдельный хост, не сервисный). Root-ключ на это узле хранится зашифрованным (passphrase) или в HSM.
2. OpenSSL 3.x (проверить: `openssl version -a`).
3. Каталог PKI с правами не шире `0700`, владелец — пользователь CA.
4. Держать CI/автоматизацию **не под root-ключом**: автоматизация выпуска работает с Intermediate CA, его ключом.
5. Каналы: для отдачи CRL/OCSP нужен HTTP(S)-доступный endpoint (nginx).

Схема, которая проверена практикой и к которой стоит стремиться:

```
Root CA (offline, 10-20 лет, RSA 4096 / ECDSA P-384, только подпись CA)
  └─ Intermediate CA (online, 3-5 лет, подпись сертификатов сервисов, ключ в защищённом каталоге)
       ├─ leaf: сервисы (90-365 дней, SAN: DNS/IP)
       ├─ leaf: клиенты mTLS (365 дней)
       └─ CRL / OCSP-ответчик (OCSP через Intermediate)
```

## Порядок работ

### 1. Развернуть структуру PKI

```bash
PKI=/etc/pki/internal
mkdir -p "$PKI"/{root,intermediate,leaf,crl,private,ocsp}
chmod 700 "$PKI" "$PKI/private" "$PKI/root" "$PKI/intermediate"
cd "$PKI"

# Файлы учёта Intermediate (нужны для CRL и serial)
: > intermediate/index.txt
echo 1000 > intermediate/serial
echo 1000 > intermediate/crlnumber
```

### 2. Root CA (создаём один раз, ключ — максимально изолированно)

```bash
# Конфиг Root CA
cat > root/root.cnf <<'EOF'
[req]
default_bits       = 4096
prompt             = no
default_md         = sha256
distinguished_name = dn
x509_extensions    = v3_root

[dn]
O  = Example Internal
CN = Example Internal Root CA

[v3_root]
basicConstraints       = critical, CA:TRUE
keyUsage               = critical, keyCertSign, cRLSign
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid:always
EOF

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 \
        -aes-256-cbc -out root/root.key
openssl req -x509 -new -key root/root.key -sha256 -days 7300 \
        -config root/root.cnf -out root/root.crt

openssl x509 -in root/root.crt -noout -subject -issuer -dates
```

Ключ Root — в бэкап на офлайн-носитель (две копии, раздельное хранение), не в git, не в общий Vault без необходимости. Пароль помнить вы не сможете — храните в менеджере секретов с MFA.

### 3. Intermediate CA

```bash
cat > intermediate/int.cnf <<'EOF'
[req]
default_bits       = 4096
prompt             = no
default_md         = sha256
distinguished_name = dn
x509_extensions    = v3_intermediate

[dn]
O  = Example Internal
CN = Example Internal Issuing CA

[v3_intermediate]
basicConstraints       = critical, CA:TRUE, pathlen:0
keyUsage               = critical, keyCertSign, cRLSign
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid:always
EOF

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 \
        -aes-256-cbc -out intermediate/int.key
openssl req -new -key intermediate/int.key -config intermediate/int.cnf \
        -out intermediate/int.csr

# Подпись Intermediate ключом Root (готовый CSR, расширения — из int.cnf)
openssl x509 -req -in intermediate/int.csr \
        -CA root/root.crt -CAkey root/root.key -CAcreateserial \
        -out intermediate/int.crt -days 1825 -sha256 \
        -extfile intermediate/int.cnf -extensions v3_intermediate

openssl verify -CAfile root/root.crt intermediate/int.crt
```

После подписи Intermediate ключ Root **убрать с рабочей машины** (оставить только копию в сейфе/HSM). Дальнейшие действия — только с Intermediate.

### 4. Конфиг Intermediate для выпуска и CRL

```bash
cat > intermediate/ca.cnf <<'EOF'
[ca]
default_ca = CA_default

[CA_default]
dir               = /etc/pki/internal/intermediate
database          = $dir/index.txt
new_certs_dir     = $dir/newcerts
certificate       = $dir/int.crt
private_key       = $dir/int.key
serial            = $dir/serial
crlnumber         = $dir/crlnumber
default_md        = sha256
default_days      = 365
default_crl_days  = 14
policy            = policy_loose
x509_extensions   = v3_leaf
copy_extensions   = none
unique_subject    = no

[policy_loose]
commonName        = supplied
organizationName  = optional
organizationalUnitName = optional
countryName       = optional
emailAddress      = optional

[v3_leaf]
basicConstraints       = critical, CA:FALSE
keyUsage               = critical, digitalSignature, keyEncipherment
extendedKeyUsage       = serverAuth, clientAuth
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid, issuer
crlDistributionPoints  = URI:http://pki.internal/crl/int.crl
authorityInfoAccess    = OCSP;URI:http://ocsp.pki.internal
EOF
mkdir -p intermediate/newcerts
```

`copy_extensions = none` — значит SAN приходит не из CSR, а задаётся при выпуске. Это безопаснее: нельзя попросить в CSR чужой домен и получить его.

### 5. Выпуск сертификата по CSR

```bash
# 1. Заказчик присылает CSR (создаёт у себя, приватный ключ НИКУДА не уходит)
#    openssl req -new -newkey rsa:2048 -nodes -keyout svc.key -out svc.csr \
#      -subj "/CN=payroll.internal"

# 2. CA выпускает сертификат с SAN из конфига
cat > /tmp/ext-payroll.cnf <<'EOF'
subjectAltName = DNS:payroll.internal, DNS:payroll.example.internal, IP:10.10.20.15
EOF

openssl ca -batch -config intermediate/ca.cnf \
        -in /tmp/payroll.csr \
        -out leaf/payroll.crt \
        -days 365 \
        -notext \
        -extfile /tmp/ext-payroll.cnf

# 3. Проверить, что вышло
openssl x509 -in leaf/payroll.crt -noout -subject -issuer -dates
openssl x509 -in leaf/payroll.crt -noout -ext subjectAltName
openssl verify -CAfile root/root.crt -untrusted intermediate/int.crt leaf/payroll.crt
```

`openssl ca` пишет каждую выдачу в `index.txt`. Не выпускайте сертификаты напрямую `openssl x509 -req`, если хотите потом нормально делать CRL: без `index.txt` сертификат нечем отозвать в централизованном порядке.

### 6. Отзыв и CRL

```bash
# Отозвать сертификат (причина: keyCompromise, superseded, cessationOfOperation и т.п.)
openssl ca -config intermediate/ca.cnf -revoke leaf/payroll.crt -crl_reason superseded

# Пересобрать CRL
openssl ca -config intermediate/ca.cnf -gencrl -out crl/int.crl

# При необходимости — в DER (некоторые клиенты хотят DER)
openssl crl -in crl/int.crl -outform DER -out crl/int.der

# Что в CRL
openssl crl -in crl/int.crl -noout -lastupdate -nextupdate -text | head -30
```

Раздача CRL: `http://pki.internal/crl/int.crl` через nginx; `default_crl_days = 14` значит, что CRL живёт две недели — автообновление ставить в cron, иначе клиенты начнут ругаться на просроченный CRL.

```cron
# /etc/cron.d/pki-crl
17 3 * * * root openssl ca -batch -config /etc/pki/internal/intermediate/ca.cnf -gencrl -out /etc/pki/internal/crl/int.crl && install -m 644 /etc/pki/internal/crl/int.crl /var/www/pki/crl/int.crl
```

### 7. OCSP-проверка (без ответчика и с ответчиком)

```bash
# Проверка статуса по OCSP-URL из самого сертификата
openssl x509 -in leaf/payroll.crt -noout -ocsp_uri

# Запрос к ответчику (важен порядок: -issuer перед -cert)
openssl ocsp -issuer intermediate/int.crt -cert leaf/payroll.crt \
        -url http://ocsp.pki.internal -resp_text \
        -CAfile root/root.crt -verify_other intermediate/int.crt

# Сохранить ответ и проверить его позже
openssl ocsp -issuer intermediate/int.crt -cert leaf/payroll.crt \
        -url http://ocsp.pki.internal -respout /tmp/ocsp.resp

# Проверить цепочку с проверкой отзыва по CRL
openssl verify -CAfile root/root.crt -untrusted intermediate/int.crt \
        -crl_check -CRLfile crl/int.crl leaf/payroll.crt
```

Как поднять OCSP-ответчик: `openssl ocsp -index intermediate/index.txt -port 8888 -rsigner ocsp/ocsp.crt -rkey ocsp/ocsp.key -CA intermediate/int.crt -nrequest 10000` за nginx/HAProxy, либо готовое решение (EJBCA, step-ca, Vault PKI). Для внутреннего контура на 100-300 сертификатов CRL — проще и надёжнее OCSP; OCSP имеет смысл, когда клиентов много или CRL разрастается.

### 8. Учёт сроков (lifecycle)

Регулярная проверка — со стороны CA и со стороны сервиса:

```bash
# Все сертификаты, истекающие в ближайшие 30 дней
find leaf/ -name '*.crt' -print0 | while IFS= read -r -d '' f; do
  if ! openssl x509 -in "$f" -noout -checkend $((30*86400)) 2>/dev/null; then
    echo "EXPIRES <30d: $(openssl x509 -in "$f" -noout -enddate -subject)"
  fi
done

# Проверка одного сертификата на хосте (rc 0 — валиден)
openssl x509 -in /etc/nginx/ssl/site.crt -noout -checkend 604800 && echo "valid > 7d"

# Сверка: сроки всех выпущенных
openssl ca -config intermediate/ca.cnf -status 2>/dev/null | head -20
```

Правило сроков: leaf — 90–365 дней (автоперевыпуск), Intermediate — 3–5 лет, Root — 10–20 лет. Проверка продления — минимум за 30 дней до истечения; алерт в мониторинге — за 30 и за 7 дней.

### 9. Автоматизация выпуска

Три рабочих варианта, от простого к сложному:

1. **Bash-скрипт вокруг `openssl ca`** (как выше) + запись в журнал (журнал = `index.txt` + свой CSV с владельцем, назначением, сроком).
2. **Ansible** — задачи `openssl_certificate` / `openssl_csr` / `openssl_privatekey` (коллекция `community.crypto`), с проверкой `openssl x509 -checkend`.
3. **Vault PKI secret engine** — если Vault уже есть: выдача по короткому TTL и авто-перевыпуск (Vault Agent), роли и политики, как у KV. (Если Vault в контуре — это предпочтительный вариант для сервисов.)

Минимальный скрипт выпуска (`issue.sh`), который можно положить в репозиторий:

```bash
#!/usr/bin/env bash
set -euo pipefail
CN=$1; SAN=$2; DAYS=${3:-365}
PKI=/etc/pki/internal
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$work/$CN.key"
chmod 600 "$work/$CN.key"
openssl req -new -key "$work/$CN.key" -subj "/CN=$CN" -out "$work/$CN.csr"

printf 'subjectAltName = %s\n' "$SAN" > "$work/ext.cnf"
openssl ca -batch -config "$PKI/intermediate/ca.cnf" \
  -in "$work/$CN.csr" -out "$PKI/leaf/$CN.crt" -days "$DAYS" -notext -extfile "$work/ext.cnf"

openssl verify -CAfile "$PKI/root/root.crt" -untrusted "$PKI/intermediate/int.crt" "$PKI/leaf/$CN.crt"
echo "issued $CN for $DAYS days"
```

## Проверка результата

```bash
# 1. Цепочка полная: leaf — intermediate — root
openssl verify -CAfile root/root.crt -untrusted intermediate/int.crt leaf/payroll.crt
# leaf/payroll.crt: OK

# 2. Сертификат содержит SAN, а не только CN
openssl x509 -in leaf/payroll.crt -noout -ext subjectAltName

# 3. Сроки контролируются
openssl x509 -in leaf/payroll.crt -noout -dates

# 4. Ключ не уходил из CA лишним людям, права на private — 600
stat -c '%a %n' intermediate/int.key root/root.key

# 5. Отзыв работает
openssl ca -config intermediate/ca.cnf -revoke leaf/old.crt -crl_reason superseded
openssl ca -config intermediate/ca.cnf -gencrl -out crl/int.crl
openssl verify -CAfile root/root.crt -untrusted intermediate/int.crt \
     -crl_check -CRLfile crl/int.crl leaf/old.crt
# ожидаемо: certificate revoked

# 6. Живой сервис принимает
openssl s_client -connect payroll.internal:443 -servername payroll.internal \
     -CAfile root/root.crt -verify_return_error </dev/null | grep -E 'Verify return code|Verification'

# 7. С алертами мониторинга: счётчик истекающих сертификатов
find leaf -name '*.crt' -print0 | xargs -0 -I{} sh -c \
  'openssl x509 -in "{}" -noout -enddate | cut -d= -f2' | sort | head
```

## Откат

- **Ошибочно выпущен сертификат:** `openssl ca -config intermediate/ca.cnf -revoke leaf/x.crt -crl_reason superseded`, затем пересобрать CRL (см. выше) и раздать новую CRL.
- **Ключ Intermediate скомпрометирован:** перевыпустить Intermediate от Root и раздать новый intermediate bundle всем потребителям — это плановое действие с окном, не «пересоздать сейчас». До этого — отозвать Intermediate в Root-CA (у вас должна быть настроена соответствующая запись), пересобрать Root CRL.
- **Ключ Root скомпрометирован:** это инцидент. Перевыпуск всего PKI: новый Root, новые intermediate, новые leaf, обновление trust store на всех узлах. Планировать заранее и держать Root офлайн.
- **Просрочили CRL:** клиенты начнут отвергать все сертификаты, если требуют строгую проверку. Быстро пересобрать CRL и убедиться, что новый файл уже раздали (кэш CDN/nginx).
- **Неверный SAN выпущен:** отозвать и выпустить заново. Не «подправить сертификат» — подпись станет невалидной.
- **Запретили утечку leaf-ключа:** `-revoke` + перевыпуск, проверить, что в логах нет старого ключа.

## Типовые ошибки и как их отличить

| Сообщение | Что значит | Как отличить |
|---|---|---|
| `unable to get local issuer certificate` | В trust store нет Intermediate | Цепочка неполная; `openssl s_client -showcerts` см. кем подписан |
| `unable to get local issuer certificate` даже с root | Нет intermediate в цепочке на сервере | Сервер отдаёт только leaf; в nginx `ssl_certificate` = fullchain (leaf + intermediate) |
| `certificate has expired` | Истёк срок | `openssl x509 -noout -dates` |
| `certificate revoked` | Есть в CRL | `openssl crl -in crl.pem -noout -text` |
| `unable to use specified CA cert` / `bad decrypt` | Не тот пароль ключа | Неверный passphrase при `openssl ca` |
| `error using config` / `unknown option` | Не тот `[section]` в конфиге | `openssl ca -config ... -name CA_default` — явно указать секцию |
| `TXT_DB error number 2` | В `index.txt` уже есть запись с таким же subject при `unique_subject=yes` | В ca.cnf поставить `unique_subject = no` или новый CN |
| `certificate unknown` (клиент) | Проверка OCSP недоступна | `openssl ocsp -url ...` вручную |
| Сертификат работает на Linux, но не на Windows | Корневой CA не добавлен в доверенные | winst/`certlm.msc` → Trusted Root; нужна политика распространения |
| `SAN` нет, только CN | Современные браузеры и Go не принимают CN | Выпускать с `subjectAltName` |

## Эскалация и стоп-условия

**Остановиться и позвать человека, если:**

- Компрометация или подозрение на компрометацию Root/Intermediate ключа — это инцидент уровня ИБ, не рутина.
- Нужно расширить доверие к внутреннему Root на внешние системы (партнёры, госуслуги, внешние клиенты) — решение владельца и ИБ.
- Требуется использовать ГОСТ-криптографию или выдачу квалифицированной ЭП — это `gost-kriptopro-vipnet`, не самодельный CA.
- Ключ хранился на общем сервере или в репозитории — инцидент, перевыпуск.
- Версия OpenSSL на CA отличается от той, на которой проверялись команды (в 3.x другой синтаксис провайдеров и часть флагов `x509 -ext`).

**Правило остановки:** два неудачных одинаковых действия подряд — стоп. Меняйте гипотезу.

**Кто нужен:** владелец сервиса (SAN, срок, кто владелец ключа), ИБ/аудитор (политика выпуска, сроки, что приложить к отчёту), администратор Root-ключа (для операций с Root).

**Нормативка:** требования к PKI, срокам действия, хранению ключей и отзыву сертификатов берите из действующей редакции требований регулятора вашего контура (для paylater.uz — ЦБ РУз; для госзакупок и ЭП — 63-ФЗ). Номера пунктов по памяти не цитируйте — **уточнить формулировку в действующей редакции документа**.