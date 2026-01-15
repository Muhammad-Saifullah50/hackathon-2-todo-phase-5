# Minikube Dapr Deployment Research

## Decisions & Research Summary

**Minikube Setup**: High resources (4CPU/4GB/50GB disk) to handle Kafka/Postgres. `minikube start --cpus=4 --memory=4096 --disk-size=50g`. Use Minikube Docker env for building images.

**Rationale**: Prevents OOM/resource exhaustion (common pitfall). Project has heavy deps (Kafka, Postgres).

**Alternatives**: Kind (Docker-based K8s) – lighter but less Minikube-specific Dapr guides; k3d – similar issues.

**Dapr Init**: `dapr init -k --enable-mtls`. Verifies control plane (operator, sidecar-injector).

**Postgres (State)**: Bitnami Helm chart in `dapr-deps` ns. Secret for connection string.

**Rationale**: Matches project Postgres (Neon/SQLModel); Dapr state.postgresql v1 supports it.

**Kafka (Pub/Sub)**: Confluent Helm (single broker for dev). Update existing `backend/components/kafka-pubsub.yaml`.

**Rationale**: Builds on recent commits (1ec6a5a Dapr+ Kafka). Brokers: `kafka-cp-kafka.kafka.svc.cluster.local:9092`.

**Cron Binding**: `bindings.cron` v1 with schedule `@every 15m` (input direction).

**Secrets**: `secretstores.kubernetes` v1 (native K8s secrets).

**Service Invocation**: Built-in (no component YAML); annotations + SDK.

**App Deployment**: Annotations `dapr.io/enabled: "true"`, `dapr.io/app-id`, `dapr.io/app-port: "8080"`. Extend `backend/src/services/dapr_client.py` with DaprClient examples.

**Pitfalls**: Port conflicts (8080), persistence (PVCs), mTLS verification (`dapr status -k`).

**Verification**: `dapr invoke`, port-forward, logs (`-c daprd`), dashboard.

Sources: Dapr docs (Minikube/Kafka/Postgres/Python SDK), Context7 /dapr/docs.

All spec clarifications resolved (none needed).