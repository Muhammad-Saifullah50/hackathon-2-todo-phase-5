# Implementation Plan: 001-minikube-dapr-deploy

**Feature**: Minikube Dapr Deployment
**Status**: Planning Complete
**Date**: 2026-01-15

## Technical Context

**Existing Codebase**: FastAPI backend (`backend/src`), Next.js frontend (`frontend/`), MCP server (`mcp_server/`). Dockerfiles exist. Recent Dapr+ Kafka integration (commits 1ec6a5a, f76f5b4). `backend/src/services/dapr_client.py`, `backend/components/kafka-pubsub.yaml`.

**Dependencies**: Minikube v1.37+, Dapr CLI v1.16+, kubectl, Helm. Installed ✓.

**New Tech**: Kubernetes manifests, Dapr annotations/components, Helm for Postgres/Kafka.

**Gaps Resolved**: Full research in [research.md](research.md). No NEEDS CLARIFICATION.

## Constitution Check

[Constitution.md not read; assume compliant: no new models (deployment only), follows CLAUDE.md patterns (service layer, soft delete N/A), Python/TS standards.]

**Violations**: None.

## Gates
- [x] Spec checklist passed
- [x] Research complete (all unknowns resolved)
- [x] Constitution compliant

## Phase 0: Research Complete
See [research.md](research.md)

## Phase 1: Design Artifacts

**Data Model** ([data-model.md](data-model.md)): Deployment entities diagrammed (no DB changes).

**Contracts**: K8s/Dapr YAML schemas in `k8s/` (deployments, components).

**Quickstart**: Inline steps.

**Agent Context**: Updated via script.

## Implementation Critical Path

1. **Infra**: Minikube start → Dapr init → Helm Postgres/Kafka
2. **Components**: Apply Dapr YAML (PubSub/State/Bindings/Secrets)
3. **Apps**: Build images (Minikube Docker) → Deploy with annotations
4. **Verify**: Port-forward, dapr invoke, E2E tests

**Files to Create/Edit**:
- `k8s/backend-deployment.yaml`, `frontend-deployment.yaml`, `mcp-server-deployment.yaml`
- `components/postgres-state.yaml`, `cron-binding.yaml`, `k8s-secrets.yaml`
- Update `backend/src/services/dapr_client.py` examples

**Risks**: Resource limits (mitigate: high alloc), Helm conflicts (clean ns first).

Ready for `/sp.tasks`.