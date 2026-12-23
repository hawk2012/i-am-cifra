---
name: dba-mssql-postgres-mongo
description: Диагностика и обслуживание СУБД: MSSQL (DMV — sys.dm_exec_requests, sys.dm_os_wait_stats, sys.dm_exec_query_stats, sys.dm_db_index_usage_stats, блокировки, бэкап и проверка читаемости), PostgreSQL (pg_stat_activity, pg_locks, pg_stat_statements, bloat, autovacuum, pg_dump/pg_basebackup), MongoDB (currentOp, rs.status, индексы, профилировщик, mongodump/mongorestore). Применять при деградации БД, «висящих» сессиях, разборе CPU 700 %, проверке резервных копий и восстановлении.
owner: Михаил Губин
---

# СУБД: MSSQL, PostgreSQL, MongoDB — диагностика, бэкап, восстановление

## Когда применять

- БД деградировала: долгие запросы, рост CPU, ожидания, отказы приложения, ошибки подключения/обмена.
- «Висящие» сессии и блокировки: обмен с аптечными системами встал, пользователь ждёт ответа.
- Нужно проверить резервное копирование и восстановление, убедиться, что бэкап читается.
- Нужно разобрать: «CPU 700 % при 8 ядрах / 16 ГБ» — что происходит и какие варианты решения.
- Плановое обслуживание: индексы, bloat, autovacuum, статистика, регламент бэкапов.

## Что это даёт (подтверждённый опыт)

- ООО «ИТС» / paylater.uz (Сен 2025 – Окт 2026): прод MSSQL 8 ядер / 16 ГБ, CPU до 700 %, отказы почти ежедневно; 31.12.2025 — три отказа за ночь, эскалация директору с вариантами решения; 1 января ВМ усилена до 16 ядер / 64 ГБ, резервирование БД — приоритет №1.
- Спарго Технологии (Дек 2020 – Дек 2024), поддержка аптек: сопровождение баз MSSQL (SQL Server) аптечных систем — диагностика ошибок подключения и обмена, проверка доступности и состояния БД, разбор блокировок и «висящих» сессий, контроль резервного копирования и восстановление данных.
- Эцплегко (2018–2020) и Спарго: эксплуатация MSSQL, PostgreSQL, MongoDB.
- Спарго, аптечные системы F3 TAIL (2020–2024): БД как часть товарного контура — касса, обмен с МДЛП, 54-ФЗ, работа кассы при недоступности обмена. Правило: сначала восстановить обмен и продажу, затем разбирать причину; данные по чекам и товарным остаткам не теряем.
- Правило: причина ищется в логах и метриках, а не угадывается перезапуском.

## Границы компетенции

- **MSSQL — продвинутый:** DMV, блокировки, ожидания, бэкап/восстановление, индексы, планы запросов.
- **PostgreSQL — средний:** эксплуатация, диагностика, бэкап/восстановление; сложные случаи (репликация, PITR, повреждение, тонкая настройка autovacuum) — проверять на месте и привлекать владельца/профильного DBA.
- **MongoDB — практик:** currentOp, профилировщик, индексы, реплика-сет, mongodump/mongorestore; шардирование и сложная настройка — по документации и на месте.
- **Проверять на месте:** версию СУБД (`SELECT @@VERSION`, `SHOW server_version`, `db.version()`), редакцию MSSQL (в Standard нет части возможностей), права (`VIEW SERVER STATE` / `pg_read_all_stats`), размеры и топологию.

## Предусловия и доступы

1. Учётная запись с правами чтения DMV/статистики (MSSQL `VIEW SERVER STATE`; в SQL Server 2022+ — `VIEW SERVER PERFORMANCE STATE`; PG — `pg_read_all_stats`; Mongo — `clusterMonitor`/`readWriteAnyDatabase` по задаче).
2. Сначала **бэкап и проверка читаемости**, потом изменение; `DROP`/`TRUNCATE` — только через регламент (двойник блокирует их политикой); для прода — окно, согласование и план отката.
3. Окно работ для изменений; для прода — согласование и план отката.
4. Инструменты: `sqlcmd`, `psql`, `mongosh`, `pg_dump`/`pg_restore`/`pg_basebackup`, `mongodump`/`mongorestore`.
5. Подключение к хосту БД — стандартом проекта:

```powershell
powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes ops@db01 'systemctl is-active mssql-server 2>/dev/null; systemctl is-active postgresql 2>/dev/null; df -h /var/opt/mssql /var/lib/postgresql 2>/dev/null'"
```

## Порядок работ

### 1. Зафиксировать состояние (baseline)

MSSQL: конфигурация железа и памяти, состояние планировщиков:

```sql
SELECT @@VERSION;
SELECT cpu_count, physical_memory_kb / 1024 AS mem_mb, committed_kb / 1024 AS committed_mb,
       max_workers_count FROM sys.dm_os_sys_info;
SELECT scheduler_id, current_tasks_count, runnable_tasks_count, pending_disk_io_count
FROM sys.dm_os_schedulers WHERE status = 'VISIBLE ONLINE';
```

PG: версия, соединения, размеры:

```sql
SELECT version();
SELECT count(*) FILTER (WHERE state = 'active') AS active,
       count(*) FILTER (WHERE state = 'idle in transaction') AS idle_in_tx,
       count(*) AS total FROM pg_stat_activity;
SELECT pg_size_pretty(pg_database_size(current_database())) AS db_size;
```

Mongo:

```js
db.version()
db.serverStatus().connections
rs.status().members.map(m => m.name + " " + m.stateStr)
```

### 2. MSSQL: активные запросы, ожидания, блокировки

```sql
SELECT r.session_id, r.status, r.blocking_session_id, r.wait_type, r.wait_time,
       r.cpu_time, r.total_elapsed_time, r.reads, r.logical_reads, DB_NAME(r.database_id) AS db,
       SUBSTRING(t.text, (r.statement_start_offset / 2) + 1,
         ((CASE r.statement_end_offset WHEN -1 THEN DATALENGTH(t.text)
           ELSE r.statement_end_offset END - r.statement_start_offset) / 2) + 1) AS stmt
FROM sys.dm_exec_requests r
CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t
WHERE r.session_id <> @@SPID
ORDER BY r.cpu_time DESC;
```

Блокировки: `blocking_session_id <> 0`, `sys.dm_os_waiting_tasks` (`waiting_session_id`, `blocking_session_id`, `wait_type`, `wait_duration_ms`, `resource_description`), `sys.dm_tran_locks`. «Висящие» сессии: `sys.dm_exec_sessions` (`status`, `last_request_start_time`) + `sys.dm_exec_requests`; длинная `idle in transaction` в приложении — типичная причина блокировок.

Топ ожиданий (сравнивать до/после, смотреть `wait_time_ms` и `signal_wait_time_ms`):

```sql
SELECT TOP 15 wait_type, waiting_tasks_count, wait_time_ms, signal_wait_time_ms
FROM sys.dm_os_wait_stats
WHERE wait_type NOT IN ('SLEEP_TASK','BROKER_TASK_STOP','SQLTRACE_BUFFER_FLUSH','LAZYWRITER_SLEEP','CHECKPOINT_QUEUE','XE_TIMER_EVENT')
ORDER BY wait_time_ms DESC;
```

Топ CPU-запросов и индексы:

```sql
SELECT TOP 10 qs.query_hash, qs.execution_count,
       qs.total_worker_time / 1000 AS cpu_ms, qs.total_elapsed_time / 1000 AS elapsed_ms,
       qs.total_logical_reads AS reads,
       SUBSTRING(t.text, (qs.statement_start_offset / 2) + 1, 200) AS stmt
FROM sys.dm_exec_query_stats qs
CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) t
ORDER BY qs.total_worker_time DESC;

SELECT OBJECT_NAME(s.object_id) AS tbl, i.name AS idx,
       s.user_seeks, s.user_scans, s.user_lookups, s.user_updates
FROM sys.dm_db_index_usage_stats s
JOIN sys.indexes i ON i.object_id = s.object_id AND i.index_id = s.index_id
WHERE s.database_id = DB_ID()
ORDER BY s.user_updates DESC;
```

Кандидаты на индексы — `sys.dm_db_missing_index_details` + `sys.dm_db_missing_index_groups` + `sys.dm_db_missing_index_group_stats` (только как подсказка, решение — по плану запроса и нагрузке).

### 3. MSSQL: CPU 700 % при 8 ядрах / 16 ГБ — как разбирать

1. **Понять цифру:** 700 % по 8 ядрам = 87,5 % от 800 % — почти полная загрузка; в `sys.dm_os_schedulers` — `runnable_tasks_count > 0` (очередь на CPU).
2. **Найти потребителя:** топ по `total_worker_time` (п. 2), проверить `sys.dm_exec_query_plan` — сканы, недостающие индексы, параллелизм (`max degree of parallelism`), параметризация.
3. **Отделить ожидания от CPU:** `sys.dm_os_wait_stats` — `CXPACKET`/`CXCONSUMER` (параллелизм), `PAGEIOLATCH_*` (нехватка памяти/диск), `LCK_M_*` (блокировки), `WRITELOG` (лог).
4. **Память:** проверить `max server memory (MB)` — по умолчанию SQL Server может забирать почти всё; оставить ОС запас; в тот же заход смотреть `sys.dm_os_process_memory`/`sys.dm_os_sys_info`.
5. **Варианты решения — директору с ценой и риском каждого:**
   - вертикальное расширение ВМ (16 ядер / 64 ГБ) — быстрое снятие симптома, цена — деньги, риск — не устраняет причину;
   - резервирование БД (реплика/лог-шиппинг/Always On, проверенное восстановление) — приоритет №1, иначе любой отказ = потеря данных;
   - оптимизация: индексы, план запроса, параметризация, лимит параллелизма, архивирование;
   - разнесение нагрузки (отчёты/DWH — на отдельный узел), окно обслуживания.
6. **Не запускать тяжёлые скрипты в пик**; `KILL <spid>` — крайняя мера после фиксации запроса и согласования (см. «Откат»).

### 4. MSSQL: бэкап и проверка читаемости

```sql
BACKUP DATABASE [paylater] TO DISK = N'D:\backup\paylater_full.bak'
WITH INIT, CHECKSUM, STATS = 10;          -- COMPRESSION — если редакция поддерживает

RESTORE VERIFYONLY FROM DISK = N'D:\backup\paylater_full.bak' WITH CHECKSUM;
RESTORE HEADERONLY FROM DISK = N'D:\backup\paylater_full.bak';
RESTORE FILELISTONLY FROM DISK = N'D:\backup\paylater_full.bak';
```

- `RESTORE VERIFYONLY` — обязательная проверка читаемости; «бэкап есть» без неё не считается.
- Восстановление проверять на отдельном экземпляре/копии: `RESTORE DATABASE [paylater_test] FROM DISK = ... WITH MOVE ... , RECOVERY;` затем `DBCC CHECKDB ([paylater_test]) WITH NO_INFOMSGS;`.
- Лог-бэкапы и цепочка восстановления: `msdb.dbo.backupset`/`backupmediafamily` — проверить, что цепочка цела и расписание работает.

### 5. PostgreSQL: диагностика и обслуживание (средний уровень)

```sql
SELECT pid, usename, application_name, client_addr, state, wait_event_type, wait_event,
       now() - query_start AS dur, left(query, 200) AS q
FROM pg_stat_activity
WHERE state <> 'idle' ORDER BY dur DESC NULLS LAST;

SELECT l.pid, l.locktype, l.relation::regclass AS rel, l.mode, l.granted, a.state, a.query
FROM pg_locks l JOIN pg_stat_activity a USING (pid)
WHERE NOT l.granted;
```

- `pg_cancel_backend(pid)` — мягко отменить запрос; `pg_terminate_backend(pid)` — завершить сессию (осторожно, только по согласованию).
- `pg_stat_statements`: `CREATE EXTENSION IF NOT EXISTS pg_stat_statements;` + `shared_preload_libraries = 'pg_stat_statements'` в `postgresql.conf` **и рестарт**; без preload расширение не собирает статистику. В PG 13+ колонки `total_exec_time`/`mean_exec_time` (раньше `total_time`/`mean_time`).
- Bloat и autovacuum: `pg_stat_user_tables` (`n_live_tup`, `n_dead_tup`, `last_autovacuum`, `last_vacuum`), `pgstattuple_approx` (расширение `pgstattuple`); `VACUUM (ANALYZE, VERBOSE) tbl;` — без блокировки, но с нагрузкой; `VACUUM FULL` блокирует таблицу — для онлайна `pg_repack`.
- Размеры: `SELECT pg_size_pretty(pg_database_size('db'));`, `pg_total_relation_size('tbl')`.
- Бэкап: `pg_dump -Fc -h host -U user -d db -f /backup/db_$(date +%F).dump`; проверка — `pg_restore --list /backup/db_$(date +%F).dump | head`; глобальные объекты — `pg_dumpall --globals-only`; физический — `pg_basebackup -h host -U repl -D /backup/base -Ft -z -X stream -P`. Восстановление: `createdb newdb && pg_restore -d newdb --no-owner /backup/db.dump`.

### 6. MongoDB: диагностика, индексы, бэкап

```js
db.currentOp({ "active": true, "secs_running": { "$gt": 5 } })
db.currentOp({ "waitingForLock": true })
db.setProfilingLevel(1, { slowms: 100 })          // level 2 на проде — нагрузка, не включать
db.system.profile.find({ millis: { $gt: 100 } }).sort({ ts: -1 }).limit(10)
db.orders.getIndexes()
db.orders.find({ status: "NEW" }).explain("executionStats")
```

- `db.currentOp()` по умолчанию показывает и idle; фильтры `active`, `secs_running`, `waitingForLock`. `db.killOp(opid)` — только после фиксации операции и согласования.
- Индексы: проверять `executionStats` (`totalDocsExamined` vs `nReturned`, `stage: COLLSCAN`); покрывающие индексы под частые выборки; лишние индексы — нагрузка на запись.
- Реплика-сет: `rs.status()` — кто PRIMARY/SECONDARY, лаг (`optimeDate`), состояние `RECOVERING`/`DOWN`.
- Бэкап: `mongodump --uri="mongodb://user:pass@host:27017/db" --out=/backup/mongo/$(date +%F) --gzip`; проверка — `mongorestore --dryRun --uri="mongodb://user:pass@host:27017/db" --gzip /backup/mongo/$(date +%F)`; восстановление — `mongorestore --uri=... --gzip /backup/mongo/...` (флаг `--drop` — только по регламенту на тесте, на проде не по умолчанию).

## Проверка результата

- MSSQL: проблемный запрос завершён/переведён в допустимое время, `sys.dm_exec_requests` без долгих `suspended` с `blocking_session_id <> 0`, ожидания по ключевому `wait_type` снизились; `RESTORE VERIFYONLY` вернул «The backup set on file 1 is valid»; `DBCC CHECKDB` без ошибок на копии.
- PostgreSQL: `pg_stat_activity` без аномально долгих `active`, `idle in transaction` нет, `pg_isready` OK, `pg_restore --list` читает дамп, `n_dead_tup`/autovacuum в норме.
- MongoDB: `rs.status()` — есть PRIMARY, лаг в норме; `db.currentOp` без долгих операций; `explain("executionStats")` — `IXSCAN` вместо `COLLSCAN`; `mongorestore --dryRun` прошёл.
- Запись в аудит-журнал, обновлён runbook (что смотрели, что нашли, что делать в следующий раз).

## Откат

- **Изменения параметров** (`max server memory (MB)`, `max degree of parallelism`, `work_mem`, `autovacuum_*`) — зафиксировать прежние значения до правки, вернуть их и перезагрузить конфигурацию (MSSQL `RECONFIGURE`; PG `ALTER SYSTEM` + `SELECT pg_reload_conf()`).
- **Индексы** — скрипт отката (`DROP INDEX ...`) готовится до создания; имя и владелец индекса фиксируются.
- **KILL/terminate** — не «лечение»: после стабилизации разбираем причину (план, блокировка, приложение); выполнять только после фиксации запроса (`sql_handle`, текст, время) и с согласия владельца сервиса.
- **Восстановление БД** — из проверенного бэкапа на отдельный экземпляр/копию, затем переключение по регламенту; перед восстановлением бэкап текущего состояния.
- **MongoDB** — откат через `mongorestore` из дампа, снятого до изменения; для реплика-сета — сначала на тесте/стенде.

## Типовые ошибки и как их отличить

- **«CPU 700 %» трактуют как 700 % перегрузки** — это 87,5 % от 8 ядер; смотреть `sys.dm_os_schedulers.runnable_tasks_count` и топ по `total_worker_time`, а не только на график.
- **Смотрят только CPU/working set** — без `wait_type` и топ-запросов причина не найдена; `signal_wait_time_ms` высокий = нехватка CPU, `PAGEIOLATCH_*` = память/диск, `LCK_M_*` = блокировки.
- **`blocking_session_id = 0` значит «блокировок нет»** — нет: есть `-2…-5` (распределённые/восстанавливаемые транзакции, latch); проверять `sys.dm_os_waiting_tasks` и `sys.dm_tran_locks`.
- **`KILL` без фиксации запроса** — причина потеряна, сессия повторится; сначала `sql_handle`/текст/время, потом решение.
- **Бэкап «есть» без `RESTORE VERIFYONLY`** — не читается или обрезан; отличать по `RESTORE HEADERONLY`/ошибке CHECKSUM.
- **PG: чужие сессии видны без текста запроса** — у учётки нет прав (`pg_read_all_stats`), `query` = NULL; это не «в логах пусто».
- **PG: `pg_stat_statements` пуст** — расширение не в `shared_preload_libraries` или не было рестарта; **`idle in transaction` и bloat** — приложение держит транзакцию, vacuum не проходит (смотреть `state`, `n_dead_tup`).
- **`VACUUM FULL` в рабочие часы** — блокировка таблицы; в онлайне — `pg_repack` или окно.
- **Mongo: профилировщик level 2 на проде** — нагрузка на запись (достаточно level 1 с `slowms`); **`db.currentOp()` показывает idle** — фильтры `active`/`secs_running`, `killOp` без фиксации opid — потеря причины.
- **Изменение без бэкапа / `TRUNCATE`/`DROP` вне регламента** — стоп-условие, а не «быстрый фикс».

## Эскалация и стоп-условия

- Нет свежего проверенного бэкапа — никаких изменений; сначала бэкап и `RESTORE VERIFYONLY`/`pg_restore --list`/`mongorestore --dryRun`.
- `DROP`/`TRUNCATE` — только через регламент; политика двойника их блокирует. Обход не обсуждается.
- `KILL`/`pg_terminate_backend` сессии бизнес-критичного процесса — только с согласием владельца сервиса и после фиксации запроса.
- Два отказа подряд за ночь в одном контуре (кейс 31.12.2025) — стоп на «латание», эскалация директору с тремя вариантами и ценой/риском каждого: вертикальное расширение, резервирование БД (приоритет №1), оптимизация запросов/индексов.
- PostgreSQL: сложный случай (репликация, PITR, повреждение, тонкий autovacuum) — вне подтверждённого уровня, звать профильного DBA/владельца и проверять на месте.
