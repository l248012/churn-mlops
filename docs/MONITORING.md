# Monitoring, alerting, retraining, promotion and rollback

## Signals (exposed by the API at `/metrics`, scraped by Prometheus every 15 s)
| Metric | Meaning |
|---|---|
| `churn_http_requests_total{endpoint,method,status}` | request count → request rate and error rate |
| `churn_http_request_duration_seconds` (histogram) | latency (p50/p95 in Grafana) |
| `churn_model_loaded`, `up{job="churn-api"}` | application health |
| `churn_model_info{model_version,model_type,run_id}` | model version being served |
| `churn_predictions_total{model_version,predicted}` | predictions per version and class |
| `churn_data_quality_failures_total` | records rejected by input validation |
| `churn_feature_psi{feature}`, `churn_drift_detected`, `churn_drift_window_samples` | input drift vs training baseline |
| `churn_feedback_labels`, `churn_feedback_f1`, `churn_feedback_roc_auc` | performance on labelled feedback |
| `process_cpu_seconds_total`, `process_resident_memory_bytes` | API CPU / memory |
| CloudWatch (AWS) | EC2 CPU/network/status checks, container logs via the `awslogs` driver |

## Drift detection (custom, `src/churn/monitoring.py`)
- Baseline = training-split decile bins (numeric) and category frequencies, stored in the model bundle.
- Current = the last 1,000 engineered request rows in the API process.
- PSI per feature; drift when any PSI > **0.2** and at least **200** recent samples (avoids noisy verdicts).
- Verified on simulated traffic with the approved model v2 (2026-12-06): baseline max PSI 0.066 → no drift;
  drifted traffic max PSI 0.553 → drift on monthly_charges, tenure, contract, avg_monthly_spend; drift and
  error-rate alerts fired in Prometheus and Grafana (`docs/evidence/2026-12-06_*_v2.json`).
- PSI is recomputed when Prometheus scrapes `/metrics`, not inside `/predict` (p95 /predict 50 ms; it was 675 ms).

## Feedback
`POST /feedback {"prediction_id", "churn"}` attaches a ground-truth label to an earlier prediction. The API keeps
a bounded window and publishes F1/ROC-AUC once ≥100 labels with both classes exist. In this project labels are
**simulated** (`scripts/simulate.py`, the IBM label of the row used to build the request).

## Alerts
| Rule | Where | Condition |
|---|---|---|
| ChurnApiDown | Prometheus | scrape fails for 1 min |
| ChurnApiHighErrorRate / "error rate above 20%" | Prometheus + Grafana | >20 % of `/predict` responses 4xx/5xx over 2 min, for 1 min |
| ChurnApiHighLatency | Prometheus | p95 > 500 ms for 5 min |
| ChurnInputDrift / "input drift detected" | Prometheus + Grafana | `churn_drift_detected == 1` for 1 min |
| ChurnFeedbackPerformanceLow | Prometheus | feedback F1 < 0.45 with ≥100 labels for 5 min |

**Investigation runbook.** Error-rate: split by status — 4xx with rising `churn_data_quality_failures_total` means
clients send invalid data (check API logs by `request_id`; logs never contain feature values); 5xx means a server
fault (container logs, recent deploy → roll back). Drift: open the PSI-by-feature panel, compare with business
events, check whether feedback F1 also drops; if it does, retraining is justified.

## Retraining
- **Scheduled**: `churn_training` runs `@weekly`.
- **Condition-triggered**: `churn_monitoring` (every 15 min) queries Prometheus; triggers `churn_training` with
  `reason=condition` when drift is detected or feedback F1 < 0.45 (≥100 labels). Optional labelled batch:
  DAG param / Airflow Variable `simulated_feedback_uri`.
- **Loop protection**: 24 h cooldown stored in `/opt/airflow/data/last_condition_trigger.json`;
  `max_active_runs=1`; retraining never deploys anything by itself.
- Both paths reuse the same KFP pipeline; the candidate is compared with the champion on the same test split
  and registered only if it passes gates and non-regression. A rejected candidate leaves the champion untouched.

## Promotion and rollback
1. KFP registers the candidate (`status=candidate`) and dispatches `build-model-image` (build, smoke test,
   Trivy, push to the image registry, digest recorded on the model version).
2. Human: `python scripts/promote.py approve --version N --reason "..."`.
3. Human runs `scripts/deploy_release.sh N <digest>`; it refuses unless the version is
   `approved`/`deployed` and the digest matches; on success: alias `champion` → N, old champion → `previous_champion`.
4. **Rollback**: run the deploy again with the previous version and its recorded digest (`promote.py show`).
Steps 3–4 run as `scripts/deploy_release.sh` against the Kubernetes cluster; the AWS procedure applies the same
gate (docs/DEPLOYMENT.md).
