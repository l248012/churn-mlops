# Acceptance checklist (mapped to the rubric)

Status legend: **verified** = executed with evidence recorded; **implemented** = code/config exists, not yet
demonstrated end-to-end; **design documented** = procedure and configuration documented; **pending** = not started.
Evidence paths are relative to the repo; run ids are real identifiers from executions.
Last updated: 2026-12-07 (submission).

| # | Rubric area (marks) | Item | Status | Evidence |
|---|---|---|---|---|
| 1 | Modular ML (6) | Ingestion with pinned source + checksum | verified | `src/churn/ingestion.py`; git blob SHA and sha256 match (IMPLEMENTATION_LOG §2) |
| 1 | | Schema/data-quality validation (batch + request) | verified | `src/churn/validation.py`; `tests/test_data.py` |
| 1 | | Features/preprocessing (fit on train only) | verified | `src/churn/features.py`; `tests/test_features.py` |
| 1 | | Train + small grid tune on validation; test held out | verified | `src/churn/train.py`, `steps.py`; local run: RF val AUC 0.8297, test AUC 0.8473 / F1 0.627 |
| 1 | | Serialization/loading, shared prediction | verified | `src/churn/predict.py`; `tests/test_model.py` |
| 1 | | Monitoring code (PSI drift, feedback metrics) | verified | `src/churn/monitoring.py`; `tests/test_model.py::test_drift_detection` |
| 2 | Git/DVC/DagsHub (9) | GitHub repo, meaningful commits | verified | https://github.com/l248012/churn-mlops (public) |
| 2 | | Feature branch + PR | verified | PRs #1–#5 merged after green CI (e.g. #1 `68e9ec7`, #2 `b998baa`, #3 `7e8baa4`, #4 `c79f29a`) |
| 2 | | DVC tracking | verified | `data/raw/telco_churn.csv.dvc` (md5 3b0bfab2…) |
| 2 | | DVC remote on DagsHub | verified | remote `origin` (s3://dvc @ dagshub.com/l248012/churn-mlops.s3); push, then pull into empty cache → raw sha256 matches the pin |
| 2 | | Code+data version recovery in separate worktree | verified | `docs/evidence/2026-12-06_dvc_version_recovery.txt` (batch v1 `4de3d14` recovered from remote into isolated cache, md5 match) |
| 2 | | `.dvc` merge-conflict handling | verified | `docs/evidence/2026-12-06_dvc_merge_conflict.txt` (conflict reproduced, resolved with `--theirs` + `dvc checkout`, merge `c71d5dd` on local demo branches) |
| 3 | MLflow (9) | Multiple runs, params, metrics, plots, duration, Git SHA, data md5 (+ retraining batch md5/URI), feature version | verified on DagsHub | runs `ac9250b6…`, `50641de0…`, `16f3cd48…`, `324f8959…`, `5a4f16ee…` (nested trial runs per grid point) |
| 3 | | Registry statuses candidate/approved/rejected/deployed + champion/previous_champion aliases | verified on DagsHub | v1 approved→deployed→previous, v2 deployed CHAMPION, v3/v4 rejected with reasons: `docs/evidence/2026-12-06_release_gate_and_promotion.txt` |
| 3 | | Model comparison and selection rationale | verified | 7 trials in MLflow run `50641de0…`; REPORT.md §3 |
| 3 | | Evaluation consistency and leakage check | verified | `docs/evidence/2026-12-06_auc_difference_and_leakage.txt`; leakage in simulated batch fixed (`b2a2cc1`) and re-verified (KFP `b7b2652b…`) |
| 4 | Feast (6) | Entity, source, feature view, feature service, yaml | verified | `feature_store/feature_repo/` |
| 4 | | Historical retrieval for training | verified | `steps.prepare`; KFP run 2b5eafa8 prepare-features pod |
| 4 | | Materialize + online query, consistency | verified | `tests/test_feature_store.py`; 0 mismatches in KFP run |
| 4 | | Tests: keys, timestamps, TTL/staleness, nulls, schema | verified | `tests/test_feature_store.py` |
| 5 | Airflow/KFP (12) | KFP standalone runtime on local k8s | verified | KFP 2.18.1 on minikube profile `churn` (k8s 1.36.1) |
| 5 | | Actual component pods + artifact chaining | verified | KFP run `2b5eafa8-6cc8-42c8-82ac-100deb31600e` (A–C succeeded) |
| 5 | | Conditional registration/build step | verified | KFP `36d22164-c4ce-4454-b241-3002a30f74bc`: register v2 → dispatch → build run `47663299624`; rejected path KFP `7b02569d…` skipped both |
| 5 | | Airflow → KFP connection (simplified: NodePort, local network only) | verified | `k8s/kfp-api-nodeport.yaml`; DAG `simplified-kfp-access-1` → KFP `edf10f65…` SUCCEEDED (earlier authenticated proxy: `k8s/kfp-client-rbac.yaml`, removed) |
| 5 | | Scheduled DAG, retries, logging | verified | Airflow task retries configured; KFP retries observed on run `43ea2063…` (3 attempts) |
| 5 | | Single trigger runs full workflow | verified | DAG `e2e-dagshub-2` → KFP `36d22164…` (all 5 steps) → MLflow run `50641de0…` → v2 candidate → GHCR image `sha256:437cd2e1…` recorded on v2 |
| 5 | | KFP failure propagates to Airflow | verified | DAG run `manual-failure-path-3` → KFP `bd0eb827-f0c8-4e59-9004-7c9599859e81` |
| 5 | | Scheduled execution | verified | scheduler-created `scheduled__2026-12-06T00:00:00+00:00` (first attempt failed on a since-fixed bug; cleared and re-executed) → KFP `8bbb8101…` → v4 |
| 5 | | KFP task-level retry | verified | root cause: bundled Argo default `OnError`; with `policy=OnFailure` run `bedd12ff…` made 3 attempts |
| 6 | Tests/CI/CD/scanning (12) | Unit/data/model/API/integration/regression/feature/promotion-gate/leakage tests | verified | 63 tests (`pytest`), CI on every push/PR |
| 6 | | GitHub Actions lint/bandit/pip-audit/pytest/compile/image smoke/Trivy | verified | PR #1 run `47628810574` (quality ✓, image ✓) |
| 6 | | Failed gate blocks later stages | verified | run `47628112921`: pip-audit failed → image job skipped; run `47628436735`: tests failed → image skipped |
| 7 | Docker/Flask/BentoML (10) | Flask endpoints, validation, auth, metrics | verified | `serving/app.py`; `tests/test_api.py`; Compose curl checks |
| 7 | | Gunicorn production image, Compose | verified | Compose API serves approved v2 (`churn-api@sha256:437cd2e1…`) |
| 7 | | Release image built from the exact registry version (smoke + Trivy), digest recorded | verified | build runs `47662864996` (v1), `47663299624` (v2, dispatched by KFP), `47667014857` (v3), `47667527343` (v4) |
| 7 | | BentoML | pending (deferred to final stage) | |
| 8 | AWS (12) | Budget, S3, ECR, EC2, IAM, CloudWatch, live prediction | design documented | `docs/DEPLOYMENT.md` (budget alert, IAM/OIDC, ECR, EC2 + SSM, CloudWatch, deploy/rollback by digest, cleanup) |
| 9 | Kubernetes (6) | Deployment/Service, probes, 2 replicas, load balancing, scale 2→3→2, pod deletion → replacement, crashed container → restart | verified (approved v2) | `docs/evidence/2026-12-06_k8s_demo_approved_v2.txt` (earlier dev-local run: `..._k8s_demo.txt`) |
| 9 | | Zero-downtime rolling update and rollback | verified | 240/240 in-cluster requests OK in both directions after the preStop fix (steps 11–13 in the release evidence) |
| 10 | Monitoring/retraining (6) | Prometheus metrics + Grafana dashboard/alert rules | verified | targets up; alerts below; screenshots `docs/evidence/screenshots/` |
| 10 | | Fired alerts on approved model | verified | Prometheus `ChurnInputDrift` + `ChurnApiHighErrorRate` firing; Grafana both rules Alerting: `docs/evidence/2026-12-06_*_v2.json`; error-rate alert firing again on 2026-12-07: `docs/evidence/screenshots/2026-12-07_prometheus_alert_firing.png`, `..._grafana_alert_rules.png` |
| 10 | | Condition-triggered retraining | verified | `churn_monitoring` run 15:22 (drift=1) → `churn_training` (reason=condition, DVC-tracked simulated batch) → KFP `97bfdb18…` → v3 (beat champion on the same test split: ROC-AUC 0.830 vs 0.812) |
| 10 | | Loop protection | verified | monitoring run 15:37: drift still 1 → `trigger=False (cooldown active)` |
| 10 | | Rejected candidate keeps champion | verified | automatic: corrupted-label batch → KFP `7b02569d…` rejected (ROC-AUC 0.748 < 0.75), not registered; human: v3, v4 rejected; champion v2 still serving |
| 10 | | Approval, deploy, rollback; gate bypass refused | verified | unapproved, rejected, mismatched and forged digests refused; v1→v2 promote, rollback to v1, re-promote v2: `docs/evidence/2026-12-06_release_gate_and_promotion.txt` |
| 11 | Security/ethics (2) | Secrets handling, least privilege, safe logs, input limits, licensing, scanning | verified (local) | REPORT.md §8 (implemented measures and limitations) |
| 11 | | Fairness, explainability, ≥3 risks | verified | REPORT.md §3, §7, §9 (subgroup recall/F1, feature importances, 5 risks) |
| 12 | Docs/demo (10) | README, diagrams, report, contribution statement | done | README, REPORT.md, docs/ARCHITECTURE.md (system + sequence diagrams, also as PNG in `docs/diagrams/`), screenshots; live demo/viva at assessment |
