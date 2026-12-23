---
name: cicd-gitlab
description: GitLab CI: ручные проверки ключевых сценариев перед релизом, автотесты, smoke-проверки, gate'ы качества и Trivy в CI. Применять при настройке пайплайнов, добавлении проверок перед деплоем, сканировании образов и защите прод-релиза.
owner: Михаил Губин
---

# GitLab CI: гейты качества, smoke, Trivy и ручной релиз

## Когда применять
- Настроить пайплайн: build → test → scan → deploy-test → smoke → release.
- Добавить Trivy (уязвимости образа/ФС), автотесты и smoke-проверки как обязательные gate'ы.
- Сделать прод-релиз ручным (`when: manual`), защищённым веткой/окружением, с регламентом.
- Разобрать: пайплайн зелёный, а релиз сломался; секреты в логах; гонки деплоя.

## Что это даёт (подтверждённый опыт)
- Paylater: перед каждым релизом — ручные проверки ключевых сценариев, автотесты и smoke-проверки в GitLab CI; регламент работ в проде (окна, согласования, миграции отдельным регламентом).
- Trivy в CI — часть аудита ИБ ЦБ РУз: каждая мера подтверждена сканом, логом или отчётом.
- Спарго: перед релизами лично тестировал ПО вручную по ключевым сценариям и автоматически через CI-проверки.

## Границы компетенции
- GitLab CI — продвинутый уровень: стадии, rules, manual gates, protected branches/environments, resource_group.
- Trivy — конфигурация сканирования и порогов; конкретные CVE-исключения согласуются, а не «глушатся».
- Написание автотестов приложения — обычно зона разработки; здесь — организация testing-стадии, gate и smoke.
- Имена и раннеры конкретного проекта — проверять на месте, не угадывать.

## Предусловия и доступы
- Доступ к проекту GitLab: Developer+ для правки `.gitlab-ci.yml`, Maintainer для защищённых переменных/веток/окружений.
- Раннер с docker executor; Container Registry проекта (`CI_REGISTRY_IMAGE`).
- Переменные CI/CD (protected, masked): ключи registry (предустановлены), SSH-ключ деплоя, токены — не в открытом виде.
- Проверить: `.gitlab-ci.yml` в репозитории, ветка `main` защищена, окружение `production` защищено.

## Порядок работ

### 1. Стадии
```yaml
stages: [build, test, scan, deploy-test, smoke, release]
```

### 2. Build — образ с тегом по коммиту
```yaml
build:
  stage: build
  image: docker:27
  services: [docker:27-dind]
  script:
    - echo "$CI_REGISTRY_PASSWORD" | docker login -u "$CI_REGISTRY_USER" --password-stdin "$CI_REGISTRY"
    - docker build -t "$CI_REGISTRY_IMAGE:$CI_COMMIT_SHORT_SHA" .
    - docker push "$CI_REGISTRY_IMAGE:$CI_COMMIT_SHORT_SHA"
  rules:
    - if: $CI_COMMIT_BRANCH == "main" || $CI_PIPELINE_SOURCE == "merge_request_event"
```
Тег — версия/commit, не `latest`.

### 3. Автотесты
```yaml
test:
  stage: test
  script: ["..."]         # unit-тесты проекта
  artifacts:
    when: always
    reports:
      junit: "**/junit.xml"
```

### 4. Trivy — сканирование образа и ФС
```yaml
trivy-fs:
  stage: scan
  image:
    name: aquasec/trivy:0.50.0
    entrypoint: [""]
  script:
    - trivy fs --exit-code 1 --severity HIGH,CRITICAL --no-progress --ignore-unfixed .
  allow_failure: false

trivy-image:
  stage: scan
  image:
    name: aquasec/trivy:0.50.0
    entrypoint: [""]
  script:
    - trivy image --exit-code 1 --severity HIGH,CRITICAL --no-progress
        --username "$CI_REGISTRY_USER" --password "$CI_REGISTRY_PASSWORD"
        "$CI_REGISTRY_IMAGE:$CI_COMMIT_SHORT_SHA"
  allow_failure: false
```
- Встроенный шаблон GitLab Container Scanning (GitLab 15.6+): `include: - template: Jobs/Container-Scanning.gitlab-ci.yml` (в старых версиях — `Security/Container-Scanning.gitlab-ci.yml`).
- Порог: HIGH/CRITICAL — блок; MEDIUM — отчёт. `--ignore-unfixed` — только осознанно.
- Не отключать скан: исключение — через `.trivyignore` с обоснованием и сроком, через MR.

### 5. Deploy-test → Smoke
```yaml
deploy-test:
  stage: deploy-test
  script:
    - ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL deploy@$TEST_HOST
        'cd /opt/app && docker compose pull && docker compose up -d'

smoke:
  stage: smoke
  script:
    - curl -fsS --max-time 10 https://test.example.ru/health
    - curl -fsS --max-time 10 https://test.example.ru/api/v1/status
  allow_failure: false
```
Smoke — обязательная стадия после деплоя на тест; проверяет ключевые сценарии/эндпоинты.

### 6. Ручной прод-релиз
```yaml
deploy-prod:
  stage: release
  when: manual
  allow_failure: false          # иначе пайплайн зелёный без деплоя
  resource_group: production    # не даёт двум деплоям идти параллельно
  rules:
    - if: $CI_COMMIT_BRANCH == "main"
  environment:
    name: production
    url: https://paylater.uz
  script: ["..."]               # переключение Blue-Green (см. docker-bluegreen-nginx)
```
Защита: protected branch `main`, protected environment `production` (запуск — только Maintainer+).
Перед нажатием: чек-лист ручных проверок ключевых сценариев (оплата, скоринг, кабинет, backoffice) — в описании MR/задаче, подтверждение в комментарии; окно согласовано.

### 7. Rules и гигиена
- MR-пайплайн (`$CI_PIPELINE_SOURCE == "merge_request_event"`) и main-пайплайн — раздельно.
- `interruptible: true` для тестов; `artifacts: expire_in`.
- Секреты — masked/protected; не выводить `set -x`/`echo $SECRET`.
- Гейты без `allow_failure: true` (иначе gate не блокирует).
- Не деплоить при красном пайплайне; обход — только решением руководителя с записью.
- Прод-деплой из `main` и только из него.

### 8. Наблюдение после релиза
Метрики (RPS, error rate, p95 latency), логи, алёрты; при деградации — откат Blue-Green (смена маршрута + reload).

## Проверка результата
- Пайплайн зелёный по всем стадиям; `test`-артефакты junit, `trivy` — без HIGH/CRITICAL.
- `smoke` реально ходит на тестовый контур и падает при ошибке (проверить намеренно сломанным URL).
- Прод-джоба запускается только руками, записана в history окружения; пайплайн без ручного запуска не зелёный на `deploy-prod`? (manual с `allow_failure: false` блокирует как «blocked»).
- Откат: повторный запуск пайплайна предыдущего коммита/тега с прежним образом.

## Откат
- Релиз: вернуть предыдущий образ / переключить Blue-Green обратно (см. docker-bluegreen-nginx); в GitLab — запустить deploy предыдущего тега/коммита.
- CI-изменение: git revert MR с `.gitlab-ci.yml`.
- Trivy-исключение: убрать запись из `.trivyignore` / вернуть прежний allow_failure.

## Типовые ошибки и как их отличить
- `when: manual` по умолчанию `allow_failure: true` → пайплайн зелёный, деплой не блокирует. Ставить `allow_failure: false`.
- Деплой прошёл, smoke не запускался → нет стадии/needs в пайплайне.
- Секреты в логах: `set -x`, `echo $VAR` — маскировать, переписать скрипт.
- Trivy красный на CVE базового образа → обновить базовый образ, не глушить.
- Две джобы деплоя одновременно → `resource_group`.
- Ручной прод-деплой из незащищённой ветки → rules + protected branches.
- `docker:latest`/`docker:27-dind` не на privileged-раннере → dind не стартует.
- Кэш/артефакты без `expire_in` → распухший storage.
- PowerShell-синтаксис на Linux-раннере (или наоборот) — shell зависит от раннера.

## Эскалация и стоп-условия
- Стоп: пайплайн красный, а «надо срочно» — не деплоить (обход только решением руководителя); утечка секрета в лог — немедленно ротировать; change freeze/инцидент.
- Эскалация: владелец проекта/DevOps, руководитель; при инциденте ИБ — ИБ.