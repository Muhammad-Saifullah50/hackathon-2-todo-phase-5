# Data Model: Minikube Dapr Deployment

No new DB entities (deployment infra only).

## Key Entities

```
DeploymentManifest (YAML)
├── app: backend | frontend | mcp_server
├── image: <minikube-built>
├── annotations: dapr.io/*
└── ports: 8080

DaprComponent (YAML)
├── pubsub.kafka: brokers=kafka:9092
├── state.postgresql: connStr=secret
├── bindings.cron: schedule=@every 15m
├── secretstores.kubernetes
└── serviceinvocation: built-in

Dependencies
├── Postgres (Helm): ns=dapr-deps
├── Kafka (Helm): ns=kafka
└── MinikubeCluster: driver=docker, resources=4c/4g
```

Validation: Namespaced, secrets ref, v1 APIs.