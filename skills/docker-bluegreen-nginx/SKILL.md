---
name: docker-bluegreen-nginx
description: Blue-Green деплой монолита и микросервисов на Docker + Nginx без простоя: переключение трафика, откат за секунды, совместимость новой версии со старой схемой БД. Применять при релизе, переключении цвета, откате и разборе 5xx после деплоя.
owner: Михаил Губин
---

# Blue-Green деплой на Docker + Nginx без простоя

## Когда применять
- Релиз сервиса/монолита в прод без окна простоя (перевод трафика на новый контейнер).
- Переключение Blue → Green и откат за секунды.
- Разбор 5xx/ошибок после переключения; проверка, что новая версия работает со старой схемой БД.
- Подготовка миграций БД, совместимых с Blue-Green (expand-contract).

## Что это даёт (подтверждённый опыт)
- Перевёл монолит с IIS на микросервисы без окна простоя (Paylater): Blue-Green на Docker + Nginx, переключение трафика, новая версия обязана работать со старой схемой БД, миграции — отдельным регламентом, откат — смена маршрута и reload.
- Результат: 0 минут простоя, IIS остановлен, 6 сервисов в контейнерах (Core API, Payment Bus, Frontend, BackOffice, Scoring, TaskService), откат за секунды.
- Перед каждым релизом: ручные проверки ключевых сценариев + автотесты и smoke-проверки в GitLab CI (см. cicd-gitlab).

## Границы компетенции
- Docker + Nginx Blue-Green — прод, личный опыт.
- Nginx Open Source: пассивные health-проверки (`max_fails`/`fail_timeout`); активные health-check'и — только Nginx Plus.
- Kubernetes — не прод (см. kubernetes-design).
- Схема БД: принцип «новая версия работает со старой схемой» — подтверждён; миграции — отдельный регламент, вне Blue-Green.
- Конкретные порты/имена контейнеров и структуру upstream — смотреть на хосте, не по памяти.

## Предусловия и доступы
- SSH на хост(ы) с Docker и Nginx (пользователь с sudo для reload); доступ к registry (`docker login`); окно/согласование для прод-переключения (само переключение простоя не требует).
- Проверить состояние до работ:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL deploy@10.0.0.20 'docker version; docker ps; nginx -v; nginx -t; ls -l /etc/nginx/conf.d/'"
  ```
- Зафиксировать текущую схему: `docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'` и `nginx -T | grep -nE 'upstream|proxy_pass|server_name'`.
- Бэкап конфига перед изменением: `cp upstream-active.conf upstream-active.conf.bak.$(date +%F-%H%M)`.

## Порядок работ

### 1. Схема Blue-Green
- Каждый сервис имеет два цвета: blue (текущий активный) и green (новый). Nginx смотрит на активный цвет через отдельный включаемый файл, а не напрямую на контейнеры.
- `/etc/nginx/conf.d/upstream-active.conf` (активный цвет):
  ```
  upstream core_api { server 127.0.0.1:18081; }   # blue
  ```
  при переключении:
  ```
  upstream core_api { server 127.0.0.1:18082; }   # green
  ```
- Вариант через симлинк: `/etc/nginx/upstreams/core_api.conf -> core_api.blue.conf`; переключение — `ln -sfn core_api.green.conf core_api.conf`.
- server block:
  ```
  location /api/ {
      proxy_pass http://core_api;
      proxy_next_upstream error timeout http_502 http_503;
      proxy_connect_timeout 5s;
      proxy_read_timeout 30s;
  }
  ```
- Цвета слушают разные loopback-порты (18081/18082) и публикуются только на `127.0.0.1`, чтобы не обходить Nginx.

### 2. Запуск нового цвета (green)
```bash
docker pull registry.example/core-api:2026.12.22-1     # тег = версия/commit, не latest
docker run -d --name core-api-green \
  --env-file /opt/app/.env.prod \
  -p 127.0.0.1:18082:8080 \
  --restart unless-stopped \
  registry.example/core-api:2026.12.22-1
```
или через compose: `docker compose -f compose.green.yml up -d`.

Проверка до переключения:
```bash
docker inspect --format '{{.State.Health.Status}}' core-api-green   # healthy
docker logs --tail 100 core-api-green
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18082/health
```
Прогнать smoke/автотесты против green-порта (см. cicd-gitlab). Убедиться, что green работает со старой схемой БД.

### 3. Переключение трафика
```bash
# обновить upstream-active.conf на green (или ln -sfn)
sudo nginx -t                 # обязательно
sudo nginx -s reload          # graceful: старые worker'ы дожидаются соединений
# или: sudo systemctl reload nginx
```
Наблюдение 5–15 минут: `tail -f /var/log/nginx/error.log`, метрики (RPS, latency, error rate), ключевые сценарии.

### 4. После стабилизации
- Blue держать тёплым — это точка отката. Остановить можно позже (после периода стабилизации, например 24 ч):
  ```bash
  docker stop core-api-blue && docker rm core-api-blue
  ```
- Помнить: hot-rollback работает, пока blue жив и совместим с текущей схемой БД. После «ломающей» миграции откат уже не так прост — это отдельный регламент.

### 5. Откат (rollback)
```bash
# вернуть upstream-active.conf на blue
sudo nginx -t && sudo nginx -s reload
docker ps | grep core-api-blue        # blue жив и healthy
```
Занимает секунды. Если проблема в образе green — просто не переключать; остановить green.

### 6. Миграции БД (expand-contract, отдельный регламент)
1. Expand: добавить колонки/таблицы (nullable), не ломая старую версию.
2. Деплой кода, который пишет и читает новое (green).
3. Contract: удалить старое в следующем релизе.
Blue-Green окно: новая версия обязана работать со старой схемой. Миграции — отдельной джобой с бэкапом, не внутри Blue-Green.

### 7. Чек-лист перед переключением
- образ immutable (тег = версия/commit, не latest);
- healthcheck в Dockerfile;
- оба цвета на разных loopback-портах, опубликованы только на 127.0.0.1;
- upstream вынесен в отдельный включаемый файл;
- `proxy_read_timeout`/`proxy_connect_timeout` настроены;
- логи и метрики различают цвет (label `color=green`);
- сессии/состояние вынесены в Redis/БД (иначе после переключения пользователи теряют сессию) или настроен sticky.

### 8. Нюансы Nginx
- `nginx -s reload` не прерывает текущие соединения; для долгоживущих websocket/SSE задать `worker_shutdown_timeout 30s;`, иначе старые worker'ы висят.
- `nginx -t` перед каждым reload — обязательно.
- Пассивный healthcheck в upstream: `server 127.0.0.1:18081 max_fails=3 fail_timeout=10s;`.
- Nginx резолвит upstream-хосты на старте: при смене имени контейнера нужен reload (в Blue-Green мы его и так делаем).
- В Paylater при аудите TLS: nginx 1.18 → 1.30.4, вывод TLS 1.0/1.1 и 3DES (см. tls-hardening).

## Проверка результата
- `curl -fsS http://127.0.0.1:18082/health` → 200 (green готов).
- `docker ps` — оба цвета healthy; `ss -ltnp | grep -E '18081|18082'`.
- `nginx -T | grep -A3 upstream` — активный цвет соответствует плану.
- Внешний smoke: `curl -fsS https://api.example.com/health` → 200.
- Метрики: error rate не выросла, p95 latency в SLO; в логах нет новых 5xx.

## Откат
- Смена upstream обратно на blue + `nginx -t && nginx -s reload` — секунды (пока blue-контейнер жив).
- Если проблема в образе green — не переключать; остановить green.
- Если миграция БД ломает — откат по регламенту миграций (обратная миграция/бэкап), не смешивать с rollback кода.

## Типовые ошибки и как их отличить
- Забыли `nginx -t` → reload с ошибкой; старые worker'ы живут, изменения не применились.
- После переключения 502 → green не ready / неверный порт / healthcheck не прошёл / приложение слушает не тот интерфейс.
- Контейнер опубликован на `0.0.0.0` вместо `127.0.0.1` → доступен в обход Nginx.
- Образ с `latest` → непонятно, что перекатили; тег по версии.
- Долгий reload при websocket → `worker_shutdown_timeout`.
- Сессии в памяти процесса → после переключения пользователи теряют сессию.
- `docker stop blue` сразу после переключения → нет быстрого отката.
- «Ломающая» миграция БД → green падает или тихо портит данные; правило: только expand-contract.

## Эскалация и стоп-условия
- Стоп: ошибки 5xx после переключения выше порога (например, 1–2 минуты), рост ошибок в логах, health не healthy, проблема с БД.
- Действие: немедленный откат (смена маршрута + reload), затем разбор — постмортем без поиска виноватых.
- Эскалация: владелец сервиса/разработка, руководитель; в окно релиза — дежурный.