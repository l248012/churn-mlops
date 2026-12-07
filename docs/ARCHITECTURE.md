# Architecture

One reusable Python package (`src/churn`) holds all ML logic. Airflow, Kubeflow components, the Flask API,
CI and tests call into it, so there is exactly one implementation of validation, features, training,
evaluation and prediction.

## System diagram
PNG versions: [docs/diagrams/](diagrams/).

```mermaid
flowchart LR
  subgraph Source
    GH[(IBM Telco CSV<br/>pinned commit, Apache-2.0)]
  end
  subgraph Versioning
    GIT[GitHub repo<br/>code, configs, pipeline defs]
    DVC[DVC → DagsHub storage<br/>raw data versions]
    MLF[MLflow on DagsHub<br/>runs + model registry]
  end
  subgraph Local["Local machine (WSL2)"]
    subgraph Compose["Docker Compose"]
      AF[Airflow 3.4<br/>scheduler, api-server,<br/>dag-processor + Postgres]
      API1[Flask/Gunicorn API]
      PROM[Prometheus] --> GRAF[Grafana<br/>dashboard + alerts]
    end
    subgraph MK["minikube profile 'churn' (k8s 1.36)"]
      NP[[NodePort 30888<br/>KFP API, minikube network only]]
      KFP[KFP 2.18 standalone<br/>Argo, MySQL, SeaweedFS]
      PODS[component pods<br/>churn-ml image]
      K8SAPI[churn-api Deployment<br/>2+ replicas + Service]
    end
  end
  subgraph AWS["AWS (cloud target, docs/DEPLOYMENT.md)"]
    ECR[(ECR)]
    EC2[EC2 + Docker<br/>churn API]
    S3[(S3)]
    CW[CloudWatch logs/metrics]
  end
  GH -->|ingest + checksum| AF
  AF -->|validated snapshot / md5| PODS
  AF -->|kfp.Client, no token| NP --> KFP --> PODS
  PODS -->|Feast offline/online| PODS
  PODS -->|params, metrics, plots,<br/>bundle, register candidate| MLF
  PODS -->|workflow_dispatch| GHA[GitHub Actions<br/>build-model-image]
  GHA -->|build, smoke test, Trivy,<br/>push, record digest| GHCR[(GHCR<br/>release images)]
  HUM[Human reviewer<br/>promote.py approve] -->|status=approved| MLF
  HUM -->|deploy_release.sh N digest<br/>gate: status + digest| K8SAPI
  GHCR -->|pull by digest| K8SAPI
  GHCR -->|pull by digest| API1
  GHA -.->|same gated image| ECR
  ECR -.-> EC2
  EC2 -.-> CW
  API1 -->|/metrics| PROM
  PROM -->|drift / feedback F1| AF
```

## Training and promotion workflow

```mermaid
sequenceDiagram
  autonumber
  participant S as Schedule / churn_monitoring
  participant A as Airflow churn_training
  participant K as KFP pipeline (pods)
  participant M as MLflow registry
  participant G as GitHub Actions
  participant H as Human reviewer
  participant D as deploy_release.sh (Kubernetes)
  S->>A: weekly schedule, or drift / low feedback F1 (24 h cooldown)
  A->>A: ingest (pinned URL, sha256) → validate (schema, ranges, nulls, uniqueness)
  A->>K: submit run (data_uri, md5) via kfp.Client at http://<minikube-ip>:30888
  K->>K: A prepare: Feast apply → point-in-time retrieval → materialize → online check → split
  K->>K: B train: grid on train, select on validation (one MLflow run per candidate)
  K->>K: C evaluate: held-out test, gates, champion on SAME test split, fairness, plots
  alt gates and non-regression pass
    K->>M: D register version, status=candidate
    K->>G: dispatch build-model-image(version)
    G->>G: re-run CI gates, fetch bundle, build, smoke test, Trivy
    G->>M: record image digest on the version
    H->>M: promote.py approve (reason recorded)
    H->>D: deploy_release.sh version digest
    D->>M: check status approved and digest matches (else refuse)
    D->>D: pull image by digest, rolling update, verify /model-info
    D->>M: status=deployed, alias champion (old → previous_champion)
  else fail
    K->>M: run tagged rejected with reason, champion untouched
    K-->>A: pipeline FAILED or no registration
  end
  A->>A: wait for terminal state (fail DAG if KFP failed) → record outcome
```

## Responsibilities
| Concern | Where | Why there |
|---|---|---|
| Scheduling, ingestion, validation, retraining triggers | Airflow | time/condition based orchestration, retries, run history |
| ML graph (features → train → evaluate → register → build) | Kubeflow Pipelines | containerised steps on Kubernetes with artifact lineage between pods |
| Features, point-in-time correctness, online lookup | Feast (file offline store, SQLite online store) | one definition of features for training and online retrieval |
| Experiments, registry, statuses | MLflow on DagsHub | lineage of params/metrics/artifacts, versioned models with tags/aliases |
| Data versions | DVC (DagsHub remote) | large files outside Git, recoverable by commit |
| Serving | Flask + Gunicorn, model baked into image | immutable image per approved model; rollback = previous digest |
| Orchestrated serving demo | minikube Deployment/Service | probes, replicas, self-healing, rolling updates |
| Cloud serving | EC2 + ECR + CloudWatch (procedure: docs/DEPLOYMENT.md) | smallest practical AWS footprint |

## Key design decisions
- **Python 3.12 everywhere** (local, KFP pods, API, Airflow) so serialized models load identically.
- **Seeded hash split on `customer_id`** (simulated copies `SIM-<id>` hash their source id): deterministic and stable when new rows are appended, so the
  champion and a candidate can be compared on the same held-out customers without leakage.
- **Airflow → KFP through a NodePort** (`k8s/kfp-api-nodeport.yaml`, `http://<minikube-ip>:30888`): a plain
  `kfp.Client(host=KFP_HOST)`, no token. Chosen for simplicity over an authenticated Kubernetes-API proxy that was
  used earlier. Only containers on minikube's Docker network (Airflow) can reach it; it is not reachable from the
  LAN (or even from the WSL shell). Trade-off: any local container on that network could submit runs.
- **Airflow task venv**: KFP SDK needs `kubernetes<31`, Airflow 3.4 pins 36; tasks use `@task.external_python`.
- **Approval** is a registry status set by a human (`scripts/promote.py approve`), checked by the deploy workflow
  together with the image digest recorded at build time.
- **Training-serving consistency**: `churn.features.engineer()` populates Feast and runs in the API; learned
  transforms (scaling, one-hot) are inside the serialized sklearn Pipeline. Tests compare offline vs online values.

## Feature catalogue (Feast feature service `churn_model_v1`)
Entity `customer` (join key `customer_id`, string). Owner: data/ML engineering (the student). Source: the
validated IBM snapshot (+ optional simulated batch), written to `data/customer_features.parquet` by
`churn.feature_store.write_offline_source()`. Freshness: TTL 90 days; event timestamps are constructed.

| Feature | Type | Transformation |
|---|---|---|
| `tenure` | Int64 | raw (months) |
| `monthly_charges`, `total_charges` | Float64 | raw; blank `TotalCharges` (tenure 0) → 0 |
| `avg_monthly_spend` | Float64 | `total_charges / max(tenure, 1)` |
| `num_services` | Int64 | count of subscribed services (+1 for any internet service) |
| `contract`, `internet_service`, `payment_method`, `paperless_billing`, `phone_service`, `multiple_lines`, `online_security`, `online_backup`, `device_protection`, `tech_support`, `streaming_tv`, `streaming_movies` | String | raw categories |

Not features: `customer_id`, the label, and the demographic columns (`gender`, `senior_citizen`, `partner`,
`dependents`, used only for fairness slices).

**Storage choice.** Development: file (Parquet) offline store + SQLite online store, no extra services. Production
would use a managed offline store (e.g. S3/Parquet with a warehouse) and a networked online store (e.g. Redis or
DynamoDB) so several API replicas share it. **Online retrieval at inference** is demonstrated (materialize → online
query, checked against offline values) but not used by `/predict`: the API receives the customer's current
attributes in the request, and the same `engineer()` code builds the features, so there is no extra lookup and no
training-serving skew.

## Development vs production configuration
| | Development | Release |
|---|---|---|
| Model in image | `scripts/fetch_model.py --from-dir` → `model_version=dev-local` | exact registry version (`--version N --require-status candidate,approved`) |
| Image | local tag | `ghcr.io/l248012/churn-api@sha256:…` recorded on the model version |
| Settings | `.env` (git-ignored) | GitHub secrets / k8s Secrets; same image, only environment differs |
The release image was built and smoke-tested on GitHub's runners (a different machine) and then run unchanged in
Compose and Kubernetes locally.
