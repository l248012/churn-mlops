# Deployment: release images, approval, deploy, rollback

## Flow (verified locally on 2026-12-06)
```
KFP register-model ──► status=candidate ──► request-image-build (GitHub workflow_dispatch)
                                               │
build-model-image.yml: CI (lint/tests/scans) ─► fetch EXACT registry version (must be candidate|approved)
  ─► docker build ─► smoke test ─► Trivy ─► push ghcr.io/l248012/churn-api ─► record image + digest on version
                                               │
human: scripts/promote.py approve --version N --reason "..."   (requires a recorded digest; audit tags)
                                               │
scripts/deploy_release.sh N sha256:<digest>
  gate (status approved|deployed AND digest == recorded) ─► pull by digest ─► rolling update
  ─► verify pods serve version N ─► mark deployed: alias champion=N, previous_champion=old
```
Rollback = the same command with the previous version and its recorded digest (`promote.py show`).

| Piece | File |
|---|---|
| Release workflow | `.github/workflows/build-model-image.yml` (dispatch input `model_version`) |
| Gate + lifecycle | `scripts/promote.py` (`show`, `approve`, `reject`, `check`, `deployed`, `record-image`) |
| Deploy / rollback | `scripts/deploy_release.sh` → `scripts/k8s_deploy.sh` |
| Kubernetes objects | `k8s/api-deployment.yaml` (2 replicas, maxUnavailable 0, probes, preStop drain), `k8s/api-service.yaml` |

## Why the image contains the model
The image is immutable and its digest is recorded on the registry version, so "what is serving" is answered by
one digest; no model files are synced to hosts, and rollback is just an older digest.

## Registry choice (current)
GHCR private package of this private repository, pushed with the workflow's own `GITHUB_TOKEN`
(`packages: write` on that job only). Deploying locally needs a GitHub login with `read:packages`.
ECR replaces GHCR when the AWS account exists (below).

## Required configuration
| Where | Name | Purpose |
|---|---|---|
| GitHub Actions secrets | `MLFLOW_TRACKING_URI`, `MLFLOW_TRACKING_USERNAME`, `MLFLOW_TRACKING_PASSWORD` | fetch the bundle, record digest |
| `.env` (local, git-ignored) | `GITHUB_DISPATCH_TOKEN` | KFP → workflow_dispatch (fine-grained, this repo, Actions read/write) |
| k8s Secret `churn-pipeline-env` | MLflow/S3/GitHub variables for KFP components | created by `scripts/setup_local.sh` |
| k8s Secret `churn-api` | `API_KEY` | created by `scripts/k8s_deploy.sh` from `.env` |

## Known limitations
- The approval control is the registry `status` tag plus the digest check. Anyone with write access to the
  DagsHub registry could set the tag directly; here access is limited to the single maintainer. GitHub
  environment reviewers would add a second control but are not available on this plan for private repos.
- The DagsHub token used for MLflow in GitHub secrets is account-scoped (DagsHub has no per-repo tokens on this
  plan).

## AWS (planned, NOT executed — no AWS account yet)
Order: budget alert (e.g. USD 5) → IAM OIDC role for GitHub (ECR push, SSM send-command on one tagged
instance) → ECR repo → S3 bucket for artifacts → one small EC2 instance with Docker, SSM agent, no inbound SSH,
security group allowing only the API port from the presenter's IP → CloudWatch agent / `awslogs`. Deploy = the
same gate, then SSM runs `docker pull <ecr>@<digest>` and restarts the container; verify `/health`,
`/model-info`, `/predict`; rollback with the previous digest. Cleanup: terminate EC2, delete ECR images/repo,
S3 bucket, log groups, IAM role/OIDC provider, then confirm in the billing console.
