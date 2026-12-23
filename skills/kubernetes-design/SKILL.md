---
name: kubernetes-design
description: Проектирование и тестовые контуры Kubernetes: namespace/квоты/LimitRange, сетевые политики, многоконтурная схема. Применять при дизайне разграничения ресурсов и сети, подготовке манифестов для тестового кластера; НЕ для прод-эксплуатации.
owner: Михаил Губин
---

# Kubernetes: проектирование и тестовые контуры (не прод-эксплуатация)

## Когда применять
- Спроектировать раскладку namespace, квоты (ResourceQuota), LimitRange под команды и контуры.
- Настроить сетевые политики (default-deny + явные разрешения) в тестовом кластере.
- Подготовить манифесты и проверить их в тестовом контуре.
- Многоконтурная схема (test/preprod) на Kubernetes — дизайн и тест.

## Что это даёт (подтверждённый опыт)
- Paylater: Kubernetes — проектирование и тестовые контуры; в проде — Docker + Nginx Blue-Green (без завышения ожиданий).
- Инфраструктура — 46 ВМ, пять изолированных контуров (прод 20, PreProd 7, административный 8, тестовый 5, прочие 6) + DWH; изоляция контуров — обязательное требование.
- Уровень владения Kubernetes — средний: проектирование, манифесты, тестовые контуры. Не прод-эксплуатация.

## Границы компетенции
- Умею: проектировать namespace-модель, квоты, LimitRange, NetworkPolicy, multi-контурную схему; писать и применять манифесты в тестовом кластере.
- НЕ умею/не заявляю: прод-эксплуатация Kubernetes (обновление кластера, etcd-восстановление, прод-тюнинг CNI, прод-инциденты). В проде — Docker + Nginx Blue-Green.
- Требует проверки на месте: версия Kubernetes, CNI (поддерживает ли NetworkPolicy), storage class, наличие admission-политик.
- Если задача требует прод-Kubernetes — прямо сказать «вне подтверждённого опыта» и привлечь специалиста.

## Предусловия и доступы
- `kubectl` с kubeconfig тестового контура; права namespace-admin или cluster-admin в тестовом кластере.
- Проверить:
  ```bash
  powershell -NoProfile -Command "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL ops@bastion 'kubectl config current-context; kubectl version --client; kubectl get nodes -o wide'"
  ```
  Локально: `kubectl cluster-info`, `kubectl get pods -A`, `kubectl api-resources | grep networkpolicy`, `kubectl get storageclass`.
- Убедиться, что контекст — тестовый кластер, а не чужой/прод: `kubectl config current-context`.

## Порядок работ

### 1. Модель namespace
- По контурам/назначению: `prod`, `preprod`, `test`, `monitoring`, `ingress-nginx`, `dns`, `vault`, `ci`; для теста — `dev-<team>`/`qa`.
- Обязательные метки: `environment=prod|preprod|test`, `team`, `owner`, `criticality` — их используют NetworkPolicy и алёрты.

### 2. ResourceQuota (квота namespace)
```yaml
apiVersion: v1
kind: ResourceQuota
metadata:
  name: quota-apps
  namespace: preprod
spec:
  hard:
    requests.cpu: "16"
    requests.memory: 32Gi
    limits.cpu: "32"
    limits.memory: 64Gi
    pods: "50"
    services.loadbalancers: "0"
    persistentvolumeclaims: "10"
```
Важно: чтобы квота работала, у подов должны быть requests/limits — их задаёт LimitRange по умолчанию.

### 3. LimitRange (дефолты и потолки)
```yaml
apiVersion: v1
kind: LimitRange
metadata:
  name: limits-defaults
  namespace: preprod
spec:
  limits:
    - type: Container
      defaultRequest:
        cpu: 100m
        memory: 128Mi
      default:
        cpu: 500m
        memory: 512Mi
      max:
        cpu: "4"
        memory: 8Gi
```

### 4. Сетевые политики: default deny
```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: default-deny-ingress
  namespace: preprod
spec:
  podSelector: {}
  policyTypes: ["Ingress"]
```
Разрешить DNS (egress) и трафик от ingress-контроллера:
```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: allow-dns-egress
  namespace: preprod
spec:
  podSelector: {}
  policyTypes: ["Egress"]
  egress:
    - to:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: kube-system
      ports:
        - protocol: UDP
          port: 53
        - protocol: TCP
          port: 53
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: allow-from-ingress
  namespace: preprod
spec:
  podSelector: {}
  policyTypes: ["Ingress"]
  ingress:
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: ingress-nginx
      ports:
        - protocol: TCP
          port: 8080
```
Метка `kubernetes.io/metadata.name` ставится apiserver'ом на namespace автоматически с Kubernetes 1.21.
Применение: `kubectl apply -f 00-namespace.yaml -f 10-quota.yaml -f 20-netpol.yaml`.

### 5. Многоконтурная схема
- Изоляция по контуре: отдельные сети, отдельные ServiceAccount, разные пути Vault, разные БД; для тестовых — отдельный тестовый кластер (или namespace с жёсткими квотами).
- Ресурсы: requests — по факту, limits > requests; CPU-limit не занижать (throttling), для latency-чувствительных — не ставить жёсткий CPU limit.
- QoS: Guaranteed для критичных (requests = limits), Burstable для остальных.
- Дизайн фиксировать в репозитории (манифесты), не руками.

### 6. Диагностика тестового контура
```bash
kubectl get ns
kubectl -n preprod get quota,limitrange
kubectl -n preprod describe quota quota-apps
kubectl -n preprod get networkpolicy
kubectl auth can-i --list -n preprod
kubectl run nettest --rm -it --image=nicolaka/netshoot -n preprod -- \
  sh -c 'curl -m 3 http://svc:8080/health || echo BLOCKED'
```
Проверка CNI: `kubectl get pods -n kube-system -o wide | grep -Ei 'calico|cilium|flannel|weave'` — Flannel NetworkPolicy не реализует.

### 7. Что НЕ делать в тестовом контуре
- Не менять cluster-wide ресурсы (CNI, ClusterRole, приоритеты), не трогать kube-system.
- Не применять манифесты в прод — только в тестовый контекст; перед `apply` смотреть `kubectl config current-context`.

## Проверка результата
- `kubectl -n preprod describe quota` — Used/Hard в пределах квоты.
- Под без resources получает дефолты: `kubectl run t --image=nginx -n preprod` → `kubectl get pod t -o yaml | grep -A4 resources`.
- `kubectl -n preprod get netpol` — политики на месте; netshoot-проверка: разрешённое — 200, запрещённое — BLOCKED.
- `kubectl get all -n preprod` — поды Running, сервисы Endpoints не пустые.

## Откат
- `kubectl delete -f <файл>`; `kubectl delete netpol default-deny-ingress -n preprod`; снять квоту: `kubectl delete quota quota-apps -n preprod`; удалить LimitRange.
- Изменения — только в тестовом контуре; прод — не этот навык.

## Типовые ошибки и как их отличить
- «Quota blocks pod creation»: нет LimitRange → поды без resources отклоняются или не учитываются; смотреть `describe quota`.
- NetworkPolicy ничего не блокирует → CNI без поддержки NetworkPolicy (Flannel). Проверить CNI.
- После default-deny egress пропал DNS → нужен явный allow DNS (UDP/TCP 53).
- `namespaceSelector` по имени не срабатывает на старых кластерах (< 1.21) → используйте явные метки.
- Запретили egress и отрезали трафик к БД/внешним API — политику надо проработать целиком.
- CPU limit вызвал throttling → смотреть `kubectl top pod` и throttling-метрики, поднять limit/убрать.
- `kubectl apply` в чужой/прод namespace → проверять `current-context` перед каждой командой.

## Эскалация и стоп-условия
- Стоп: любые действия в prod-кластере (не в рамках навыка); изменение CNI/class-wide настроек; потеря доступа к kubeconfig; подозрение на выход за границы тестового контура.
- Эскалация: владелец кластера/платформенная команда; для прод-Kubernetes — профильный специалист (не имитировать).