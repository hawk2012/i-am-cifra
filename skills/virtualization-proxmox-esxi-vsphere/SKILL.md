---
name: virtualization-proxmox-esxi-vsphere
description: Proxmox VE HA-кластер, ESXi/vSphere и KVM: размещение и ёмкость ВМ, миграции, quorum, fencing и расчёт ресурсов. Применять при эксплуатации виртуализации, переносе ВМ, разборе отказов узлов и планировании ёмкости гипервизоров.
owner: Михаил Губин
---

# Виртуализация: Proxmox VE HA, ESXi/vSphere, KVM — размещение и ёмкость ВМ

## Когда применять
- Развернуть или обслуживать HA-кластер Proxmox VE; перенести ВМ между узлами; разобрать потерю quorum.
- Оценить ёмкость узла/кластера (vCPU, RAM, диск) и разместить ВМ по контурам.
- Эксплуатация VMware vSphere/ESXi: состояние хостов, миграция ВМ, снапшоты.
- Инцидент: узел выпал, ВМ не поднялась, «HA не сработал».

## Что это даёт (подтверждённый опыт)
- Развернул кластер Proxmox VE с высокой доступностью (HA) — в эксплуатации под рабочие нагрузки (Спарго Технологии).
- Эксплуатировал виртуализацию VMware vSphere в хостинге (vKurske.org): парк 52 Linux-серверов, рост платформы со 100 до 250 клиентских проектов.
- Разместил и вёл парк 46 ВМ (43 в работе, 3 резерв; 145 vCPU, 345 ГБ RAM, 7,3 ТБ дисков) в пяти контурах Paylater; кейс 31.12.2025: ВМ MSSQL 8 ядер/16 ГБ с CPU до 700% усилена 1 января до 16 ядер/64 ГБ.

## Границы компетенции
- Proxmox VE: развёртывание HA-кластера и эксплуатация — сам.
- vSphere: эксплуатация в хостинге; конкретные фичи (vMotion, DRS, SRS) и версии — проверять на месте.
- KVM: как гипервизор Proxmox (KVM/QEMU); отдельный «чистый» KVM-стек без Proxmox — не заявляю.
- Ёмкость считаю по факту мониторинга и инвентаря; методика — в навыке capacity-planning.
- Точные лимиты SAN/СХД и нагрузочные тесты конкретных хостов — проверять на месте, не по памяти.

## Предусловия и доступы
- Proxmox: root или пользователь с ролью `PVEVMAdmin`/`PVEAuditor` по SSH; для HA-операций — права на кластер.
- vSphere: учётка vCenter (read-only для диагностики; power/migration — для изменений), либо доступ к ESXi host client.
- До старта: окно работ (миграции и перезагрузки — только в окно), снапшоты/бэкапы ВМ, знание, где quorum и кто master.
- Проверка доступов:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL root@pve01.example.ru 'pveversion; pvecm status; ha-manager status'"
  ```

## Порядок работ

### 1. Инвентаризация (Proxmox)
```bash
pvecm status                      # quorum, master, число узлов
pvecm nodes
pvesh get /cluster/resources --type vm --output-format json | head -50
qm list
pvesm status                      # хранилища и их заполнение
ha-manager status                 # состояние HA-стека
ha-manager config                 # какие ресурсы под HA
```
Фиксируй: имя узла, VMID, имя ВМ, статус, на каком узле работает, сколько RAM/vCPU/диска.

### 2. Ёмкость узла
```bash
pvesh get /nodes/pve01/status --output-format json   # cpu, memory, ksm, uptime
free -h
df -h /var/lib/vz /var/lib/vz/images 2>/dev/null
vgs; lvs                             # если LVM-thin
```
Правило размещения: RAM не overcommit'им (резерв гипервизору 2–4 ГБ); vCPU — с запасом под пики (для БД пик ≤ 70–80% от vCPU); диск — thin с контролем заполнения и алертом 80%.

### 3. Создание и изменение ВМ
```bash
qm create 101 --name app-preprod --memory 4096 --cores 2 \
  --net0 virtio,bridge=vmbr0 --scsihw virtio-scsi-pci \
  --scsi0 local-lvm:32 --boot order=scsi0
qm set 101 --ipconfig0 ip=10.20.0.11/24,gw=10.20.0.1
qm start 101
qm resize 101 scsi0 +10G             # расширение диска
qm set 101 --memory 8192             # изменение RAM (hot-plug зависит от конфига ВМ)
```
Перед изменением прод-ВМ — снапшот: `qm snapshot 101 before-change`.

### 4. Миграция ВМ
```bash
qm migrate 101 pve02 --online --with-local-disks   # online, с локальными дисками
qm status 101
```
Для HA-ресурсов предпочтительно через HA-стек:
```bash
ha-manager migrate vm:101 pve02        # online-миграция
ha-manager relocate vm:101 pve02       # stop+start на другом узле
```
Проверь свободное место и RAM на целевом узле до миграции; для прод-БД — окно.

### 5. HA-стек Proxmox
Требования: ≥ 3 узла (кворум), общее хранилище для ВМ под HA, watchdog/fencing.
```bash
ha-manager add vm:100 --state started
ha-manager set vm:100 --state started|stopped|ignored|disabled
ha-manager remove vm:100
ha-manager status
journalctl -u pve-ha-lrm -n 50 --no-pager     # на узле с сервисом
journalctl -u pve-ha-crm -n 50 --no-pager     # на master-узле
```
Состояния сервиса: `started`, `stopped`, `recovery`, `fence`, `error`, `ignored`. При потере кворума узел с активными сервисами перезагружается по watchdog (~60 с) — это fencing, а не сбой.

### 6. Обновление Proxmox в HA-кластере
1. Вывести HA-сервисы с узла: `ha-manager migrate vm:<id> <другой-узел>` (или `relocate`).
2. Обновить узел: `apt update && apt full-upgrade -y` (или `pveupdate`).
3. Перезагрузить, дождаться `pvecm status` (quorum OK) и `ha-manager status`.
4. Вернуть сервисы обратно. По одному узлу за раз.

### 7. ESXi / vSphere
Диагностика хоста (ESXi shell или PowerCLI):
```powershell
Connect-VIServer -Server vcenter.example.ru
Get-VMHost | Format-Table Name, ConnectionState, MemoryUsageGB, CpuUsageMhz
Get-VM | Where-Object PowerState -ne 'PoweredOn' | Format-Table Name, PowerState
Get-Datastore | Format-Table Name, FreeSpaceGB, CapacityGB
```
Напрямую на ESXi:
```bash
esxcli system version get
esxcli vm process list
vim-cmd vmsvc/getallvms
vim-cmd vmsvc/power.on <vmid>
esxcli storage core path list
```
Миграция ВМ: `Move-VM -VM <имя> -Destination <хост>` (vMotion) — в окно, с проверкой сети и хранилища.

### 8. Размещение и ёмкость парка
- Веди реестр: ВМ → контур (prod/preprod/admin/test) → vCPU/RAM/диск → владелец.
- Считай загрузку кластера: `pvesh get /cluster/resources --type vm` + `pvesh get /nodes/<node>/status`; для vSphere — `Get-VMHost`/`Get-Cluster`.
- Резерв: держи 2–3 свободных ВМ/узла под восстановление и рост (в Paylater — 3 резервные ВМ из 46).
- Алерты по ёмкости 80% с эскалацией — см. capacity-planning.

## Проверка результата
- `pvecm status` — quorum OK, все узлы в кластере.
- `ha-manager status` — нужные сервисы `started`, master определён.
- `qm status <vmid>` — ВМ running на ожидаемом узле; `pvesh get /nodes/<target>/status` — ресурсы в норме.
- Миграция: `qm status` + health-запрос внутри ВМ; в vSphere — `Get-VM | ft Name, PowerState`.
- После обновления: `pveversion -v`, `systemctl --failed` пусто, сервисы отвечают.

## Откат
- Миграция: `qm migrate <vmid> <обратно>` или `ha-manager migrate vm:<id> <обратно>`; при сбое — `ha-manager relocate`.
- Изменение конфигурации ВМ: `qm set` с прежними значениями; снапшот — `qm rollback <vmid> before-change`.
- HA: временно вывести ресурс из-под HA — `ha-manager set vm:<id> --state ignored`, потом вернуть `--state started`.
- vSphere: снапшот ВМ до изменений; `Move-VM` обратно на исходный хост.
- Обновление узла: откат пакета из кэша (`apt install <пакет>=<версия>`) или восстановление узла из бэкапа/образа.

## Типовые ошибки и как их отличить
- Миграция падает: нет места на целевом хранилище или локальный диск без `--with-local-disks`; читай вывод `qm migrate` целиком.
- Quorum lost (2 из 3 узлов): узел без кворума уйдёт в self-fence по watchdog — не запускай ВМ вручную на изолированном узле, дождись восстановления кворума.
- «HA не сработал»: проверь, что ресурс вообще в `ha-manager config`, что хранилище общее, а watchdog/fencing настроен; смотри `journalctl -u pve-ha-crm`.
- `qm shutdown` не завершается → `qm stop` только для зависшей ВМ (риск потери данных).
- Переподписка vCPU: в Proxmox — steal/pressure в `pvesh get /nodes/<node>/status`, в vSphere — CPU Ready; для прод-БД не допускать.
- Диск ВМ «thin» закончился на СХД: `pvesm status` и место на хранилище, а не `df` внутри ВМ.

## Эскалация и стоп-условия
- Стоп: потеря кворума; ошибки дисковых массивов (SMART, degraded pool); любые работы на HA в проде вне окна; миграция прод-БД без согласованного окна и отката.
- Эскалация: руководитель/владелец инфраструктуры; при недоступности узла с прод-нагрузкой — эскалация с вариантами (перенос, усиление, деградация сервиса), как 31.12.2025.
- После инцидента — постмортем и обновление runbook'а.