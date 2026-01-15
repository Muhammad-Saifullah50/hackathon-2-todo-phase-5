# Actionable Tasks: 001-minikube-dapr-deploy

**Feature**: Minikube Dapr Deployment
**Total Tasks**: 28
**MVP Scope**: Phase 3 (User Story 1) - Minikube + Full Dapr operational
**Dependencies**: Linear Phases 1-2 → Parallel US phases → Polish
**Parallel Opportunities**: [P] tasks in app deployments (backend/frontend/mcp independent)

## Phase 1: Setup (Initialization)
- [ ] T001 Create k8s/ directory for manifests in specs/001-minikube-dapr-deploy/k8s/
- [ ] T002 Create components/ directory for Dapr YAMLs in specs/001-minikube-dapr-deploy/components/
- [ ] T003 Update README.md with Minikube/Dapr quickstart section

## Phase 2: Foundational (Blocking Prerequisites)
- [ ] T004 Start Minikube cluster with high resources: minikube start --cpus=4 --memory=4096 --disk-size=50g
- [ ] T005 Set Minikube Docker env: eval $(minikube docker-env)
- [ ] T006 Install Postgres via Helm: helm install postgres bitnami/postgresql -n dapr-deps --set auth.postgresPassword=postgrespass --set primary.persistence.size=8Gi
- [ ] T007 Install Kafka via Helm: helm install kafka confluentinc/cp-helm-charts -n kafka --set cp-schema-registry.enabled=false --set cp-kafka-rest.enabled=false --set cp-kafka-connect.enabled=false
- [ ] T008 Init Dapr Kubernetes mode: dapr init -k --enable-mtls
- [ ] T009 Verify Dapr control plane: kubectl get pods -n dapr-system && dapr status -k

## Phase 3: User Story 1 - Deploy Minikube with Full Dapr (P1)
**Goal**: Cluster running with all Dapr building blocks available.
**Independent Test**: dapr components -k lists Pub/Sub/State/Bindings/Secrets healthy.

- [ ] T010 [US1] Create kubernetes-secrets.yaml component in specs/001-minikube-dapr-deploy/components/kubernetes-secrets.yaml
- [ ] T011 [US1] Create kafka-pubsub.yaml updating existing backend/components/kafka-pubsub.yaml for Minikube brokers
- [ ] T012 [US1] Create postgres-state.yaml component in specs/001-minikube-dapr-deploy/components/postgres-state.yaml
- [ ] T013 [US1] Create postgres-secret with connection string: kubectl create secret generic postgres-secret --from-literal=connection-string=\"host=postgres.dapr-deps.svc.cluster.local port=5432 user=postgres password=postgrespass dbname=postgres sslmode=disable\"
- [ ] T014 [US1] Create cron-binding.yaml component in specs/001-minikube-dapr-deploy/components/cron-binding.yaml
- [ ] T015 [US1] Apply all components: kubectl apply -f specs/001-minikube-dapr-deploy/components/
- [ ] T016 [US1] Verify components: dapr components -k

## Phase 4: User Story 2 - Deploy Application Services with Dapr Integration (P2)
**Goal**: App services running with Dapr sidecars injected.
**Independent Test**: kubectl get pods shows sidecars healthy; minikube dashboard confirms.

- [ ] T017 [P] [US2] Build backend image: docker build -f backend/Dockerfile -t fastapi-app:latest .
- [ ] T018 [P] [US2] Build frontend image: docker build -f frontend/Dockerfile -t nextjs-frontend:latest .
- [ ] T019 [P] [US2] Build mcp_server image: docker build -f mcp_server/Dockerfile -t mcp-server:latest .
- [ ] T020 [US2] Create backend-deployment.yaml in specs/001-minikube-dapr-deploy/k8s/backend-deployment.yaml with Dapr annotations
- [ ] T021 [US2] Create frontend-deployment.yaml in specs/001-minikube-dapr-deploy/k8s/frontend-deployment.yaml with Dapr annotations (app-port 3000)
- [ ] T022 [US2] Create mcp-server-deployment.yaml in specs/001-minikube-dapr-deploy/k8s/mcp-server-deployment.yaml with Dapr annotations
- [ ] T023 [US2] Apply app deployments: kubectl apply -f specs/001-minikube-dapr-deploy/k8s/
- [ ] T024 [US2] Verify sidecars: kubectl get pods -l app=fastapi -o yaml | grep dapr.io

## Phase 5: User Story 3 - Configure and Test Dapr Building Blocks (P3)
**Goal**: All Dapr features functional across services.
**Independent Test**: dapr invoke succeeds for pubsub/state/cron/service-invoke.

- [ ] T025 [US3] Extend backend/src/services/dapr_client.py with state save/retrieve, publish_event, invoke_method examples
- [ ] T026 [US3] Add /cron-binding endpoint to backend/src/api/main.py
- [ ] T027 [US3] Test Pub/Sub: dapr publish --pubsub-name kafka-pubsub --topic test --data "{\"msg\": \"hello\"}\" --app-id fastapi-app
- [ ] T028 [US3] Test full E2E: port-forward services, curl Swagger /docs, check logs for Dapr interactions

## Phase 6: Polish & Cross-Cutting
**Goal**: Production-ready local env, docs complete.
**Independent Test**: README quickstart works end-to-end.

- [ ] T029 Create quickstart.md with full commands sequence
- [ ] T030 Document cleanup/teardown: minikube delete, helm uninstall
- [ ] T031 Add verification script verify-dapr.sh with all health checks
- [ ] T032 Update CLAUDE.md with Minikube deployment section

## Dependencies
```
Phase1 → Phase2 → Phase3(US1) → Phase4(US2,US3 parallel after US1) → Phase6
```

## Parallel Execution Examples
**US2 Apps**: T017-T019 [P] (independent builds)
**US3 Tests**: Run after deployments; parallel invokes.

**Implementation Strategy**: MVP=US1 (Dapr ready). Increment US2 (apps), US3 (tests). Use ops-engineer agent per user request.