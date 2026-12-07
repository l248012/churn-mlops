# Submission index — Customer Churn Prediction MLOps project

**Student:** Muhammad Talha (24L-8012) · individual (solo) submission
**Repository:** https://github.com/l248012/churn-mlops
**DagsHub (DVC remote + MLflow tracking/registry):** https://dagshub.com/l248012/churn-mlops

How each item in the submission and demonstration notes (requirements §11) and the deliverables list (§7) is covered:

| Requirement | Where |
|---|---|
| Repository URL | above; history of feature branches and merged pull requests #1–#5 |
| Final technical report | [REPORT.md](REPORT.md) (also `REPORT.pdf` in the submission archive, with diagrams and screenshots as appendices) |
| Architecture diagram and workflow diagram | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); PNG: [docs/diagrams/](docs/diagrams/) |
| Evidence of pipeline / test / deployment execution | [docs/ACCEPTANCE_CHECKLIST.md](docs/ACCEPTANCE_CHECKLIST.md) (rubric item → run ids and files), [docs/evidence/](docs/evidence/), [docs/evidence/screenshots/](docs/evidence/screenshots/), [docs/IMPLEMENTATION_LOG.md](docs/IMPLEMENTATION_LOG.md), GitHub Actions runs in the repository |
| Setup / reproduction instructions | [README.md](README.md) → *Reproduce* |
| Required environment variables (names only) | [.env.example](.env.example), [docs/CONFIGURATION.md](docs/CONFIGURATION.md) |
| Cleanup instructions | [README.md](README.md) → *Cleanup*; AWS: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) → *AWS deployment procedure* |
| Example API requests and responses | [README.md](README.md) → *Call the API*; [docs/examples/predict_request.json](docs/examples/predict_request.json); `scripts/smoke_test.sh` |
| Model evaluation results | [REPORT.md](REPORT.md) §3–§4, §7 (tuning table, held-out test metrics, gates, champion comparison, fairness) |
| Monitoring evidence, alert threshold, retraining plan | [docs/MONITORING.md](docs/MONITORING.md), Grafana/Prometheus screenshots, `docs/evidence/*alerts*.json`, REPORT.md §6 |
| Promotion, approval and rollback | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), `docs/evidence/2026-12-06_release_gate_and_promotion.txt` |
| CI/CD workflow files and execution evidence | [.github/workflows/](.github/workflows/); successful and failed gate runs listed in REPORT.md §5 |
| Kubernetes manifests and scaling demonstration | [k8s/](k8s/), `docs/evidence/2026-12-06_k8s_demo_approved_v2.txt` |
| Security, risks, fairness | REPORT.md §7–§9 |
| Individual contribution statement | REPORT.md §11 |

## Main code locations
`src/churn/` (ML implementation), `serving/` (Flask API), `feature_store/feature_repo/` (Feast),
`pipelines/airflow/dags/` (Airflow), `pipelines/kubeflow/` (Kubeflow pipeline + compiled YAML), `docker/`,
`docker-compose.yml`, `k8s/`, `monitoring/`, `tests/`, `configs/params.yaml`, `requirements/`.
