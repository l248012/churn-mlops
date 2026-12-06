#!/usr/bin/env bash
# Wire DVC + MLflow + S3-compatible storage to DagsHub using DAGSHUB_USER / DAGSHUB_REPO /
# DAGSHUB_TOKEN from .env. Secrets go only to .env and .dvc/config.local (both git-ignored);
# nothing is printed. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
: "${DAGSHUB_USER:?set DAGSHUB_USER in .env}" "${DAGSHUB_TOKEN:?set DAGSHUB_TOKEN in .env}"
REPO=${DAGSHUB_REPO:-churn-mlops}
BASE="https://dagshub.com/${DAGSHUB_USER}/${REPO}"

# DVC remote: DagsHub storage speaks the S3 protocol; the token is both key id and secret.
.venv/bin/dvc remote add -f -d origin s3://dvc
.venv/bin/dvc remote modify origin endpointurl "${BASE}.s3"
.venv/bin/dvc remote modify --local origin access_key_id "$DAGSHUB_TOKEN"
.venv/bin/dvc remote modify --local origin secret_access_key "$DAGSHUB_TOKEN"

# MLflow tracking/registry + the repo bucket used to hand validated snapshots to KFP.
set_env() { grep -q "^$1=" .env && sed -i "s#^$1=.*#$1=$2#" .env || echo "$1=$2" >> .env; }
set_env MLFLOW_TRACKING_URI "${BASE}.mlflow"
set_env MLFLOW_TRACKING_USERNAME "$DAGSHUB_USER"
set_env MLFLOW_TRACKING_PASSWORD "$DAGSHUB_TOKEN"
set_env S3_ENDPOINT_URL "https://dagshub.com/api/v1/repo-buckets/s3/${DAGSHUB_USER}"
set_env S3_ACCESS_KEY_ID "$DAGSHUB_TOKEN"
set_env S3_SECRET_ACCESS_KEY "$DAGSHUB_TOKEN"
set_env STAGING_S3_PREFIX "s3://${REPO}/validated"
echo "DagsHub wiring written for ${BASE} (DVC remote 'origin', MLflow, S3 staging). Secrets not shown."
