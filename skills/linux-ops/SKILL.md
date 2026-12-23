---
name: linux-ops
description: Эксплуатация ядра Linux: sysctl под HighLoad, обновления системы и безопасности, systemd, дисковая подсистема и пошаговый разбор «сервер тормозит». Применять при деградации сервера, тюнинге, обновлениях и разборе инцидентов на Linux-узлах.
owner: Михаил Губин
---

# Эксплуатация Linux: ядро, sysctl, обновления, systemd, диск и разбор «сервер тормозит»

## Когда применять
- Сервер «тормозит»: высокий load average, низкий CPU при высокой нагрузке, OOM, диск заполнен или кончились inode.
- Нужно настроить sysctl под HighLoad, обновить систему и безопасность, разобраться с systemd-юнитом.
- Разбор инцидента: сервис упал, не стартует, перезагрузился сам, «сам по себе» умер после обновления.
- Плановые работы: обновление ядра/пакетов, изменение лимитов, подготовка узла к нагрузке.

## Что это даёт (подтверждённый опыт)
- Администрировал ядро Linux и sysctl, устанавливал обновления системы и безопасности (Спарго Технологии): sysctl оптимизирован под HighLoad, система и безопасность обновлены до актуальных версий.
- Эксплуатировал парк из 52 Linux-серверов (vKurske.org): разбирал инциденты по логам, а не перезапуском; автоматизировал типовые операции на Bash.
- На проде Paylater ввёл регламент работ, алерты по симптомам и по ёмкости 80% с эскалацией, runbook'и и постмортемы; −40% времени первичной диагностики.

## Границы компетенции
- Сам: диагностика и тюнинг Linux, systemd, обновления, диск, логи, sysctl, Bash-автоматизация.
- Основной дистрибутив — Debian/Ubuntu (apt). Для RHEL-семейства (dnf) команды приведены, но проверяй на месте.
- Конкретные параметры ядра под конкретное ПО (БД, JVM, Redis) — проверять на стенде и по документации вендора, не «по памяти».
- Перед reboot продуктивного узла — окно и согласование; это не технический, а организационный стоп.

## Предусловия и доступы
- SSH-ключ и пользователь с sudo (NOPASSWD или пароль), доступ к журналам.
- Подключение с рабочей машины (Windows 11, Git Bash/MSYS2) — через PowerShell:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL ops@10.0.0.10 'hostname; uptime'"
  ```
- До старта зафиксировать: ОС и ядро, окно работ, наличие снапшота/бэкапа ВМ (или подтверждение, что узел в бэкапе).
- Проверить доступ и базовое состояние:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL ops@10.0.0.10 'cat /etc/os-release; uname -a; uptime; free -m; df -h; df -i; systemctl --failed'"
  ```

## Порядок работ

### 1. Зафиксировать факт (baseline)
```bash
uptime; cat /proc/loadavg; nproc
vmstat 1 5
free -m
dmesg -T | tail -50            # OOM killer, ошибки ядра
journalctl -p err -b --no-pager | tail -50
```
`loadavg` сравнивай с `nproc`: load 16 при 8 ядрах — перегрузка, load 2 при 8 ядрах — норма.

### 2. Разложить «тормозит» по ресурсам
- **CPU**: `top -b -n 1 | head -20`, `pidstat 1 5`, `mpstat -P ALL 1 3`. Смотри `st` (steal) в `top`: steal > 0 на ВМ — проблема гипервизора/соседей, а не гостя.
- **Память**: `free -m`, `vmstat 1 5` (si/so — активный своп), `ps aux --sort=-rss | head`, `slabtop`.
- **Диск**: `df -h`, `df -i`, `du -x -h --max-depth=1 / | sort -h | tail`, `lsof +L1` (удалённые, но открытые файлы), `iostat -xz 1 3` (await, %util).
- **Load без CPU**: процессы в D-state (uninterruptible sleep) — диск/сеть/NFS:
  ```bash
  ps -eo state,pid,comm | awk '$1 ~ /D/'
  ```
- **Сеть**: `ss -s`, `ss -tanp | head`, счётчики conntrack.
- **Логи**: `journalctl -u <сервис> -n 200 --no-pager`, `/var/log/syslog`, `dmesg -T`.

### 3. sysctl под HighLoad
Файл `/etc/sysctl.d/99-highload.conf`:
```
fs.file-max = 2097152
vm.swappiness = 10
vm.dirty_ratio = 15
vm.dirty_background_ratio = 5
net.core.somaxconn = 65535
net.core.netdev_max_backlog = 65535
net.ipv4.tcp_max_syn_backlog = 65535
net.ipv4.tcp_tw_reuse = 1
net.ipv4.ip_local_port_range = 10240 65000
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
```
Применить и проверить:
```bash
sudo sysctl --system
sysctl vm.swappiness net.core.somaxconn
```
- `vm.overcommit_memory = 1` ставь только осознанно (Redis, JVM) — иначе оставь 0.
- `tcp_tw_recycle` не использовать: удалён из ядра, ломает NAT.
- Лимиты файлов: `/etc/security/limits.d/99-highload.conf` (`* soft/hard nofile 65535`) и для systemd — drop-in `DefaultLimitNOFILE=65535`.

### 4. systemd
```bash
systemctl status <сервис>
systemctl --failed
journalctl -u <сервис> -n 200 --no-pager
systemd-analyze blame
systemd-analyze critical-chain
systemctl edit <сервис>        # drop-in, не правь vendor-юнит
systemctl daemon-reload
```
Отличие «упал» от «не стартовал»: `systemctl status` показывает код выхода и последние строки журнала; `systemctl is-active` — только состояние.

### 5. Обновления системы и безопасности
Debian/Ubuntu:
```bash
sudo apt update
apt list --upgradable
sudo apt-get upgrade -y                 # безопасный вариант
sudo apt-get install --only-upgrade <пакет>
cat /var/run/reboot-required 2>/dev/null
```
RHEL-семейство:
```bash
sudo dnf check-update
sudo dnf upgrade --security -y
needs-restarting -r
```
Правила: снапшот/бэкап до обновления; окно; ядро обновляется вместе с пакетами — после ядра нужен reboot; после обновления проверь `systemctl --failed` и ключевые сервисы.

### 6. Дисковая подсистема
```bash
lsblk -f
df -hT; df -i
iostat -xz 1 3                          # await, %util, aqu-sz
sudo smartctl -a /dev/sda | head -40    # если доступен
```
Заполнение раздела: ищи крупные каталоги (`du`), удалённые открытые файлы (`lsof +L1`), логи (`journalctl --vacuum-size=1G`), старые ядра (`apt autoremove` — осторожно).

## Проверка результата
- `uptime` — load ниже `nproc`; `vmstat 1 5` — si/so нулевые.
- `iostat -xz` — await и %util в норме для нагрузки.
- `systemctl --failed` — пусто; ключевые сервисы отвечают (health-запрос).
- `sysctl -n vm.swappiness` = 10; `df -h` и `df -i` — запас есть.
- После обновления: `uname -a` (новое ядро после reboot), `systemctl --failed` пусто, сервисы подняты.

## Откат
- sysctl: удалить/поправить `/etc/sysctl.d/99-highload.conf`, затем `sudo sysctl --system`; временное значение — `sudo sysctl -w vm.swappiness=10`.
- systemd drop-in: `sudo systemctl revert <сервис>` (снимает все переопределения) или удалить drop-in и `daemon-reload`.
- Пакет: `sudo apt install <пакет>=<версия>` (версия должна быть в кэше — `apt-cache policy <пакет>`); ядро — загрузка предыдущего через GRUB.
- ВМ: откат на снапшот (см. virtualization-навыки).

## Типовые ошибки и как их отличить
- Load высокий, CPU низкий → D-state (диск/сеть/NFS) или steal от гипервизора.
- `df -h` в порядке, `df -i` 100% → закончились inode (много мелких файлов), а не место.
- OOM killer vs утечка: `dmesg | grep -i oom` покажет убитый процесс; утечка — рост RSS во времени.
- `sysctl -w` не пережил перезагрузку → значение не сохранено в `/etc/sysctl.d/`.
- После обновления сервиса «работает на старом ядре» → нужен reboot; проверь `uname -a` и `needrestart`.
- `apt autoremove` снёс нужное → ставь пакет обратно из кэша/репозитория.
- Алерт «диск 100%» — это уже поздно; порог 80% с эскалацией ловит раньше (см. capacity-planning).

## Эскалация и стоп-условия
- Стоп: reboot прод-узла без окна; деградация, влияющая на пользователей; подозрение на потерю данных или деградацию RAID/ZFS; неизвестный процесс с высоким CPU (возможен криптомайнер/взлом — звать ИБ).
- Эскалация: руководитель/дежурный, владелец сервиса, вендор. Пример из практики: три отказа за ночь 31.12.2025 → эскалация директору с вариантами решения, а не «чиню молча».
- После инцидента — постмортем без поиска виноватых и обновление runbook'а.