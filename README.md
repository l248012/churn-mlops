# Customer Churn Prediction — end-to-end MLOps

Individual (solo) course project by Muhammad Talha (24L-8012). Predicts whether a telecom customer will churn
(IBM Telco Customer Churn, Apache-2.0) and wraps the model in a reproducible, automated, tested, deployed and
monitored system.

> Status: work in progress. See [docs/ACCEPTANCE_CHECKLIST.md](docs/ACCEPTANCE_CHECKLIST.md) for what is
> verified, implemented, blocked or pending, with evidence and run IDs.

## What is where
| Path | Purpose |
|---|---|
| `src/churn/` | the single ML implementation: ingestion, validation, features, train/tune, evaluate, registry, predict, monitoring, orchestration helpers |
| `serving/` | Flask API (`/health`, `/model-info`, `/predict`, `/feedback`, `/monitoring/drift`, `/metrics`) |
| `feature_store/feature_repo/` | Feast entity, source, feature view, feature service, `feature_store.yaml` |
| `pipelines/kubeflow/` | KFP pipeline definition + compiled YAML |
| `pipelines/airflow/dags/` | `churn_training` (scheduled, submits KFP) and `churn_monitoring` (condition trigger) |
| `configs/params.yaml` | data, features, split, grid, quality gates, monitoring thresholds |
| `docker/` | API, KFP-component and Airflow images |
| `k8s/` | API Deployment/Service, KFP client RBAC |
| `monitoring/` | Prometheus config + alert rules, Grafana datasource/dashboard/alert rules |
| `.github/workflows/` | CI (lint, security scans, tests, image smoke test + Trivy) and release workflows |
| `scripts/` | setup, image build, model fetch, promotion, simulation, smoke test |
| `docs/` | [architecture](docs/ARCHITECTURE.md), [configuration](docs/CONFIGURATION.md), [deployment](docs/DEPLOYMENT.md), [monitoring](docs/MONITORING.md), [implementation log](docs/IMPLEMENTATION_LOG.md) |

## Prerequisites
WSL2/Linux with Docker (Compose v2), minikube ≥1.39, kubectl 1.36, git, ~8 GB RAM.
Python 3.12 via [uv](https://docs.astral.sh/uv/) (`uv python install 3.12`).

## Reproduce
```bash
git clone https://github.com/l248012/churn-mlops && cd churn-mlops
uv venv --python 3.12 .venv && uv pip sync requirements/dev.txt --python .venv/bin/python

# 1. data: DVC (needs DagsHub read access) or the pinned public source (checksum-verified)
.venv/bin/dvc pull || .venv/bin/python -c "import sys; sys.path.insert(0,'src'); \
  from churn.config import load_params as p; from churn.ingestion import download as d; \
  c=p()['data']; d(c['source_url'], c['raw_path'], c['sha256'])"

# 2. tests
.venv/bin/pytest -q

# 3. Kubeflow Pipelines on a dedicated minikube profile (k8s version tested by KFP 2.18.1)
minikube start -p churn --driver=docker --cpus=4 --memory=4096 --kubernetes-version=v1.36.1 --keep-context
export PIPELINE_VERSION=2.18.1
kubectl --context=churn apply -k "github.com/kubeflow/pipelines/manifests/kustomize/cluster-scoped-resources?ref=$PIPELINE_VERSION"
kubectl --context=churn wait --for condition=established --timeout=120s crd/applications.app.k8s.io
kubectl --context=churn apply -k "github.com/kubeflow/pipelines/manifests/kustomize/env/platform-agnostic?ref=$PIPELINE_VERSION"
kubectl --context=churn -n kubeflow wait --for=condition=available deploy --all --timeout=1500s

# 4. secrets + DagsHub wiring (fill DAGSHUB_* in .env first; see docs/CONFIGURATION.md)
scripts/setup_dagshub.sh && scripts/setup_local.sh
scripts/build_ml_image.sh                 # component image -> minikube, recompiles the pipeline

# 5. local stack (API needs an image with a model; see docs/DEPLOYMENT.md)
docker compose up -d
# Airflow http://127.0.0.1:8081 (admin / secrets/airflow_passwords.json), Grafana http://127.0.0.1:3000
docker compose exec airflow-scheduler airflow dags unpause churn_training
docker compose exec airflow-scheduler airflow dags trigger churn_training
```

## Call the API
```bash
set -a; . ./.env; set +a
curl -s 127.0.0.1:5001/health
curl -s -X POST 127.0.0.1:5001/predict -H "X-API-Key: $API_KEY" -H 'Content-Type: application/json' \
     -d @docs/examples/predict_request.json
```

## Cleanup
```bash
docker compose down            # add -v to also delete local volumes (Airflow DB, Grafana, Prometheus data)
minikube stop -p churn         # or: minikube delete -p churn
```
AWS cleanup: see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
