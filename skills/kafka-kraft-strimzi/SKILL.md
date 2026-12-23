---
name: kafka-kraft-strimzi
description: Production Apache Kafka на KRaft через Strimzi: репликация 3, без ZooKeeper, эксплуатация и диагностика. Применять при развёртывании/обслуживании Kafka в Kubernetes, проверке ISR и кворума контроллеров, разборе under-replicated партиций и лага потребителей.
owner: Михаил Губин
---

# Apache Kafka на KRaft через Strimzi: эксплуатация и диагностика

## Когда применять
- Развернуть или обслуживать production-кластер Kafka на KRaft (Strimzi) в Kubernetes.
- Диагностика: under-replicated partitions, ISR, кворум контроллеров KRaft, consumer lag, диск брокеров.
- Изменение топиков, масштабирование, rolling update, капасити-алёрты.

## Что это даёт (подтверждённый опыт)
- Развернул production-кластер Apache Kafka на KRaft (Strimzi) с фактором репликации 3: без ZooKeeper, репликация на уровне топиков (Спарго Технологии, SRE-инженер).
- Результат: продовый кластер на KRaft с репликацией 3 — без отдельного ZooKeeper-контура.
- Отвечал за надёжность 15 бизнес-критичных сервисов: SLO/SLI, приоритизация по метрикам, инциденты.

## Границы компетенции
- Strimzi/KRaft в продакшене — подтверждённый опыт (развёртывание и эксплуатация).
- Глубокий тюнинг Kafka (JVM, page cache, ОС) — базовый уровень; специфику проверять по документации и на стенде.
- Цифры пропускной способности не заявлены — не выдумывать.
- Версии Strimzi/Kafka и apiVersion CRD — проверять на месте: `kubectl api-resources | grep -iE 'kafka|nodepool'`. KafkaNodePool — в Strimzi 0.42+; в новых версиях `apiVersion: kafka.strimzi.io/v1` (ранее `v1beta2`).

## Предусловия и доступы
- `kubectl` с доступом в namespace Kafka и правами на CRD `kafka.strimzi.io`.
- Проверить:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL ops@bastion 'kubectl get kafka -A; kubectl get pods -n kafka -o wide; kubectl get kafkanodepools -A'"
  ```
- StorageClass с поддержкой PVC; ≥ 3 узла/зоны для распределения реплик (анти-аффинити Strimzi); версия Strimzi: `kubectl get deploy strimzi-cluster-operator -n strimzi-system -o jsonpath='{.spec.template.spec.containers[0].image}'`.
- Перед изменениями: проверить `UnderReplicatedPartitions = 0` и кворум контроллеров.

## Порядок работ

### 1. Архитектура KRaft
- Контроллеры + брокеры без ZooKeeper. Варианты: combined (controller+broker на одних узлах) или раздельные pool'ы.
- Репликация: `default.replication.factor: 3`, `min.insync.replicas: 2`, `offsets.topic.replication.factor: 3`, `transaction.state.log.replication.factor: 3`, `transaction.state.log.min.isr: 2`.
- Контроллеров — 3 (кворум ≥ 2 из 3).

### 2. Проверить кластер
```bash
kubectl get kafka my-cluster -n kafka -o wide
kubectl get kafka my-cluster -n kafka -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}'   # True
kubectl describe kafka my-cluster -n kafka | tail -30
kubectl get kafkanodepools -n kafka
kubectl get pods -n kafka -l strimzi.io/cluster=my-cluster -o wide
```

### 3. Пример CR (KRaft, node pools)
```yaml
apiVersion: kafka.strimzi.io/v1     # проверить версию: v1 или v1beta2 под вашу Strimzi
kind: KafkaNodePool
metadata:
  name: controller
  namespace: kafka
  labels: { strimzi.io/cluster: my-cluster }
spec:
  replicas: 3
  roles: [controller]
  storage:
    type: jbod
    volumes:
      - id: 0
        type: persistent-claim
        size: 20Gi
        deleteClaim: false
---
apiVersion: kafka.strimzi.io/v1
kind: KafkaNodePool
metadata:
  name: broker
  namespace: kafka
  labels: { strimzi.io/cluster: my-cluster }
spec:
  replicas: 3
  roles: [broker]
  storage:
    type: jbod
    volumes:
      - id: 0
        type: persistent-claim
        size: 100Gi
        deleteClaim: false
---
apiVersion: kafka.strimzi.io/v1
kind: Kafka
metadata:
  name: my-cluster
  namespace: kafka
spec:
  kafka:
    version: 3.8.0             # проверить поддерживаемую версию вашей Strimzi
    listeners:
      - name: plain
        port: 9092
        type: internal
        tls: false
      - name: tls
        port: 9093
        type: internal
        tls: true
    config:
      default.replication.factor: 3
      min.insync.replicas: 2
      offsets.topic.replication.factor: 3
      transaction.state.log.replication.factor: 3
      transaction.state.log.min.isr: 2
  entityOperator:
    topicOperator: {}
    userOperator: {}
```
При использовании KafkaNodePool storage задаётся в pool'е, в Kafka CR `spec.kafka.storage` не указывается.

### 4. Топики
```yaml
apiVersion: kafka.strimzi.io/v1
kind: KafkaTopic
metadata:
  name: payments-events
  namespace: kafka
  labels: { strimzi.io/cluster: my-cluster }
spec:
  partitions: 12
  replicas: 3
  config:
    min.insync.replicas: 2
    retention.ms: 604800000
```
CLI внутри пода брокера (скрипты в `/opt/kafka/bin/`):
```bash
kubectl exec -n kafka my-cluster-broker-0 -- /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 --describe --topic payments-events
```

### 5. Диагностика
```bash
# under-replicated и недоступные партиции
kubectl exec -n kafka my-cluster-broker-0 -- /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 --describe --under-replicated-partitions
kubectl exec -n kafka my-cluster-broker-0 -- /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 --describe --unavailable-partitions
# кворум контроллеров KRaft
kubectl exec -n kafka my-cluster-broker-0 -- /opt/kafka/bin/kafka-metadata-quorum.sh \
  --bootstrap-server localhost:9092 describe --status
# лаг потребителей
kubectl exec -n kafka my-cluster-broker-0 -- /opt/kafka/bin/kafka-consumer-groups.sh \
  --bootstrap-server localhost:9092 --describe --group <group>
# логи и события
kubectl logs -n kafka my-cluster-broker-0 -c kafka --tail=100
kubectl get events -n kafka --sort-by=.lastTimestamp | tail -20
kubectl get pvc -n kafka
kubectl exec -n kafka my-cluster-broker-0 -- df -h /var/lib/kafka/data
```

### 6. Операции
- Масштабирование брокеров: увеличить `replicas` в KafkaNodePool; перераспределение партиций — `kafka-reassign-partitions.sh` или Cruise Control (в Strimzi — `spec.cruiseControl`).
- Rolling restart: `kubectl annotate kafka my-cluster -n kafka strimzi.io/manual-rolling-update="true" --overwrite` (проверить, что поды пересоздаются по одному).
- Перезапуск пода: `kubectl delete pod my-cluster-broker-0 -n kafka` (оператор поднимет; делать по одному, при healthy-кластере).
- Расширение диска: зависит от StorageClass (`allowVolumeExpansion`) и версии Strimzi — проверять; предусмотреть ретеншн и движение данных.
- Обновление Kafka/Strimzi: через оператор, rolling update; контролировать under-replicated = 0 на каждом шаге.

### 7. Метрики и алерты
- Kafka Exporter + JMX Prometheus (Strimzi): `kafka.server:type=ReplicaManager,name=UnderReplicatedPartitions`, `kafka.controller:type=KafkaController,name=OfflinePartitionsCount`, `ActiveControllerCount`, consumer lag.
- Диск брокеров — алерт 80% (см. capacity-planning); по симптомам: рост latency/produce-ошибок у потребителей.

## Проверка результата
- `kubectl get kafka my-cluster -n kafka -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}'` → `True`.
- `kafka-metadata-quorum.sh ... describe --status` → кворум (3 voters), leader выбран.
- `--describe --under-replicated-partitions` — пусто; `--describe --topic <t>`: ReplicationFactor 3, Isr 3.
- Smoke: `kafka-console-producer.sh` / `kafka-console-consumer.sh` — сообщение дошло.

## Откат
- Изменение CR (топик/конфиг): `kubectl apply -f` с предыдущим YAML.
- Уменьшить число partitions нельзя (только увеличивать); удаление топика = потеря данных — только с подтверждением.
- Scaling down брокеров: сначала перераспределить партиции вне выводимого брокера (reassignment), убедиться RF ≥ 3, потом уменьшать pool.
- Rolling update версии Kafka: вернуть прежний `spec.kafka.version`/image и повторить rolling update.
- Проблемы с оператором: проверить версию и откатить deployment оператора (по регламенту).

## Типовые ошибки и как их отличить
- Растёт UnderReplicatedPartitions → брокер/диск/сеть: `describe --under-replicated-partitions`, логи брокера, `df` на PVC.
- `NOT_ENOUGH_REPLICAS` при produce → ISR < min.insync.replicas (брокер выпал). При RF=3 не ставить min.insync.replicas=3 — недоступность одной реплики остановит запись.
- Нет кворума контроллеров (`kafka-metadata-quorum.sh` без лидера) → метаданные не обновляются, выборы лидера партиций не идут.
- PVC Pending → StorageClass/квоты: `kubectl describe pvc`.
- Pod Pending → анти-аффинити, нехватка ресурсов узла, PVC.
- Диск полный → ретеншн/расширение; алерт 80%.
- Топик создали без `default.replication.factor` → RF=1; проверять `--describe`.
- Топик с acks=all, но без `min.insync.replicas` → «подтверждено» не значит «надёжно».

## Эскалация и стоп-условия
- Стоп: OfflinePartitions > 0; потеря кворума контроллеров; 2 из 3 брокеров недоступны (риск потери данных); деградация прод-потока.
- Эскалация: руководитель/SRE-команда, владелец Kafka; вендор — если Kafka managed.
- После инцидента — постмортем и алерт/runbook в репозиторий.