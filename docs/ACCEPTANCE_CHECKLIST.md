# Acceptance checklist (mapped to the rubric)

Status legend: **verified** = executed with evidence recorded; **implemented** = code/config exists, not yet
demonstrated end-to-end; **blocked** = waiting on an external dependency; **pending** = not started.
Evidence paths are relative to the repo; run ids are real identifiers from executions.
Last updated: 2026-12-06.

| # | Rubric area (marks) | Item | Status | Evidence |
|---|---|---|---|---|
| 1 | Modular ML (6) | Ingestion with pinned source + checksum | verified | `src/churn/ingestion.py`; git blob SHA and sha256 match (IMPLEMENTATION_LOG §2) |
| 1 | | Schema/data-quality validation (batch + request) | verified | `src/churn/validation.py`; `tests/test_data.py` |
| 1 | | Features/preprocessing (fit on train only) | verified | `src/churn/features.py`; `tests/test_features.py` |
| 1 | | Train + small grid tune on validation; test held out | verified | `src/churn/train.py`, `steps.py`; local run: RF val AUC 0.8297, test AUC 0.8473 / F1 0.627 |
| 1 | | Serialization/loading, shared prediction | verified | `src/churn/predict.py`; `tests/test_model.py` |
| 1 | | Monitoring code (PSI drift, feedback metrics) | verified | `src/churn/monitoring.py`; `tests/test_model.py::test_drift_detection` |
| 2 | Git/DVC/DagsHub (9) | GitHub repo, meaningful commits | verified | https://github.com/l248012/churn-mlops (private) |
| 2 | | Feature branch + PR | verified | PR #1 `feat/dvc-kfp-pipeline` → main, CI on PR |
| 2 | | DVC tracking | verified | `data/raw/telco_churn.csv.dvc` (md5 3b0bfab2…) |
| 2 | | DVC remote on DagsHub | verified | remote `origin` (s3://dvc @ dagshub.com/l248012/churn-mlops.s3); push, then pull into empty cache → raw sha256 matches the pin |
| 2 | | Code+data version recovery in separate worktree | verified | `docs/evidence/2026-12-06_dvc_version_recovery.txt` (batch v1 `4de3d14` recovered from remote into isolated cache, md5 match) |
| 2 | | `.dvc` merge-conflict handling | verified | `docs/evidence/2026-12-06_dvc_merge_conflict.txt` (conflict reproduced, resolved with `--theirs` + `dvc checkout`, merge `c71d5dd` on local demo branches) |
| 3 | MLflow (9) | Multiple experiments, params, metrics, plots, duration, Git SHA, data md5, feature version | implemented | verified against a local SQLite store; DagsHub pending |
| 3 | | Registry statuses candidate/approved/rejected/deployed + champion alias | partly verified on DagsHub | v1 registered as `candidate` by KFP; tags, aliases, load via alias verified by probe; approve/reject/deployed pending the release image |
| 3 | | Model selection rationale | pending | REPORT.md |
| 4 | Feast (6) | Entity, source, feature view, feature service, yaml | verified | `feature_store/feature_repo/` |
| 4 | | Historical retrieval for training | verified | `steps.prepare`; KFP run 2b5eafa8 prepare-features pod |
| 4 | | Materialize + online query, consistency | verified | `tests/test_feature_store.py`; 0 mismatches in KFP run |
| 4 | | Tests: keys, timestamps, TTL/staleness, nulls, schema | verified | `tests/test_feature_store.py` |
| 5 | Airflow/KFP (12) | KFP standalone runtime on local k8s | verified | KFP 2.18.1 on minikube profile `churn` (k8s 1.36.1) |
| 5 | | Actual component pods + artifact chaining | verified | KFP run `2b5eafa8-6cc8-42c8-82ac-100deb31600e` (A–C succeeded) |
| 5 | | Conditional registration/build step | registration verified; build dispatch pending | KFP run `43ea2063…`: register → v1 candidate; dispatch got 404 (workflow not on `main` yet; merged as `68e9ec7`), 3 attempts = retry policy works |
| 5 | | Airflow → KFP via least-privilege authenticated path | verified | `k8s/kfp-client-rbac.yaml`; proxy call from Airflow container |
| 5 | | Scheduled DAG, retries, logging | implemented | `pipelines/airflow/dags/churn_training.py` |
| 5 | | Single trigger runs full workflow | pending re-run | `e2e-dagshub-1`: ingest → validate → KFP A–D succeeded on DagsHub; failed only at build dispatch (fixed by merge) |
| 5 | | KFP failure propagates to Airflow | verified | DAG run `manual-failure-path-3` → KFP `bd0eb827-f0c8-4e59-9004-7c9599859e81` |
| 5 | | Scheduled execution | implemented | `scheduled__2026-12-06T00:00:00+00:00` was created by the scheduler (failed on a since-fixed bug) |
| 5 | | KFP task-level retry | verified | root cause: bundled Argo default `OnError`; with `policy=OnFailure` run `bedd12ff…` made 3 attempts |
| 6 | Tests/CI/CD/scanning (12) | Unit/data/model/API/integration/regression/feature tests | verified | 51 passed locally (`pytest`) |
| 6 | | GitHub Actions lint/bandit/pip-audit/pytest/compile/image smoke/Trivy | verified | PR #1 run `47628810574` (quality ✓, image ✓) |
| 6 | | Failed gate blocks later stages | verified | run `47628112921`: pip-audit failed → image job skipped; run `47628436735`: tests failed → image skipped |
| 7 | Docker/Flask/BentoML (10) | Flask endpoints, validation, auth, metrics | verified | `serving/app.py`; `tests/test_api.py`; Compose curl checks |
| 7 | | Gunicorn production image, Compose | verified | `docker/Dockerfile.api`, `docker-compose.yml` (dev-local model) |
| 7 | | Image built from a registry version | blocked on GitHub secrets | `build-model-image.yml` on `main`; needs MLFLOW_* repo secrets (user action) |
| 7 | | BentoML | pending (deferred to final stage) | |
| 8 | AWS (12) | Budget, S3, ECR, EC2, IAM, CloudWatch, live prediction | blocked | no AWS account yet |
| 9 | Kubernetes (6) | Deployment/Service, probes, 2 replicas, load balancing, scale 2→3→2, pod deletion → replacement, crashed container → restart | verified (dev-local image) | `docs/evidence/2026-12-06_k8s_demo.txt`; rolling update to the approved image pending |
| 10 | Monitoring/retraining (6) | Prometheus metrics + Grafana dashboard/alert rules | implemented | `monitoring/`; targets up, rules loaded |
| 10 | | Fired alert (simulated drift) | verified (dev-local model) | Prometheus `ChurnInputDrift` firing, Grafana rule Alerting: `docs/evidence/2026-12-06_*alerts_drift.json`; repeat with approved model pending |
| 10 | | Scheduled + condition-triggered retraining, comparison, reject, promote, rollback | implemented / pending | `churn_monitoring` DAG; demos pending |
| 11 | Security/ethics (2) | Secrets handling, least privilege, safe logs, licensing, fairness, risks | in progress | `.gitignore`, `.env.example`, RBAC, API key; report pending |
| 12 | Docs/demo (10) | README, diagrams, report, contribution statement | pending | |
