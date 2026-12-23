---
name: tls-hardening
description: Аудит и усиление TLS на парке узлов — инвентаризация endpoint'ов, вывод TLS 1.0/1.1 и 3DES, настройка TLS 1.2/1.3 и шифр-наборов, обновление nginx (в т.ч. 1.18 → 1.30.4), проверка openssl/nmap/testssl-подобными средствами, доказательства для аудита. Применять при подготовке к аудиту TLS, при разборе «браузер пишет небезопасно», при смене версии nginx и при проверке конфигурации после правок.
owner: Михаил Губин
---

# Аудит и усиление TLS

## Когда применять

- Нужно провести аудит TLS на парке узлов: что слушает, какие протоколы, какие шифры.
- Требуется вывести TLS 1.0/1.1 и 3DES (и прочие слабые наборы), оставить TLS 1.2/1.3.
- Обновление nginx (в подтверждённом опыте 1.18 → 1.30.4) и проверка, что после обновления конфиг не сломался.
- Аудитор требует доказательство: скан с узла, конфиг, отчёт.
- Разбор инцидента: «браузер пишет небезопасно», «клиент не подключается», «сертификат не тот».

## Что это даёт (подтверждённый опыт)

- paylater.uz (ИТС, Сен 2025 – Окт 2026): аудит TLS на 19 узлах, обновление nginx 1.18 → 1.30.4, вывод TLS 1.0/1.1 и 3DES; в рамках аудита ИБ по требованиям ЦБ РУз мера подтверждена сканом, логом или отчётом.
- Практика на парке: сначала инвентаризация endpoint'ов и снимок «до», потом правка конфига, потом скан «после» и сверка.
- Внутренний CA и PKI в том же контуре: сертификаты внутренних сервисов выпускались и отзывались согласованно с TLS-конфигом.

## Границы компетенции

- **Делал сам:** инвентаризация и скан TLS, правка nginx `ssl_protocols`/`ssl_ciphers`, вывод слабых протоколов и 3DES, обновление nginx, проверка `openssl s_client`, `nmap --script ssl-enum-ciphers`, выгрузка доказательств.
- **На уровне проектирования:** терминация TLS на балансировщике/шлюзе, mTLS между сервисами, OCSP stapling в масштабном контуре, HSTS-политика для внешних доменов.
- **Проверять на месте:** версия nginx и набор модулей (`nginx -V`), кто ещё терминирует TLS (HAProxy, облачная LB), есть ли клиенты, которые до сих пор умеют только TLS 1.0 (старые кассы/терминалы/1С-клиенты) — их отключение может сломать прод.
- **Не обещаю:** «A+» по всем сканерам без проверки; не даю оценки стойкости шифров и не цитирую нормативку по памяти.

## Предусловия и доступы

1. Реестр узлов/endpoint'ов: адреса, порты, SNI, кто терминирует TLS. Без инвентаризации аудит не полон.
2. Доступ на чтение к конфигам nginx (`/etc/nginx/nginx.conf`, `conf.d/*.conf`, `sites-enabled/*`), права на правку — в режиме `change` и в окно работ.
3. Инструменты на рабочей машине (Git Bash/MSYS2): `openssl`, `nmap` (с NSE-скриптами), `curl`; при наличии — `testssl.sh`.
4. Снимок «до»: сохранить текущие конфиги и результаты сканов до любых правок.
5. Согласованный список клиентов, которые обязаны продолжать работать (особенно старые терминалы и ККТ).

Проверка инструментов:

```bash
openssl version
nmap --version | head -1
curl --version | head -1
```

Подключение к узлу (стандарт проекта):

```powershell
powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes ops@node01 'nginx -v 2>&1; nginx -V 2>&1 | tr \" \" \"\n\" | grep -E \"with-|without-\"'"
```

## Порядок работ

### 1. Инвентаризация endpoint'ов

```bash
# На узле: какие порты слушают nginx и что за сертификаты
ss -tlnp | grep -E 'nginx|:443'
nginx -T 2>/dev/null | grep -E '^\s*(listen|server_name|ssl_certificate|ssl_protocols|ssl_ciphers)' | sed 's/^[[:space:]]*//' > /tmp/tls-inventory-node01.txt
```

Через PowerShell по списку узлов (одна цель за раз — принцип проекта):

```powershell
foreach ($h in @('node01','node02','node03')) {
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes ops@$h 'nginx -T 2>/dev/null | grep -E \"ssl_protocols|ssl_ciphers|listen 443\"'"
}
```

Результат свести в таблицу: узел · порт · SNI · сертификат (срок) · `ssl_protocols` · `ssl_ciphers` · кто владелец.

### 2. Снимок «до»: скан TLS

```bash
# nmap: перечислить протоколы и шифры на 443
nmap -sV --script ssl-enum-ciphers -p 443 node01 > /tmp/tls-before-node01.txt 2>&1

# Для нескольких портов/узлов — по одному файлу на цель
nmap -sV --script ssl-enum-ciphers -p 443,8443 node01 node02 > /tmp/tls-before.txt 2>&1
```

Что смотреть в выводе `ssl-enum-ciphers`:
- блоки `TLSv1.0`, `TLSv1.1`, `TLSv1.2`, `TLSv1.3`;
- строки `ciphers:` и `warnings:` — там будут `SWEET32` (3DES), `64-bit block cipher`, `RC4`, `MD5`, `SHA1`;
- строка `least strength: ...` — оценка.

```bash
# openssl: ручная проверка конкретного протокола (ошибка = протокол не поддержан)
openssl s_client -connect node01:443 -servername node01.internal -tls1_1 </dev/null 2>&1 | grep -E 'Protocol|Cipher|handshake'
openssl s_client -connect node01:443 -servername node01.internal -tls1_2 </dev/null 2>&1 | grep -E 'Protocol|Cipher'
openssl s_client -connect node01:443 -servername node01.internal -tls1_3 </dev/null 2>&1 | grep -E 'Protocol|Cipher'

# Какой шифр согласовался (одной строкой)
openssl s_client -connect node01:443 -servername node01.internal </dev/null 2>/dev/null | grep -E '^\s*(Protocol|Cipher)\s*:'

# Цепочка и срок сертификата
openssl s_client -connect node01:443 -servername node01.internal -showcerts </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -issuer -dates
```

`testssl.sh` (если есть в организации — это отдельный инструмент, не входит в дистрибутив):

```bash
testssl.sh --protocols --cipher-per-proto node01:443
```

### 3. Найти, где живут слабые протоколы и 3DES

```bash
# Все конфиги nginx с найденными настройками
nginx -T 2>/dev/null | grep -nE 'ssl_protocols|ssl_ciphers|ssl_prefer_server_ciphers|ssl_ecdh_curve'

# По файлам
grep -RnE 'ssl_protocols|ssl_ciphers' /etc/nginx/ 2>/dev/null
```

Типовые значения, которые надо убрать:
- `ssl_protocols TLSv1 TLSv1.1;` (иногда ещё SSLv3) — оставить `TLSv1.2 TLSv1.3`.
- `ssl_ciphers` с `3DES`, `DES`, `RC4`, `MD5`, `SHA1` — выводим.
- `ssl_prefer_server_ciphers off;` — включаем `on`.

### 4. Правка nginx

Резервная копия конфигов перед изменением (обязательно, с таймстампом):

```bash
ts=$(date +%Y%m%d-%H%M%S)
cp -a /etc/nginx /etc/nginx.bak.$ts
ls -d /etc/nginx.bak.* | tail -3
```

Целевой блок в `server { listen 443 ssl; ... }`:

```nginx
server {
    listen 443 ssl;
    server_name node01.internal;

    # Только TLS 1.2 и 1.3; TLS 1.0/1.1 выведены
    ssl_protocols TLSv1.2 TLSv1.3;

    # Только ECDHE + AEAD (GCM/CHACHA20), без 3DES/DES/RC4/MD5/SHA1
    # Список ниже проверен через `openssl ciphers` в вашей сборке OpenSSL:
    ssl_ciphers 'ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305:ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256';
    ssl_prefer_server_ciphers on;

    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;

    ssl_certificate     /etc/nginx/ssl/node01.internal.fullchain.pem;
    ssl_certificate_key /etc/nginx/ssl/node01.internal.key;
}
```

Что важно знать про nginx:
- `ssl_protocols TLSv1.2 TLSv1.3;` — TLS 1.3 в nginx включается через `ssl_protocols`, а `ssl_ciphers` на TLS 1.3 не действует (для TLS 1.3 шифры задаются `ssl_ciphers` только для TLS ≤1.2; набор TLS 1.3 задаётся по умолчанию или через `ssl_conf_command Ciphersuites`).
- `ssl_session_tickets off;` — безопасности ради; если включено для производительности, понимайте, что тикет-ключ нужно ротировать.
- `ssl on;` в новых версиях устарело/удалено — используйте `listen 443 ssl;`.
- `ssl_prefer_server_ciphers on;` — для TLS 1.2; для TLS 1.3 порядок задаёт клиент.
- **Проверьте список шифров на своей сборке**, а не копируйте вслепую:

```bash
openssl ciphers -v 'ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305:ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256'
# В выводе не должно быть 3DES, DES, RC4, MD5, SHA1 (в имени шифра)
```

Проверить конфиг и применить с reload (без простоя):

```bash
nginx -t
nginx -s reload
```

### 5. Обновление nginx 1.18 → 1.30.4

Порядок, который не роняет прод (в подтверждённом опыте — именно так):

1. Зафиксировать версию и модули: `nginx -V` (сохранить вывод в файл — это часть доказательства).
2. Зафиксировать снимок «до»: скан TLS и конфиги (`cp -a /etc/nginx ...`).
3. Поставить пакет новой версии из официального репозитория/у дистрибутива (пакетный менеджер, не сборка из исходников без нужды):

```bash
# Debian/Ubuntu-подобные: из официального репозитория nginx
apt-cache policy nginx
# или из дистрибутива
sudo apt-get install --only-upgrade nginx

# RHEL/РЕД ОС/Astra-подобные
dnf info nginx 2>/dev/null || rpm -q nginx
```

4. **До перезапуска** проверить конфиг новой версией: `nginx -t`.
5. Перезапустить мягко: `nginx -s reload`, проверить, что воркеры поднялись: `ps -ef | grep nginx`.
6. Проверить, что изменилось в поведении (в новых версиях часть директив устарела или изменила значение по умолчанию):

```bash
nginx -t 2>&1 | grep -iE 'warn|deprecat'
```

7. Снять скан «после» и сравнить с «до».
8. Если релиз пришёл с новым пакетом и поднял default-конфиг — проверить, что сайты не «слетели» (`curl -kI https://node01.internal`).

### 6. Скан «после» и сравнение

```bash
nmap -sV --script ssl-enum-ciphers -p 443 node01 > /tmp/tls-after-node01.txt 2>&1

# Сравнить наличие протоколов
grep -E 'TLSv1\.|least strength|warnings' /tmp/tls-before-node01.txt > /tmp/b.txt
grep -E 'TLSv1\.|least strength|warnings' /tmp/tls-after-node01.txt  > /tmp/a.txt
diff -u /tmp/b.txt /tmp/a.txt
```

Ожидаемо после правок: в `/tmp/a.txt` нет `TLSv1.0`/`TLSv1.1`, нет предупреждений `SWEET32`/`64-bit block cipher`, `least strength` выросло.

### 7. Доказательства для аудита

Собрать по каждому узлу (или сводно) в отдельную папку:
- `nginx -V` (до и после);
- конфиг с `ssl_protocols`/`ssl_ciphers` (`nginx -T` → вырезка);
- скан `nmap ssl-enum-ciphers` «до» и «после»;
- результат `openssl s_client` по протоколам (TLS 1.0/1.1 — отказ, TLS 1.2/1.3 — согласование);
- срок и субъект сертификата;
- дата, хост, исполнитель.

Итоговая матрица: `узел · до (протоколы/шифры) · сделано · после · доказательство`.

## Проверка результата

```bash
# 1. TLS 1.0/1.1 не согласуются (ошибка handshake/alert)
openssl s_client -connect node01:443 -servername node01.internal -tls1_1 </dev/null 2>&1 | grep -iE 'error|alert|no protocols'

# 2. TLS 1.2 и 1.3 согласуются
openssl s_client -connect node01:443 -servername node01.internal -tls1_2 </dev/null 2>/dev/null | grep -E 'Protocol|Cipher'
openssl s_client -connect node01:443 -servername node01.internal -tls1_3 </dev/null 2>/dev/null | grep -E 'Protocol|Cipher'

# 3. В списке шифров нет 3DES/RC4/MD5/SHA1
openssl s_client -connect node01:443 -servername node01.internal -cipher 'DES-CBC3-SHA' </dev/null 2>&1 | grep -iE 'cipher|error'

# 4. nmap подтверждает: TLSv1.0/1.1 отсутствуют, warnings пустые
nmap -sV --script ssl-enum-ciphers -p 443 node01 | grep -E 'TLSv1\.|warnings|least strength'

# 5. Конфиг валиден, nginx работает
nginx -t && nginx -v 2>&1

# 6. Сервис отвечает (не сломали)
curl -skI https://node01.internal | head -3
```

Если в парке есть контрольный список клиентов — прогнать подключение с их стороны (или попросить владельца подтвердить), особенно ККТ/старые терминалы.

## Откат

- **Конфиг сломан/сайт не отвечает:** вернуть конфиги из резервной копии и перезагрузить:

```bash
cp -a /etc/nginx.bak.<ts>/. /etc/nginx/
nginx -t && nginx -s reload
```

- **Клиенты перестали подключаться после вывода TLS 1.0/1.1:** осознанное решение — либо вернуть конкретный протокол **временно** на этом endpoint (и согласовать план обновления клиента), либо выделить отдельный listener под старых клиентов. Возврат делать точечно, не «на весь парк».
- **Обновление nginx сломало модуль:** вернуть пакет предыдущей версии из кэша пакетного менеджера (`apt-get install nginx=<версия>` / `dnf install nginx-<версия>`), не забыв `nginx -t` и reload.
- **Новый сертификат не подхватился:** проверить, что в `ssl_certificate` fullchain (leaf + промежуточные) и путь правильный; перезагрузить, не перезапускать процесс жёстко.
- **Потеряли снимок «до» для доказательства:** восстановить из резервной копии конфигов и повторить скан на тестовом/соседнем узле нельзя — фиксируйте то, что есть, и честно пометьте.

## Типовые ошибки и как их отличить

| Симптом | Причина | Как отличить |
|---|---|---|
| `no protocols available` при `-tls1_1` | Протокол отключён — то, что нужно | Это не ошибка, это результат |
| `alert protocol version` | Клиент не умеет TLS 1.2/1.3 | Проверить версию клиента/библиотеки |
| Браузер пишет «небезопасно» | Слабый протокол/шифр или истёк сертификат | Скан `ssl-enum-ciphers` + `openssl s_client -dates` |
| После `reload` ничего не изменилось | Nginx не подхватил (другой конфиг, не тот файл) | `nginx -T | grep ssl_protocols` — где реально стоит директива |
| `nginx -t` ругается на `ssl on;` | Директива устарела/удалена в новых версиях | Заменить на `listen 443 ssl;` |
| TLS 1.3 не включается | `ssl_protocols` не содержит `TLSv1.3` или OpenSSL старый | `nginx -V` → `--with-openssl`; `openssl version` |
| 3DES всё ещё в скане | Правили другой блок/сервер или другой порт | `nginx -T | grep -n ssl_ciphers` по всем блокам |
| Цепочка сертификата неполная | В `ssl_certificate` только leaf | `openssl s_client -showcerts` — нет intermediate |
| Скрипт `curl` возвращает 60 | Недоверие к сертификату (самоподписанный/внутренний CA) | `-k` только для отладки; для прода — добавить CA в доверенные |

## Эскалация и стоп-условия

**Остановиться и позвать человека, если:**

- Есть клиенты, которые не перейдут на TLS 1.2 и ломаются от вывода 1.0/1.1 — решение владельца, а не «выключить и посмотреть».
- Обновление nginx требует изменения модулей/сборки, которых нет в пакете, — это отдельное окно работ и согласование.
- Правка затрагивает внешний perimeter/балансировщик, а не только внутренний узел, — периметр меняется в согласованное окно.
- После правок сервис не отвечает, а откат не сработал с первого раза — стоп (правило двух неудачных попыток), эскалация.
- Сертификат просрочен / скомпрометирован — это инцидент, а не «починить конфиг».

**Правило остановки:** два неудачных одинаковых действия подряд — стоп, меняйте гипотезу.

**Кто нужен:** владелец сервиса/узла (подтвердить, какие клиенты и протоколы важны), ИБ/аудитор (что именно прикладывать как доказательство), администратор периметра (если TLS терминирует не узел).

**Нормативка:** требования к версии TLS и шифрам — из действующей редакции требований регулятора (для paylater.uz — ЦБ РУз) и/или методических документов по криптографии. Номера пунктов и даты по памяти не цитируйте — **уточнить формулировку в действующей редакции документа**.