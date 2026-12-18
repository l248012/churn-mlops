# Customer Churn Prediction — end-to-end MLOps

Individual (solo) course project by Muhammad Talha (24L-8012).

The project predicts whether a telecom customer will churn (IBM Telco Customer Churn dataset, Apache-2.0). Around
the model it builds a reproducible, automated, tested, deployed and monitored system:

data → Airflow → Kubeflow Pipelines → MLflow registry → release image → human approval → Kubernetes deploy and
rollback → Prometheus/Grafana monitoring → scheduled and drift-triggered retraining.

- **Code:** https://github.com/l248012/churn-mlops
- **DagsHub (DVC data versions, MLflow experiments and model registry):** https://dagshub.com/l248012/churn-mlops

## Architecture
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
  subgraph AWS["AWS ap-south-1 (stack aws/churn-stack.yaml)"]
    ECR[(ECR<br/>approved images)]
    EC2[EC2 t3.small + Docker<br/>churn API, SSM, no SSH]
    S3[(S3<br/>data + release records)]
    CW[CloudWatch logs, CPU alarm,<br/>5xx metric]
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
  HUM -->|deploy-aws workflow N digest<br/>same gate, OIDC role| DEP[GitHub Actions<br/>deploy-aws]
  GHCR -->|pull by digest| DEP
  DEP -->|push| ECR
  DEP -->|SSM run command| EC2
  ECR -->|pull by digest| EC2
  DEP -->|release record| S3
  EC2 -->|awslogs| CW
  API1 -->|/metrics| PROM
  PROM -->|drift / feedback F1| AF
```

## Training, approval and deployment workflow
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

| Step | Automated or manual |
|---|---|
| CI on push/PR (lint, Bandit, pip-audit, tests, image smoke test, Trivy) | automated |
| Weekly retraining, drift/feedback-triggered retraining | automated (Airflow) |
| Validation → features → training → evaluation → registration of passing candidates | automated (Kubeflow) |
| Release image build, scan, push, digest recorded on the model version | automated (started by Kubeflow) |
| Approval or rejection of a candidate | **manual** (`scripts/promote.py approve` / `reject`, reason required) |
| Deployment and rollback | **manual trigger**, automated checks (`scripts/deploy_release.sh` for Kubernetes, `deploy-aws` workflow for AWS) |

## Repository layout
| Path | Purpose |
|---|---|
| `src/churn/` | the single ML implementation: ingestion, validation, features, train/tune, evaluate, registry, predict, monitoring, orchestration helpers |
| `serving/` | Flask + Gunicorn API (`/health`, `/model-info`, `/predict`, `/feedback`, `/monitoring/drift`, `/metrics`) |
| `feature_store/feature_repo/` | Feast entity, source, feature view, feature service, `feature_store.yaml` |
| `pipelines/airflow/dags/` | `churn_training` (weekly, submits the Kubeflow run) and `churn_monitoring` (condition trigger) |
| `pipelines/kubeflow/` | Kubeflow pipeline definition and compiled YAML |
| `configs/params.yaml` | data source, features, split, tuning grid, quality gates, monitoring thresholds |
| `docker/`, `docker-compose.yml` | API, Kubeflow-component and Airflow images; local stack |
| `k8s/` | API Deployment and Service; NodePort for the Kubeflow API (used by Airflow) |
| `monitoring/` | Prometheus config and alert rules; Grafana datasource, dashboard and alert rules |
| `.github/workflows/` | `ci.yml` (quality gates), `build-model-image.yml` (release image for one model version), `deploy-aws.yml` (gated AWS deploy/rollback) |
| `aws/` | CloudFormation stack (ECR, S3, EC2, IAM, CloudWatch), budget, setup, on-instance deploy and cleanup scripts |
| `scripts/` | setup, image build, model fetch, promotion/deploy, simulation, smoke test |
| `tests/` | 63 pytest tests: unit, data, features, feature store, model + regression, API, integration, promotion gate |
| `examples/predict_request.json` | example API request |

## Model and results
- **Features:** 5 numeric (including engineered `avg_monthly_spend`, `num_services`) and 12 categorical
  service/contract attributes. Customer ID, label and demographic attributes are excluded from the model;
  demographics are used only for fairness checks.
- **Split:** 70/15/15 by a seeded hash of the customer ID. Preprocessing lives inside the scikit-learn Pipeline,
  so it is fitted on the training split only.
- **Tuning:** logistic regression and random forest grid (7 candidates), selected by validation ROC-AUC; every
  candidate is a nested MLflow run. Selected: random forest (200 trees, max depth 6), validation ROC-AUC 0.830.
- **Held-out test:** ROC-AUC **0.847**, F1 **0.627**, precision 0.524, recall 0.781.
- **Quality gates** (fixed before testing): ROC-AUC ≥ 0.75 and F1 ≥ 0.50. **Non-regression** against the
  deployed model on the same test rows: ROC-AUC drop ≤ 0.01 and F1 drop ≤ 0.02.
- **Registry statuses:** `candidate` (passed the automatic checks) → `approved` (human) → `deployed` (alias
  `champion`; the previous one keeps `previous_champion` for rollback), or `rejected`.

## Prerequisites
WSL2/Linux with Docker (Compose v2), minikube ≥ 1.39, kubectl 1.36, git, about 8 GB RAM.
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

# 3. Kubeflow Pipelines on a dedicated minikube profile
minikube start -p churn --driver=docker --cpus=4 --memory=4096 --kubernetes-version=v1.36.1 --keep-context
export PIPELINE_VERSION=2.18.1
kubectl --context=churn apply -k "github.com/kubeflow/pipelines/manifests/kustomize/cluster-scoped-resources?ref=$PIPELINE_VERSION"
kubectl --context=churn wait --for condition=established --timeout=120s crd/applications.app.k8s.io
kubectl --context=churn apply -k "github.com/kubeflow/pipelines/manifests/kustomize/env/platform-agnostic?ref=$PIPELINE_VERSION"
kubectl --context=churn -n kubeflow wait --for=condition=available deploy --all --timeout=1500s

# 4. configuration: cp .env.example .env and fill the values (names below), then
scripts/setup_dagshub.sh && scripts/setup_local.sh
scripts/build_ml_image.sh                 # component image -> minikube, recompiles the pipeline

# 5. local stack
docker compose up -d
# Airflow http://127.0.0.1:8081 (user admin, password in secrets/airflow_passwords.json)
# Grafana http://127.0.0.1:3000, Prometheus http://127.0.0.1:9090, API http://127.0.0.1:5001
docker compose exec airflow-scheduler airflow dags unpause churn_training
docker compose exec airflow-scheduler airflow dags trigger churn_training
```

## Configuration (names only; values live in the git-ignored `.env`)
| Name | Purpose |
|---|---|
| `DAGSHUB_USER`, `DAGSHUB_REPO`, `DAGSHUB_TOKEN` | DagsHub account; `scripts/setup_dagshub.sh` derives the MLflow and S3 values |
| `MLFLOW_TRACKING_URI`, `MLFLOW_TRACKING_USERNAME`, `MLFLOW_TRACKING_PASSWORD`, `MLFLOW_EXPERIMENT_NAME` | MLflow tracking and registry |
| `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `STAGING_S3_PREFIX` | S3-compatible storage used to hand validated data to Kubeflow |
| `KFP_HOST` | Kubeflow API address for Airflow (`http://<minikube-ip>:30888`, written by `scripts/setup_local.sh`) |
| `PROMETHEUS_URL` | metrics source for the retraining conditions |
| `GITHUB_REPOSITORY`, `GITHUB_DISPATCH_TOKEN` | Kubeflow starts the image build (fine-grained token: this repository, Actions only) |
| `API_KEY`, `API_IMAGE` | API key for `/predict` and `/feedback`; release image run by Compose |
| `DRIFT_PSI_THRESHOLD`, `DRIFT_MIN_SAMPLES`, `FEEDBACK_MIN_LABELS`, `FEEDBACK_DIR` | monitoring thresholds and feedback log |
| `POSTGRES_PASSWORD`, `AIRFLOW__API_AUTH__JWT_SECRET`, `AIRFLOW__CORE__FERNET_KEY`, `GRAFANA_ADMIN_PASSWORD` | generated by `scripts/setup_local.sh` |

GitHub Actions secrets: `MLFLOW_TRACKING_URI`, `MLFLOW_TRACKING_USERNAME`, `MLFLOW_TRACKING_PASSWORD` (used only
by `build-model-image.yml`). Secrets are never committed; `.env.example` contains names only.

## Call the API
```bash
set -a; . ./.env; set +a
curl -s 127.0.0.1:5001/health
curl -s 127.0.0.1:5001/model-info
curl -s -X POST 127.0.0.1:5001/predict -H "X-API-Key: $API_KEY" -H 'Content-Type: application/json' \
     -d @examples/predict_request.json
```
Response (real output, model v2):
```json
{"model_version":"2","predictions":[
  {"churn":true,"churn_probability":0.8779,"customer_id":"DEMO-001","prediction_id":"547652dc98ad420499920aa0c4ad55c9"},
  {"churn":false,"churn_probability":0.0285,"customer_id":"DEMO-002","prediction_id":"85e0db6b9d3c4e34827fee2c49fb6fa5"}]}
```
Errors: `401` missing or wrong API key, `400` body is not JSON, `422` invalid field values (the message names the
field), `413` more than 100 records or body over 256 KB. A ground-truth label is sent later with
`POST /feedback {"prediction_id": "...", "churn": 1}`.

## CI/CD
- **`ci.yml`** runs on every push and pull request. The `quality` job runs flake8, Bandit, pip-audit, pytest and
  pipeline compilation. Only if it passes, the `image` job builds the API image, smoke-tests the running
  container and scans it with Trivy (fixable HIGH/CRITICAL fails the run).
- **`build-model-image.yml`** is started by the Kubeflow pipeline for a newly registered candidate (or by hand).
  It re-runs the CI gates, downloads exactly that registry version, builds, smoke-tests and scans the image,
  pushes it to GHCR and records the image digest on the model version. Building never deploys.

## Release, approval, deploy and rollback
```bash
python scripts/promote.py show                                   # versions, statuses, digests, champion
python scripts/promote.py approve --version N --reason "why"     # human decision (needs a built image)
scripts/deploy_release.sh N sha256:<digest-recorded-for-N>       # gate -> rolling update -> mark deployed
scripts/deploy_release.sh M sha256:<digest-of-M>                 # rollback = deploy the previous version
```
`deploy_release.sh` refuses any version that is not approved/deployed or whose digest differs from the recorded
one. Kubernetes runs 2 replicas with readiness/liveness probes and a zero-downtime rolling update.

## AWS deployment
One CloudFormation stack (`aws/churn-stack.yaml`) in `ap-south-1`: ECR repository (immutable tags, scan on push),
S3 bucket (data snapshot and a release record per deploy), one `t3.small` EC2 instance running Docker (Amazon
Linux 2023, IMDSv2, encrypted disk, no SSH or key pair: managed through SSM), a security group that opens only
the API port to one IP, a CloudWatch log group (container logs), a CPU alarm and a 5xx metric from the logs.
IAM is least-privilege: the instance role can only pull from this ECR repo, write to this log group and read
the API key; the GitHub role (OIDC, no stored AWS keys) can only be assumed by jobs in the `aws-production`
environment and can only push to this repo, run commands on this instance and write release records.
```bash
aws/budget.sh <alert-email> 5        # 1. budget alert first (free)
aws/setup.sh ap-south-1 t3.small     # 2. stack + API key in SSM Parameter Store + data to S3 + GitHub variables
gh workflow run deploy-aws.yml -f model_version=N -f digest=sha256:<digest-recorded-for-N>   # 3. deploy
gh workflow run deploy-aws.yml -f model_version=M -f digest=sha256:<digest-of-M>             #    rollback
curl -H "X-API-Key: $API_KEY" -H 'Content-Type: application/json' \
  -d @examples/predict_request.json http://<public-ip>:8000/predict
aws/cleanup.sh ap-south-1            # 4. delete everything after the demo
```
`deploy-aws.yml` applies the same gate as Kubernetes (status approved/deployed and the exact recorded digest),
copies that GHCR image to ECR, runs `aws/remote_deploy.sh` on the instance through SSM (pull by digest, replace
the container, verify the served model version), then marks the version deployed and writes the release record.

## Monitoring and retraining
- The API exposes request count, errors, latency, model version, data-quality failures, per-feature PSI drift,
  feedback F1/ROC-AUC and CPU/memory at `/metrics`; Prometheus scrapes it and Grafana shows the dashboard.
- **Drift:** PSI per feature against the training baseline; drift when any PSI > 0.2 with ≥ 200 samples.
- **Alerts:** API down (1 min), error rate > 20 % on `/predict` (2 min window, for 1 min), p95 latency > 500 ms
  (5 min), input drift (1 min), feedback F1 < 0.45 with ≥ 100 labels (5 min).
- **Retraining:** weekly (`churn_training`), and `churn_monitoring` every 15 min triggers it on drift or low
  feedback F1. A 24 h cooldown and `max_active_runs=1` prevent trigger loops. Retraining never deploys: the
  candidate is compared with the deployed model and still needs human approval.
- Simulated traffic, drift, feedback and errors for demonstrations: `python scripts/simulate.py --help`.
  Drift, feedback and event timestamps are simulated because the dataset is a static snapshot.

## Security
Secrets only in git-ignored files, GitHub secrets and Kubernetes Secrets; API key checked in constant time; request
size and record limits; non-root, read-only containers; local services bound to 127.0.0.1; GitHub Actions pinned
to commit SHAs with minimal permissions; Bandit, pip-audit and Trivy in CI; logs never contain feature values.

## Cleanup
```bash
docker compose down            # add -v to also delete local volumes (Airflow DB, Grafana, Prometheus data)
minikube stop -p churn         # or: minikube delete -p churn
aws/cleanup.sh ap-south-1      # AWS: empties the bucket, deletes the API key parameter and the whole stack
```
