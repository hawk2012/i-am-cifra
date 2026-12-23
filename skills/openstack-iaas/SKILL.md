---
name: openstack-iaas
description: OpenStack IaaS: ВМ, сети, security groups, квоты, снапшоты и эксплуатация парка 46 ВМ в пяти контурах. Применять при создании/ресайзе инстансов, изменениях сетевого доступа и квот, разборе ошибок запуска и учёте ёмкости облака.
owner: Михаил Губин
---

# OpenStack IaaS: ВМ, сети, security groups, квоты, эксплуатация парка

## Когда применять
- Создать, изменить, перезагрузить или удалить инстанс; расширить диск; сделать снапшот ВМ.
- Изменить правила security groups, плавающие IP, сети и маршруты контуров.
- Разобрать ошибку: «Quota exceeded», «No valid host was found», инстанс в ERROR.
- Учёт и эксплуатация парка (в Paylater — 46 ВМ: 43 в работе, 3 в резерве; пять контуров и DWH).

## Что это даёт (подтверждённый опыт)
- Развернул инфраструктуру с нуля на 46 ВМ (43 в работе, 3 в резерве; 145 vCPU, 345 ГБ RAM, 7,3 ТБ дисков): пять изолированных контуров — прод 20, PreProd 7, административный 8, тестовый 5, прочие 6 — и DWH; стек OpenStack, развёртывание воспроизводится через IaC (Terraform, Ansible).
- Результат: продукт на 1000+ пользователей работает на собственной инфраструктуре, контуры изолированы.
- В рамках аудита ИБ ЦБ РУз: RBAC, MFA для VPN и админ-панелей, CrowdSec на всех серверах, Vault KV v2 с ротацией.

## Границы компетенции
- OpenStack как IaaS (инстансы, сети, SG, квоты, снапшоты) — эксплуатация, сам.
- Глубокая настройка самих сервисов OpenStack (Nova/Neutron/Keystone под капотом) — не заявляю; уточняй, кто владеет облаком (managed-провайдер или self-hosted).
- Kubernetes — только проектирование и тестовые контуры (см. kubernetes-design), не прод.
- Версии CLI и набор расширений (openstack client) — проверять на месте: `openstack --version`, `openstack extension list`.

## Предусловия и доступы
- Файл облака (`clouds.yaml`) или `openrc`: `OS_AUTH_URL`, `OS_USERNAME`, `OS_PASSWORD` (пароль — из Vault, не в репозитории), `OS_PROJECT_NAME`, `OS_USER_DOMAIN_NAME`.
- Роль: member/project admin для операций в своём проекте; admin — для квот и `--all-projects`.
- Проверить доступ:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL ops@bastion 'openstack token issue -f value -c id >/dev/null && openstack server list --long | head'"
  ```
  (если CLI стоит на bastion; локально — те же команды из Git Bash с настроенным окружением).

## Порядок работ

### 1. Инвентаризация парка
```bash
openstack --version
openstack project list
openstack server list --all-projects --long
openstack server list --project <project> --long
openstack flavor list
openstack image list
openstack volume list --all-projects
openstack network list
openstack router list
openstack hypervisor list
openstack hypervisor stats show      # vcpus_used/vcpus, memory_mb_used, local_gb_used
```
Учёт по контурам: имя ВМ = `<контур>-<роль>-<номер>` (prod-/preprod-/admin-/test-), метаданные — `contour`.

### 2. Квоты
```bash
openstack quota show <project>
openstack quota set --instances 50 --cores 160 --ram 320000 --volumes 80 --gigabytes 6000 <project>
```
Перед изменением сохрани исходное: `openstack quota show <project> > quota-before.txt`.
Квота не лечит нехватку физических ресурсов: сверяй с `openstack hypervisor stats show`.

### 3. Создание инстанса
```bash
openstack server create \
  --flavor m1.small --image ubuntu-22.04 --key-name ops \
  --security-group sg-web --network net-prod --wait \
  --property contour=prod app-prod-01
openstack floating ip create public
openstack server add floating ip app-prod-01 <FIP>
openstack server show app-prod-01 -f yaml
```
После старта — проверка по SSH (через бастион) и health-запрос.

### 4. Сети и security groups
```bash
openstack security group list
openstack security group rule list sg-web
openstack security group rule create --protocol tcp --dst-port 22 \
  --remote-ip 10.0.0.0/8 sg-web
openstack security group rule delete <rule-id>
openstack network list
openstack subnet list
```
Правила: default deny; SSH — только с bastion/админ-сети; БД — только с app-сетей; никаких `0.0.0.0/0` на 22/3306/1433/5432. Изменение SG — через код/Terraform, ручное — с записью в журнал.

### 5. Изменение ресурсов и снапшоты
```bash
openstack server image create --name app-prod-01-snap-20261222 app-prod-01   # снапшот диска
openstack server resize --flavor m1.large app-prod-01
openstack server resize --confirm app-prod-01     # обязательное подтверждение
# или откат: openstack server resize --revert app-prod-01
```
Ресайз RAM/CPU у OpenStack — через смену flavor; подтверждение обязательно, иначе инстанс висит в `VERIFY_RESIZE`.

### 6. Миграция и аварийные операции
```bash
openstack server migrate --live-migration --host compute02 app-prod-01
openstack server show app-prod-01 -f value -c status
openstack console log show app-prod-01
openstack server reboot app-prod-01          # мягкая перезагрузка
openstack server reboot --hard app-prod-01   # только если мягкая не сработала
```
`openstack server rebuild --image ...` перезаписывает диск инстанса — только с подтверждённым бэкапом/снапшотом и явным решением.

### 7. Эксплуатация парка 46 ВМ
- Веди реестр: ВМ → контур → vCPU/RAM/диск → владелец → IP → SG → квота проекта.
- Раз в неделю: `openstack hypervisor stats show` и `openstack server list --all-projects --long` → процент утилизации (vcpus_used/vcpus, memory_mb_used/memory_mb, local_gb_used/local_gb).
- Держи резерв: 3 из 46 ВМ свободны под восстановление и рост.
- Алерты по ёмкости 80% с эскалацией — см. capacity-planning.
- Дрейф: ручные изменения в облаке сверять с Terraform (`terraform plan` должен быть пустым, см. terraform-ansible-iac).

## Проверка результата
- `openstack server show <name> -f yaml` — `status: ACTIVE`, правильные network/security groups.
- `openstack server list --long --project <project>` — ожидаемый набор ВМ.
- `openstack quota show <project>` — квоты соответствуют плану.
- Подключение: `nc -zv <ip> <port>` / `curl -fsS http://<ip>/health` с разрешённого сегмента; `openstack console log show <server>` — cloud-init отработал.
- После resize — статус `ACTIVE` (не `VERIFY_RESIZE`).

## Откат
- Ошибочно созданный инстанс: `openstack server delete <name>`.
- Resize: `openstack server resize --revert <server>` (пока не подтверждён).
- SG: удалить добавленное правило `openstack security group rule delete <rule-id>`; вернуть прежний набор.
- Квота: вернуть значения из `quota-before.txt` (`openstack quota set ...`).
- Снапшот: `openstack image list` → создать сервер из образа-снапшота при откате.

## Типовые ошибки и как их отличить
- `Quota exceeded` — квота проекта; `No valid host was found` — нет свободных ресурсов на compute/не подходит flavor или aggregate. Смотреть оба: `openstack quota show` и `openstack hypervisor stats show`.
- Инстанс в ERROR: `openstack server show <id> -f value -c fault`, `openstack console log show <id>`.
- Плавающий IP не пингуется: SG ingress, FIP не привязан, нет маршрута/шлюза в подсети.
- `VERIFY_RESIZE` навсегда: не сделан `--confirm`/`--revert`.
- После reboot нет сети: cloud-init/маршрут по умолчанию; смотреть `console log show` и `/var/log/cloud-init.log` внутри.
- `--all-projects` пусто при отсутствии admin-роли — это не «ВМ нет», а права.

## Эскалация и стоп-условия
- Стоп: квота/ёмкость гипервизоров на границе; любые работы на прод-контуре вне окна; `rebuild`, удаление дисков/ВМ и изменение SG с открытием доступа в интернет; подозрение на компрометацию (открытые порты, чужой ключ).
- Эскалация: администратор облака/провайдер (тикет), руководитель; при инциденте ИБ — ИБ-подразделение.