---
name: s3-selectel-servercore
description: S3-совместимые хранилища Selectel и Servercore через AWS CLI: бакеты, политики доступа, lifecycle, версионирование, шифрование, presigned URL. Применять при настройке объектного хранилища, бэкапов, разборе AccessDenied/SignatureDoesNotMatch и проверке безопасности бакетов.
owner: Михаил Губин
---

# S3 у Selectel и Servercore через AWS CLI

## Когда применять
- Создать/настроить бакет: версионирование, lifecycle, политика доступа, шифрование, presigned URL.
- Загрузка/выгрузка/синхронизация данных, бэкапы (`aws s3 cp`, `aws s3 sync`).
- Разбор: `AccessDenied`, `SignatureDoesNotMatch`, `AuthorizationHeaderMalformed`, lifecycle не срабатывает.
- Проверка, что бакет не публичный и данные защищены.

## Что это даёт (подтверждённый опыт)
- Paylater: S3-совместимые хранилища Selectel и Servercore через AWS CLI — бакеты, политики доступа, lifecycle, версионирование, шифрование, presigned URL.
- В рамках аудита ИБ ЦБ РУз: секреты — Vault KV v2 с ротацией, RBAC, MFA; каждая мера подтверждена сканом/логом/отчётом.
- План восстановления (RTO/RPO) и реестр рисков — резервирование данных приоритетно.

## Границы компетенции
- AWS CLI + S3 API — сам (бакеты, политики, lifecycle, версии, presign).
- Провайдерские особенности (лимиты, доступные алгоритмы шифрования, квоты, публичность бакета в панели) — проверять в панели/документации провайдера и у поддержки; не обещать то, чего у провайдера нет.
- AWS-специфичные фичи (IAM роли, KMS, Object Lock, репликация) — только если подтверждены провайдером.
- Ключи — не в коде/репозитории; минимально необходимые права, ротация.

## Предусловия и доступы
- AWS CLI v2 (`aws --version`), профиль:
  ```bash
  aws configure --profile selectel
  # Access Key ID / Secret Access Key — из панели провайдера; region: ru-1; output: json
  ```
- Эндпоинты (обязательны — AWS CLI без них уйдёт в Amazon):
  - Selectel / Servercore (СПб): `https://s3.ru-1.storage.selcloud.ru`
  - Москва: `https://s3.gis-1.storage.selcloud.ru`, `https://s3.ru-7.storage.selcloud.ru`
  - Servercore: `https://s3.uz-2.srvstorage.uz` (Ташкент), `https://s3.kz-1.srvstorage.kz` (Алматы)
- Проверить доступ:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL ops@bastion 'aws s3api list-buckets --profile selectel --endpoint-url https://s3.ru-1.storage.selcloud.ru --query \"Buckets[].Name\"'"
  ```
- Удобно прописать в `~/.aws/config`:
  ```
  [profile selectel]
  region = ru-1
  endpoint_url = https://s3.ru-1.storage.selcloud.ru
  s3 =
      addressing_style = path
  ```

## Порядок работ

### 1. Бакет и список
```bash
aws s3api create-bucket --bucket paylater-prod-backups --profile selectel
aws s3api list-buckets --profile selectel --query 'Buckets[].Name'
aws s3api head-bucket --bucket paylater-prod-backups --profile selectel
```
Если провайдер требует LocationConstraint — добавить `--create-bucket-configuration LocationConstraint=ru-1`; при `InvalidLocationConstraint` — убрать.

### 2. Версионирование
```bash
aws s3api put-bucket-versioning --bucket B --versioning-configuration Status=Enabled --profile selectel
aws s3api get-bucket-versioning --bucket B --profile selectel      # Status: Enabled
```
Версионирование — обязательное условие для защиты от случайного удаления и работы lifecycle по неактуальным версиям.

### 3. Политика доступа (bucket policy)
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DenyNonTLS",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:*",
      "Resource": ["arn:aws:s3:::paylater-prod-backups/*", "arn:aws:s3:::paylater-prod-backups"],
      "Condition": { "Bool": { "aws:SecureTransport": "false" } }
    }
  ]
}
```
```bash
aws s3api put-bucket-policy --bucket B --policy file://policy.json --profile selectel
aws s3api get-bucket-policy --bucket B --profile selectel --query Policy --output text
aws s3api get-bucket-acl --bucket B --profile selectel
```
- Публичный доступ запрещён; ACL — private; условия политик проверить на поддержку провайдером.
- Ключи — минимально необходимые (только этот бакет/префикс), не корневой ключ аккаунта.

### 4. Шифрование
```bash
aws s3api put-bucket-encryption --bucket B --profile selectel \
  --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api get-bucket-encryption --bucket B --profile selectel
```
- Поддержка SSE-алгоритмов зависит от провайдера: проверить `get-bucket-encryption` после применения и документацию провайдера.
- Клиентское шифрование (SSE-C) в AWS CLI: `--sse-c AES256 --sse-c-key fileb://key.bin` при `cp`/`head-object`; ключ хранить в Vault, при его потере данные не прочитать.

### 5. Lifecycle
`lifecycle.json`:
```json
{
  "Rules": [
    {
      "ID": "backups-expire-90d",
      "Filter": { "Prefix": "backups/" },
      "Status": "Enabled",
      "Expiration": { "Days": 90 },
      "NoncurrentVersionExpiration": { "NoncurrentDays": 30 },
      "AbortIncompleteMultipartUpload": { "DaysAfterInitiation": 7 }
    }
  ]
}
```
```bash
aws s3api put-bucket-lifecycle-configuration --bucket B --profile selectel \
  --lifecycle-configuration file://lifecycle.json
aws s3api get-bucket-lifecycle-configuration --bucket B --profile selectel
```
На Windows путь `file://C:/path/lifecycle.json` (прямые слэши). `NoncurrentVersionExpiration` имеет смысл только при включённом версионировании.

### 6. Presigned URL
```bash
aws s3 presign s3://B/backups/report.pdf --expires-in 3600 \
  --profile selectel --endpoint-url https://s3.ru-1.storage.selcloud.ru
```
- `--expires-in` — секунды (максимум 604800 — 7 суток для SigV4).
- `aws s3 presign` даёт только GET-ссылку; для PUT-ссылок — SDK (boto3: `generate_presigned_url('put_object', ...)`).
- Проверить: `curl -fsS -o /dev/null -w '%{http_code}\n' "<url>"` → 200 до истечения, 403 после.

### 7. Загрузка/выгрузка и аудит
```bash
aws s3 cp ./dump.sql.gz s3://B/backups/2026-12-22/ --profile selectel
aws s3 sync ./dir s3://B/prefix/ --exclude "*.tmp" --profile selectel
aws s3 ls s3://B/ --recursive --human-readable --summarize --profile selectel
aws s3api list-object-versions --bucket B --prefix backups/ --profile selectel
aws s3api head-object --bucket B --key backups/2026-12-22/dump.sql.gz --profile selectel
```

## Проверка результата
- `aws s3api head-bucket --bucket B` — существует и доступен.
- `get-bucket-versioning` → `Enabled`; `get-bucket-lifecycle-configuration` — ваши правила; `get-bucket-policy` — ваша политика; `get-bucket-acl` — private.
- Round-trip: `aws s3 cp` туда-обратно, размер и ETag совпадают (`head-object`).
- Presign: 200 до истечения, 403 после.
- Публичный доступ: неавторизованный `curl https://s3.ru-1.storage.selcloud.ru/B/...` → 403.

## Откат
- Lifecycle: `get-bucket-lifecycle-configuration > lifecycle.bak.json` до изменения; вернуть `put-bucket-lifecycle-configuration` с бэкапным файлом; снять: `aws s3api delete-bucket-lifecycle --bucket B`.
- Политика: `get-bucket-policy > policy.bak.json` до изменения; вернуть `put-bucket-policy`; снять: `delete-bucket-policy`.
- Версионирование: `Status=Suspended` (уже созданные версии остаются).
- Удалённый объект при включённом версионировании: найти версию (`list-object-versions`), восстановить копией `aws s3api copy-object --copy-source "B/key?versionId=<id>" --bucket B --key key`; если стоит delete marker — удалить маркер.
- ключи: при компрометации — немедленная ротация в панели + Vault.

## Типовые ошибки и как их отличить
- Забыт `--endpoint-url`/профиль → запрос уходит в Amazon: `InvalidAccessKeyId`/таймауты. Проверить `--debug` или `endpoint_url` в профиле.
- `SignatureDoesNotMatch` / `AuthorizationHeaderMalformed` → неверный регион/эндпоинт (ru-1 vs gis-1), addressing style, секрет.
- `InvalidLocationConstraint` при create-bucket → убрать `--create-bucket-configuration`.
- `AccessDenied` на ListBucket → нет прав у ключа или политика; resource для листинга — `arn:aws:s3:::B`, для объектов — `arn:aws:s3:::B/*`.
- Lifecycle не срабатывает → версионирование выключено; `Expiration.Days` считается с момента создания версии, `NoncurrentDays` — с момента потери актуальности.
- Presigned URL 403 → истекло время/неверный эндпоинт (кто подписывал); для PUT не работает `aws s3 presign`.
- Публичный бакет/объект (ACL `public-read`) → утечка; проверять `get-bucket-acl` и настройку публичности в панели.
- Потерян ключ SSE-C → данные не расшифровать; ключ хранить в Vault.

## Эскалация и стоп-условия
- Стоп: удаление бакета/объектов без версионирования; изменение политики, открывающее публичный доступ; потеря ключей шифрования; изменение lifecycle, способное удалить актуальные бэкапы.
- Эскалация: поддержка провайдера (тикет), руководитель; при инциденте ИБ — ИБ-подразделение, ротация ключей.