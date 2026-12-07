# Implementation log

Actual decisions, commands, results and blockers, in order. Nothing here is projected or simulated
unless explicitly labelled.

## 1. Environment (inspected 2026-12-06)
- WSL2 Ubuntu 22.04, 20 cores, 7.6 GiB RAM, 2 GiB swap, Docker 29.10.1 / Compose 5.8.1,
  minikube 1.39.0, kubectl 1.36.1, Helm 3.22.1, gh 2.106.0 (authenticated, scopes repo+workflow).
- Previous `btc-mlops` Compose containers and its `minikube` profile were already stopped; nothing of
  that project was modified. The churn work uses a separate minikube profile `churn` and `--context=churn`.
- System Python 3.10.12 reached end-of-life in Oct 2026 and Feast 0.68, Airflow 3.x, scikit-learn ≥1.9 and
  pandas 3 require Python ≥3.11. **Decision:** Python 3.12.16 everywhere (local venv via `uv` 0.13.10 installed
  user-locally from the official Astral installer; Docker base `python:3.12.16-slim-trixie` pinned by digest;
  Airflow image `apache/airflow:3.4.0-python3.12` also ships 3.12.16). One Python version means pickled /
  skops models move between training pods, CI and serving without version skew.

## 2. Dataset
- IBM Telco Customer Churn from `IBM/telco-customer-churn-on-icp4d` (license **Apache-2.0**, repository archived),
  pinned to commit `d5371f5d83a446ad5673cbcca3b814b926491f8a`.
- Verified: git blob SHA of the download = `3de7a612d1609f25f21a455bda77948729369002` (matches GitHub),
  sha256 `16320c9c…e3055e91` (pinned in `configs/params.yaml`), DVC md5 `3b0bfab28a8101b4e4fdd08025a5c235`.
- Schema: 7,043 rows × 21 columns, unique `customerID`, churn 26.5 %. 11 blank `TotalCharges`, all with
  tenure 0 → set to 0.0 (nothing billed yet; not an imputation).
- Static snapshot: event timestamps are **constructed** (`2026-12-01T00:00:00Z` features, +1 day labels).
  Demographics (`gender`, `senior_citizen`, `partner`, `dependents`) excluded from model features and used only
  for subgroup reporting.

## 3. Dependencies
- Resolved with `uv pip compile --exclude-newer 2026-11-20` (≥2-week-old releases) into lock files
  `requirements/{dev,ml,serve,airflow-tasks}.txt`; the smaller sets are compiled with `-c dev.txt` so versions
  are identical everywhere. Key pins: scikit-learn 1.9.1, pandas 2.3.3, numpy 2.5.5, MLflow 3.18.0,
  Feast 0.68.0, DVC 3.67.1, KFP SDK 2.18.1, Flask 3.1.3, Gunicorn 26.2.0.
- Problem found: without version floors the resolver silently chose **MLflow 1.27.0** (MLflow 3.18 caps
  gunicorn <27 and the resolver preferred gunicorn 27). Fixed with floors `mlflow>=3.17`, `feast>=0.68`.
- Problem found: KFP SDK 2.18.1 requires `kubernetes<31`; Airflow 3.4.0 constraints pin `kubernetes==36.0.3`
  (and pandas 3.1.0). **Decision:** do not force them together. Airflow keeps its official constraints; DAG task
  code runs with `@task.external_python` in `/opt/churn-venv` built from `requirements/airflow-tasks.txt`.
- MLflow 3.18 serializes sklearn models with skops and rejected the RandomForest `Tree` type; we keep skops and
  allow-list exactly `sklearn.tree._tree.Tree`.

## 4. Core ML (local verification, throwaway SQLite MLflow store — not the project registry)
- Step A (prepare): Feast apply + point-in-time retrieval 7,043/7,043 rows, 0 offline/online mismatches on a
  25-customer sample. Seeded hash split (stable across dataset versions so a model never sees a later
  version's test customers): train 4,902 (churn 26.5 %), validation 1,040 (26.3 %), test 1,101 (27.0 %).
- Quality gates (ROC-AUC ≥ 0.75, F1 ≥ 0.50) and non-regression rule (ROC-AUC drop ≤ 0.01, F1 drop ≤ 0.02 vs
  champion on the same test split) were committed in `5892187` **before** the first held-out evaluation.
- Grid of 7 candidates; best by validation ROC-AUC: RandomForest (max_depth=6, min_samples_leaf=1, n_estimators=200),
  val ROC-AUC 0.8297. Held-out test: ROC-AUC 0.8473, F1 0.627, precision 0.524,
  recall 0.781 → gates passed. Registration as v1 (status `candidate`), alias, exact bundle download and
  champion comparison on identical test data all worked.
- Fairness slice (test, threshold 0.5): recall 0.70–0.82 across gender, senior, partner, dependents; lowest for
  customers with partners (0.71) or dependents (0.70). To be discussed in REPORT.md.

## 5. Tests
- `pytest`: 51 passed (data, features, Feast offline/online/TTL, model, regression vs
  `tests/reference_metrics.json`, registry round-trip, API, orchestration/trigger logic). Flake8 clean.

## 6. Kubeflow Pipelines runtime
- KFP's own CI for 2.18.1 runs Kubernetes **v1.36.1**, so the profile uses that (not minikube's 1.37 default):
  `minikube start -p churn --driver=docker --cpus=4 --memory=4096 --kubernetes-version=v1.36.1 --keep-context`.
- Installed standalone `cluster-scoped-resources` + `env/platform-agnostic` (MySQL + SeaweedFS) at 2.18.1;
  all 14 deployments available after ~10 min; node container uses ~2.5 GiB of 4 GiB.
- Component image `churn-ml:<git-sha>` (`docker/Dockerfile.ml`) loaded with `minikube image load`;
  components use `install_kfp_package=False` (no pip install at pod start).
- **Run `2b5eafa8-6cc8-42c8-82ac-100deb31600e`** (smoke, no MLflow secret yet): prepare-features, train-model,
  evaluate-model pods succeeded with artifacts passed through SeaweedFS; condition `quality-gate-passed`
  evaluated true; register-model failed with the intended explicit error
  `no MLflow run id: MLFLOW_TRACKING_URI is not set in secret churn-pipeline-env`.
- Open issue: register-model had `maxRetryCount: 2` in the compiled spec and `retry-max-count: 2` in Argo, the
  controller logged "Backoff for 30 seconds", but no second attempt ran. Not yet explained; re-test planned.

## 7. Airflow ↔ KFP access (no public KFP endpoint)
- `k8s/kfp-client-rbac.yaml`: ServiceAccount `airflow-kfp-client` may only `get`/`create` on the
  `ml-pipeline` service proxy (verified with `kubectl auth can-i`: delete=no, other services=no, pods=no).
- Airflow containers join minikube's docker network `churn` and call
  `https://<node-ip>:8443/api/v1/namespaces/kubeflow/services/ml-pipeline:http/proxy` with a 30-day token and the
  cluster CA (written to git-ignored `secrets/` by `scripts/setup_local.sh`). Verified from WSL and from inside
  the Airflow scheduler container; an invalid token returns HTTP 401.

## 8. Local Compose stack
- `docker compose up -d`: postgres, airflow-{init,apiserver,scheduler,dag-processor}, api, prometheus, grafana
  (host ports bound to 127.0.0.1: API 5001, Airflow 8081, Prometheus 9090, Grafana 3000).
- Fix: airflow-init needed `user: "0:0"` to chown the named data volume (official Airflow Compose pattern).
- Measured memory: Airflow ~730 MiB total, API 183 MiB, Grafana 310 MiB (limit raised to 512 MiB),
  Prometheus 79 MiB, Postgres 66 MiB; minikube 2.4 GiB. ~3.1 GiB still available.
- API checks (dev-local image built from the locally trained bundle, labelled `dev-local`):
  `/health` 200; `/predict` without key 401; valid request 200 with probabilities and version; invalid 422
  with per-field details. Prometheus target `churn-api` up, 5 alert rules loaded; Grafana dashboard and 2 alert
  rules provisioned.

## 9. Airflow → KFP integration runs
- Unpausing `churn_training` created a genuine scheduled run `scheduled__2026-12-06T00:00:00+00:00`
  (catchup=False). It and `manual-failure-path-1/2` failed because of three defects found and fixed:
  1. `validate` imported `churn.steps` (training stack) inside the light task venv → `ModuleNotFoundError: joblib`.
     Fix: `load_dataset`/`md5_of` moved to `churn.ingestion`.
  2. `ImmatureSignatureError: The token is not yet valid (iat)` from the Airflow API server; WSL kernel log shows
     `Time jumped backwards` (clock resync). Fix: `AIRFLOW__API_AUTH__JWT_LEEWAY=60`.
  3. `ValueError: The key 'run_id' in args is a part of kwargs and therefore reserved` → parameter renamed `kfp_run_id`.
- **`manual-failure-path-3`** (intended failure path, MLflow not yet configured): ingest ✓, validate ✓
  (7,043 rows, churn 0.2654), submit ✓ → KFP run `bd0eb827-f0c8-4e59-9004-7c9599859e81`; that run failed at
  register-model; `wait_for_kfp` raised `RuntimeError: KFP run bd0eb827-… finished with state FAILED`;
  `record_outcome` = upstream_failed; DAG run = failed. Failure propagation from KFP to Airflow verified.

## 10. KFP retry root cause (resolved)
- Minimal reproduction: always-failing component with `set_retry(2)` → run `a832fa2f-8ecb-4451-8785-6751272b8879`
  made 1 attempt. The Argo v4.1.6 controller logged `policy=OnError onFailed=false`.
- KFP SDK docs for `set_retry(policy=…)`: default `None` uses the deployment's Argo config, and "KFP's bundled
  manifests set 'OnError'" — this retries pod/infrastructure errors only, not a container exiting non-zero.
- With `policy="OnFailure"`: run `bedd12ff-d022-493f-8262-bd9b65e85697` made 3 attempts (1 + 2 retries) with
  exponential backoff. Pipeline updated accordingly.

## 11. CI
- First PR run `47628112921` **failed the dependency gate** (pip-audit: 33 advisories in dev tooling — filelock
  4.2.12, semver 3.1.2, diskcache 5.6.3); the image job was skipped. Fixed by upgrading only filelock→4.3.2 and
  semver→3.2.0 (security fixes newer than the 2-week age rule; runtime locks unchanged). diskcache (via DVC, no
  fixed release, needs write access to the local cache dir) is ignored for `dev.txt` only.
- Second run `47628436735` failed tests: `ModuleNotFoundError: serving` because CI runs `pytest` (not
  `python -m pytest`); fixed with `pythonpath = src .`.
- Third run `47628810574` (PR #1): quality ✓ and image ✓ (sample-model image built, smoke test passed, Trivy 0
  fixable HIGH/CRITICAL).

## 12. Monitoring verification (dev-local model, simulated traffic)
- `scripts/simulate.py traffic --n 250 --feedback 0.5` → max PSI 0.025, no drift.
  `--n 400 --drift` → max PSI 0.549, drifted: avg_monthly_spend, contract, monthly_charges, tenure; feedback
  F1 0.593 / ROC-AUC 0.809 on 319 simulated labels.
- Alerts fired: Prometheus `ChurnInputDrift` (activeAt 08:38:03Z) and Grafana "Churn input drift detected"
  Alerting (08:39:10Z). Evidence: `docs/evidence/2026-12-06_*`.
- Finding: `ChurnApiHighLatency` went pending — p95 /predict 675 ms vs p50 40 ms because PSI was recomputed inside
  `/predict`. Fix: drift gauges are now refreshed in the `/metrics` handler (each scrape), off the request path.

## 13. Kubernetes inference (minikube `churn`, namespace churn-serving, dev-local image)
- `scripts/k8s_deploy.sh <image>`: loads image, applies Deployment/Service, API key Secret, rolling update.
- Service spread 12 in-cluster requests 6/6 across the 2 replicas; scaled 2→3→2; deleted pod replaced;
  SIGQUIT to gunicorn (PID 1) → container exited and kubelet restarted it (restartCount 1, Ready again).
- Lesson: `SIGKILL` to PID 1 from inside its own PID namespace is ignored by the kernel, so the first crash
  attempt never restarted the container; gunicorn handles SIGQUIT, which ends the process.
- Limitations: single-node cluster (no node-failure tolerance); ClusterIP Service only (port-forward for host
  access pins to one pod); no HPA (manual scaling is what the rubric requires).

## 14. DagsHub integration (2026-12-06)
- Credentials checked without printing values (DagsHub API 200 for user and repo; GitHub token 200 for the repo).
  `.env`, `.dvc/config.local` and `secrets/` are git-ignored; no tracked file matches env/secret/token/credential.
- DVC: `scripts/setup_dagshub.sh` → remote `origin`; `dvc push`; deleted the local cache and workspace file;
  `dvc pull` restored the raw CSV with the pinned sha256.
- **MLflow 3 vs DagsHub**: `log_model` works (returns `models:/m-…`), but `register_model("runs:/<id>/model")`
  fails with "Unable to find a logged_model with artifact_path model". Registering the logged-model URI works,
  as do version tags, aliases and `load_model("models:/<name>@champion")`. `registry.log_bundle` now stores
  the URI as run tag `logged_model_uri` and `register()` uses it; `run_id` is also stored as a version tag.
- First end-to-end run `e2e-dagshub-1` → KFP `43ea2063-4b9e-48cf-874c-10c3290651d6`: prepare, train
  (MLflow run `ac9250b6…`, val ROC-AUC 0.8297), evaluate (test ROC-AUC 0.8473, F1 0.627, gates pass, no
  champion yet), register → **churn-classifier v1 = candidate**. Image-build dispatch: HTTP 404 three times
  (GitHub dispatches only workflows present on the default branch) → DAG failed correctly. PR #1 merged
  (`68e9ec7`) so the workflow exists on `main`.
- Registry fetch: `fetch_model.py --version 1 --require-status candidate,approved` OK; `--require-status approved`
  refused ("has status 'candidate'").

## 15. DVC recovery and conflict
- Simulated labelled batch tracked as v1 (`4de3d14`, 1500 rows) and v2 (`44cdaeb`, 3000 rows).
- Recovery in `.worktrees/recover-v1` with an isolated empty cache: first attempt failed because plain
  `dvc push` uploads only the checked-out version; `dvc push --all-commits` fixed it; v1 recovered with matching
  md5. Evidence: `docs/evidence/2026-12-06_dvc_version_recovery.txt`.
- Conflict: two local demo branches changed the batch; `git merge` conflicted in the `.dvc` file; resolved by
  choosing B (`git checkout --theirs` + `dvc checkout`, verified md5). Evidence: `..._dvc_merge_conflict.txt`.

## 16. Release gate
- `promote.py check|deployed` share `deploy_gate()`: refuses status ≠ approved/deployed and any digest different
  from the one the build workflow recorded (tests: `tests/test_promotion_gate.py`, 10 cases).
- Limitation: anyone with write access to the DagsHub registry could set the `status` tag directly; the gate
  relies on registry access control (single maintainer) plus the audit tags `approved_by`/`approved_at`.

## 17. Full workflow on DagsHub (2026-12-06, after GitHub secrets + read:packages)
- Config check without values: repo secrets MLFLOW_TRACKING_{URI,USERNAME,PASSWORD} exist; gh token has
  `read:packages`.
- **End-to-end, one trigger**: DAG `e2e-dagshub-2` → KFP `36d22164-c4ce-4454-b241-3002a30f74bc` (prepare,
  train, evaluate, register, request-image-build all SUCCEEDED) → MLflow run `50641de0…` → **v2 candidate**
  (test ROC-AUC 0.8473, F1 0.627) → build run `47663299624` (CI ✓, smoke ✓, Trivy ✓) →
  `ghcr.io/l248012/churn-api@sha256:437cd2e1…` recorded on v2. v1 built manually (run `47662864996`).
- **Gate (live, DagsHub registry)**: unapproved v1 + own digest → refused; approved v1 + v2's digest → refused;
  forged digest → refused; approve without reason → refused; rejected v3 + own digest → refused; approve a
  rejected version → refused. Evidence: `docs/evidence/2026-12-06_release_gate_and_promotion.txt`.
- **Approve/deploy/rollback** (approve commands run by the assistant at the student's instruction; registry
  records the OS user): v1 deployed → v2 approved+deployed (champion v2, previous v1) → rollback to v1 →
  re-promote v2. `/model-info` from the pods verified the served version each time.
- **Finding — downtime during rollout**: a 120 s in-cluster probe saw 1–2 failed requests per rollout. Causes:
  (a) `k8s_deploy.sh` applied the manifest (image `churn-api:local`) and then `set image` → two rollouts per
  deploy; (b) terminating pods stayed in Service endpoints while gunicorn exited. Fixes: render the image into
  one `apply`; `preStop: sleep 5` + `terminationGracePeriodSeconds: 30`. After the fix: 240/240 OK on rollback
  and on a re-promotion (the one run with 2 failures was terminating pods created before the fix).
- Kubernetes demo repeated on approved v2 (`docs/evidence/2026-12-06_k8s_demo_approved_v2.txt`): Service split
  12/8 over 2 pods, scale 2→3→2, deleted pod replaced, SIGQUIT'd container restarted.
- **Monitoring on v2** (Compose API on the same digest): baseline PSI 0.066 → drifted PSI 0.553 (4 features);
  feedback F1 0.478 on 329 simulated labels; 80+150 malformed requests → `ChurnApiHighErrorRate` and
  `ChurnInputDrift` firing in Prometheus, both Grafana rules Alerting (`docs/evidence/2026-12-06_*_v2.json`).
  The latency alert did not fire (PSI now computed on scrape).
- **Drift-triggered retraining**: `churn_monitoring` 15:22 `drift=1.0 … -> trigger=True` → `churn_training`
  (reason=condition, extra batch `s3://churn-mlops/feedback/simulated_batch_44cdaeb.csv` = DVC batch v2) →
  KFP `97bfdb18-445f-4e0a-8273-c237f43c03ca`, 10,043 rows → v3; on the same test split v3 ROC-AUC 0.830 /
  F1 0.608 vs champion v2 0.812 / 0.562 → passed non-regression; build `47667014857`. Next monitoring run
  15:37: `trigger=False (cooldown active)`.
- Finding: run `16f3cd48` recorded only the base data md5. Fix: provenance now logs `extra_data_md5` and
  `extra_data_uri` (component image `churn-ml:278b12905323`); verified on run `43321376…`.
- **Scheduled retraining**: scheduler-created `scheduled__2026-12-06T00:00:00+00:00` (cleared, re-executed)
  → KFP `8bbb8101-a65f-4e86-99af-c680e9f275e3` → v4 (identical metrics to v2), build `47667527343`.
- **Rejections**: automatic — corrupted-label batch (60 % flipped, SIMULATED) → KFP `7b02569d…`: ROC-AUC 0.748
  < 0.75 → `rejected`, not registered, no build. Human — v4 (no benefit over champion), v3 (trained partly on
  simulated rows). Champion v2 kept serving throughout.

## 18. Finalising the local stage (2026-12-06)
- PR #2 reviewed (16 files; no secret patterns; no generated/large files) and merged as `b998baa`.
- **ROC-AUC 0.847 vs 0.812**: re-scoring registry v2 (`docs/evidence/2026-12-06_auc_difference_and_leakage.txt`):
  IBM test split 1,101 rows → 0.8473; retraining test split (IBM + 437 simulated drifted rows) → 0.8124;
  simulated rows alone → 0.7765. Different test population, same rows for both models → comparison was fair.
- **Leakage found and fixed**: simulated rows are perturbed copies of real customers but got new IDs
  (`SIM-00000`), so 317 copies of test customers were in the retraining train split and 283 copies of train
  customers in test. Fix (`b2a2cc1`): IDs are `SIM-<source id>` and `assign_split` hashes the source id; test
  `test_simulated_copy_lands_in_source_customers_split`; DVC batch v3 regenerated. After the fix all 3,000 copies
  are in their source's split. Re-run `retrain-fixed-split` → KFP `b7b2652b-0f1d-48b9-a716-a17c4c1ced4e`,
  v5: 0.8344 vs champion 0.8100 on identical leakage-free rows; batch md5 `df0e502f…` logged; v5 rejected
  (simulated training rows). IBM-only runs (v1, v2, v4) were never affected. Other checks: unique customer IDs;
  6 identical feature rows across IBM train/test are different customers with identical plans.
- **Latency after the fix** (`docs/evidence/2026-12-06_latency_after_fix.txt`): 300 single-record and 100
  50-record requests, p50 39–40 ms, p95 50 ms (one 2.0 s outlier); Prometheus p95 49.5 ms; latency alert inactive.
- **Fresh scheduled runs**: `churn_monitoring` scheduler-created runs at 15:52 and 16:07 succeeded. The next
  scheduler-created `churn_training` run is 2026-12-13T00:00Z (weekly), so no fresh weekly run was possible
  today; the verified scheduled run remains `scheduled__2026-12-06T00:00:00+00:00` (§17).
- Cleanup: no unused functions or environment variables found; removed the empty `.worktrees/`; an empty
  untracked `aws/` directory was left untouched. Docs updated (configuration, architecture feature catalogue and
  dev/prod separation, monitoring, README, REPORT).
- Tests: 63 passed.

## 19. Simplified Airflow → Kubeflow connection (student decision, 2026-12-07)
- Reason: entry-level project; the token-based Kubernetes-API proxy was hard to explain and the requirements do not
  ask for authenticated KFP access.
- Before: `kfp.Client(host=<k8s API>/…/services/ml-pipeline:http/proxy, existing_token=<ServiceAccount token>,
  ssl_ca_cert=…)` + `k8s/kfp-client-rbac.yaml` + 30-day token and CA files.
- After: `kfp.Client(host=KFP_HOST)` with `KFP_HOST=http://192.168.58.2:30888` from a NodePort Service
  (`k8s/kfp-api-nodeport.yaml`). Removed: RBAC file and its cluster objects, `secrets/kfp-token`,
  `secrets/kfp-ca.crt`, `KFP_K8S_API/KFP_TOKEN_FILE/KFP_CA_FILE`.
- A plain `kubectl port-forward` was not used: Airflow runs in containers that cannot reach a port-forward on the
  WSL loopback, and it would have to be kept running for scheduled runs.
- Reachability: the Airflow container reaches it (it is on minikube's `churn` Docker network); the WSL shell does
  not (HTTP 000) — Docker Desktop keeps that network private. Trade-off: no authentication on the KFP API.
- Verified: `tests/test_orchestration.py` 8 passed; DAG `simplified-kfp-access-1` → KFP
  `edf10f65-a75a-4b04-87f6-9f06b622b496` SUCCEEDED → MLflow `8cad7bc9…` → v6 candidate (rejected afterwards as a
  verification-only duplicate of v2).

## 20. Submission preparation (2026-12-07)
- PR #4 (simplified Airflow → KFP connection) merged after green CI (`c79f29a`).
- **Bug found and fixed — `/feedback` returned 500 in Docker Compose.** While generating dashboard traffic, all
  192 feedback calls returned 500: the named volume mounted at `/data/feedback` was created root-owned, and the API
  runs as UID 10001, so appending to `feedback.jsonl` failed (the label was already counted in memory, which is why
  the feedback F1 metric still moved). Kubernetes was not affected (no `FEEDBACK_DIR` there). Fix:
  `docker/Dockerfile.api` creates `/data/feedback` owned by UID 10001, so a new volume inherits that owner
  (verified with a fresh volume); the existing volume was fixed once with
  `docker run --rm --user 0 --entrypoint chown -v churn-mlops_api-feedback:/d <api image> 10001:10001 /d`.
  After the fix: 153/153 feedback calls returned 200 and 153 lines were written to `feedback.jsonl`.
- **Diagram fix:** the workflow sequence diagram in `docs/ARCHITECTURE.md` did not parse (a `;` inside a message
  ends a Mermaid statement) and showed a GitHub→EC2 deploy step instead of the deploy path that actually runs.
  Corrected to `deploy_release.sh` → Kubernetes; the system diagram now shows GHCR and the human-gated deploy.
  Both diagrams are rendered to PNG in `docs/diagrams/` (Mermaid 11.4.1 in headless Chromium).
- **Screenshots** (`docs/evidence/screenshots/`, taken from the running stack with headless Chromium): Airflow
  DAG runs (training and monitoring), Kubeflow run list and run graph, Grafana dashboard and alert rules,
  Prometheus alert rules and targets. Dashboard data: 700 simulated baseline requests (no drift, so no retraining
  trigger) with simulated feedback.
- **Controlled alert (screenshot evidence):** `scripts/simulate.py errors` in 6 waves of 20 malformed `/predict`
  requests (422) → Prometheus `ChurnApiHighErrorRate` pending, then FIRING (active since 06:08:33Z, value 1);
  Grafana showed 2 rules firing (Prometheus rule + Grafana-managed error-rate rule). The first single burst did not
  fire: the 422 counter series was new, and `rate()` ignores a series' first sample. Error alerts do not trigger
  retraining (the monitoring DAG reads drift and feedback F1 only).
- REPORT.md table: escaped a `|` inside code that split a cell.
- Docs worded for submission; `SUBMISSION.md` maps the requirements' submission notes to files.
- Tests: 63 passed; flake8 clean.
