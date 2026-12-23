---
name: terraform-ansible-iac
description: Terraform и Ansible: воспроизводимое развёртывание, слои IaC, state, регламент изменений, Ansible-роли под парк серверов. Применять при изменении инфраструктуры как кода, работе с terraform state/plan и прогонах плейбуков по парку ВМ.
owner: Михаил Губин
---

# Terraform и Ansible: инфраструктура как код

## Когда применять
- Изменить инфраструктуру (сети, ВМ, диски, SG, DNS) через Terraform — с планом, ревью и откатом.
- Настроить серверы парком: Ansible-роли (base, docker, monitoring, users, sysctl).
- Разобрать drift: terraform plan показывает изменения, которых не делали.
- Работа с terraform state: backup, move, import; инвентаризация для Ansible.

## Что это даёт (подтверждённый опыт)
- Paylater: развернул инфраструктуру с нуля на 46 ВМ в пяти изолированных контурах; развёртывание воспроизводится через IaC (Terraform, Ansible), стек — OpenStack, Docker, Kubernetes (тест).
- Спарго: автоматизация на Bash/Python/PowerShell — −30% ручных операций; командные стандарты и проверяемость.
- vKurske.org: автоматизировал развёртывание на Bash для парка 52 Linux-серверов.

## Границы компетенции
- Terraform (провайдер OpenStack, структура модулей, state, plan/apply) — сам; другие провайдеры (AWS, Yandex, Selectel) — по документации конкретного провайдера.
- Ansible (роли, плейбуки, инвентарь, vault) — сам; Galaxy-коллекции — проверять на месте.
- Kubernetes-манифесты через Terraform — только тестовые контуры (см. kubernetes-design).
- Секреты: не в tfvars/инвентаре в открытом виде — Vault/env; не «додумывать» секретные поля.
- Применение в прод — только в окно, через ревью, с бэкапом state.

## Предусловия и доступы
- `terraform` (версия зафиксирована), `ansible`/`ansible-playbook`, `ansible-lint` (желательно).
- Доступ к облаку: `OS_AUTH_URL`, `OS_USERNAME`, `OS_PASSWORD` (из Vault), `OS_PROJECT_NAME`; SSH-ключи для Ansible.
- Backend state: S3-совместимый бакет с versioning (или другой backend) — с проверкой версионирования; доступ ограничен.
- Проверить до старта:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL ops@bastion 'cd /opt/infra && terraform state list | head; terraform plan -detailed-exitcode -var-file=env.tfvars'"
  ```
  Код возврата `terraform plan -detailed-exitcode`: 0 — изменений нет, 2 — есть изменения, 1 — ошибка.

## Порядок работ

### 1. Структура репозитория (слои)
```
infra/
  modules/
    vm/  network/  security-group/
  envs/
    prod/   main.tf backend.tf terraform.tfvars
    preprod/
    test/
  ansible/
    inventories/prod/hosts.yml
    roles/
      common/{tasks,handlers,templates,defaults,meta}
      docker/
      monitoring/
    playbooks/site.yml
```
Слои: сеть → ВМ → конфигурация (Ansible). Terraform создаёт ресурсы, Ansible настраивает; одно и то же не дублировать.

### 2. Backend (state)
```hcl
terraform {
  required_version = ">= 1.5"
  required_providers { openstack = { source = "terraform-provider-openstack/openstack" } }
  backend "s3" {
    bucket         = "tf-state-infra"
    key            = "envs/prod/terraform.tfstate"
    region         = "ru-1"
    endpoints      = { s3 = "https://s3.ru-1.storage.selcloud.ru" }
    use_path_style = true
  }
}
```
- Версионирование бакета включить (см. s3-selectel-servercore) — это бэкап state.
- Locking: у S3-совместимых хранилищ DynamoDB-лока нет; регламент «один apply за раз» и CI-очередь.
- State не хранить в git; доступ к бакету — по минимальным правам; секреты помнить: state может содержать чувствительные значения.

### 3. Цикл Terraform
```bash
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -var-file=envs/prod/prod.tfvars -out=tfplan
terraform show -no-color tfplan | less       # прочитать план руками
terraform apply tfplan
```
Правила: apply только по сохранённому плану; план приложить к MR/задаче; план с неожиданными `destroy`/`replace` — стоп и разбор.

### 4. Регламент изменений (прод)
- Изменение описано в задаче/MR; план приложен; окно согласовано.
- Бэкап state: `terraform state pull > state-backup-$(date +%F-%H%M).json` (или версия в S3 с versioning).
- Никаких ручных правок в облаке «потом догоним» — любое изменение через код, иначе drift.
- Один apply за раз; после — `terraform plan` пустой.
- `prevent_destroy = true` на БД/диски/сети; `create_before_destroy` где применимо; `moved`/`import` вместо пересоздания.
- Секреты — не в tfvars: `sensitive = true`, значения из env/Vault.
- Версии провайдеров зафиксированы (`required_providers` + lock-файл `.terraform.lock.hcl` в git).
- Drift-контроль: plan по расписанию в CI → алерт при расхождении.

### 5. Операции со state (осторожно)
```bash
terraform state list
terraform state show <address>
terraform state pull > state-backup.json     # ОБЯЗАТЕЛЬНО до любых операций
terraform state mv <old> <new>
terraform import <address> <id>
```
`terraform state rm`/`push` — только по регламенту и с подтверждением владельца. После любых операций — `terraform plan` без неожиданных `replace`/`destroy`.

### 6. Ansible: инвентарь и роли
```yaml
# ansible/inventories/prod/hosts.yml
all:
  children:
    prod:
      hosts:
        app01:
          ansible_host: 10.0.0.11
        app02:
          ansible_host: 10.0.0.12
```
`ansible.cfg`: `inventory = inventories/prod/hosts.yml`, `remote_user = ops`, `private_key_file = ~/.ssh/id_ed25519`, `host_key_checking = False` (только в доверенной сети/через бастион).
Роль: `tasks/main.yml` — идемпотентно (модули, `state: present`, `creates`); изменения → `notify` → `handlers/main.yml`; шаблоны — `templates/*.j2`.
```yaml
# playbooks/site.yml
- name: Base configuration
  hosts: all
  become: true
  roles:
    - common
    - docker
```
Запуск:
```bash
ansible all -m ping -i inventories/prod/hosts.yml
ansible-playbook -i inventories/prod/hosts.yml playbooks/site.yml --syntax-check
ansible-playbook -i inventories/prod/hosts.yml playbooks/site.yml --check --diff   # dry-run сначала
ansible-playbook -i inventories/prod/hosts.yml playbooks/site.yml --limit app01      # первая волна — один хост
ansible-playbook -i inventories/prod/hosts.yml playbooks/site.yml
```
- `--check --diff` — обязательно до прода; `--limit` — волнами; `-f 20` — параллельность на парке; `--tags`/`--list-tasks`.
- Секреты: `ansible-vault encrypt_string` / `ansible-vault view`; пароль vault — вне репозитория.
- Идемпотентность: повторный прогон → `changed=0`.
- Линт: `ansible-lint` до MR.

### 7. Связка Terraform → Ansible
- Output'ы Terraform → inventory (шаблон `inventory.tpl` + `local_file`), либо dynamic inventory по облаку.
- После `terraform apply` обновить inventory и прогнать плейбук; порядок фиксировать в runbook.

## Проверка результата
- Terraform: `terraform plan -detailed-exitcode` → 0 (нет изменений); `terraform output`; `terraform state list`.
- В облаке ресурсы совпадают с кодом: `openstack server list --long`, `openstack network list`.
- Ansible: `ansible all -m ping` — все PONG; повторный прогон — `changed=0`; `--syntax-check` без ошибок.
- Drift: plan пустой; при расхождении — источник найден и устранён.

## Откат
- Terraform: вернуть предыдущую версию кода (git revert) → plan → apply; state — восстановить из версии S3-бакета или `state-backup.json` (сверять `lineage`/`serial`); удалённый ресурс — пересоздать из кода или `terraform import`.
- Никогда не править state руками без бэкапа и подтверждения.
- Ansible: откат = предыдущая версия роли (`git revert`) + повторный прогон; `--check --diff` покажет изменения; ручные правки конфигов не приветствуются — только через роль.
- `terraform destroy -target <ресурс>` — только в тестовом контуре.

## Типовые ошибки и как их отличить
- Два инженера применили план без блокировки → конфликт/перезапись state. Лечение: версии state в S3, регламент, CI-очередь.
- Plan показывает `destroy`/`replace` для БД или диска → остановиться, разобраться (почему lifecycle не защитил), не подтверждать.
- Drift: plan меняет то, что правили руками в облаке → привести в код или `import`.
- Секреты в tfvars или state → ограничить доступ к бакету, значения — из Vault/env, `sensitive = true`.
- Ansible не идемпотентен (`shell`/`command` без `creates`, `changed` каждый прогон) → переписать на модули.
- `gather_facts` падает на хосте без Python → bootstrap через `raw` модуль.
- `become` не работает → нет sudoers; проверить `ansible -b -m ping`.
- `host_key_checking = False` в недоверенной сети — MITM; только доверенный сегмент/бастион.
- `forks` по умолчанию 5 — медленно на 46+ хостах; `-f 20`.

## Эскалация и стоп-условия
- Стоп: plan с `destroy`/`replace` прод-БД, диска, сети; отсутствие бэкапа state; работа вне окна; ситуация «изменения в облаке есть, а в коде нет» — сначала выровнять.
- Эскалация: руководитель/владелец инфраструктуры; второй инженер для ревью плана; для state-операций — только с явным подтверждением владельца.