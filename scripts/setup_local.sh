#!/usr/bin/env bash
# Prepare local secrets for the Compose stack and the KFP cluster. Idempotent.
# - fills EMPTY generated values in .env (never overwrites what you typed, never prints values)
# - writes ./secrets/airflow_passwords.json
# - creates/updates the Kubernetes Secret churn-pipeline-env used by KFP pods
# Usage: scripts/setup_local.sh   (requires the `churn` minikube profile to be running)
set -euo pipefail
cd "$(dirname "$0")/.."
PROFILE=churn
K="kubectl --context=$PROFILE"

[ -f .env ] || cp .env.example .env
chmod 600 .env
mkdir -p secrets && chmod 700 secrets

# Fill generated secrets only where the value is empty.
.venv/bin/python - <<'EOF'
import base64, os, re, secrets
path = ".env"
text = open(path).read()
gen = {
    "POSTGRES_PASSWORD": lambda: secrets.token_urlsafe(24),
    "GRAFANA_ADMIN_PASSWORD": lambda: secrets.token_urlsafe(18),
    "AIRFLOW__API_AUTH__JWT_SECRET": lambda: secrets.token_urlsafe(32),
    "AIRFLOW__CORE__FERNET_KEY": lambda: base64.urlsafe_b64encode(os.urandom(32)).decode(),
    "API_KEY": lambda: secrets.token_urlsafe(24),
}
for key, make in gen.items():
    text = re.sub(rf"^{key}=$", f"{key}={make()}", text, flags=re.M)
open(path, "w").write(text)
EOF

# Airflow UI login (SimpleAuthManager): user admin, generated password.
if [ ! -f secrets/airflow_passwords.json ]; then
  .venv/bin/python -c "import json,secrets;json.dump({'admin':secrets.token_urlsafe(18)},open('secrets/airflow_passwords.json','w'))"
fi

# Airflow -> KFP: expose the KFP API on the minikube node (port 30888) and record its address.
$K apply -f k8s/kfp-api-nodeport.yaml >/dev/null
NODE_IP=$(minikube -p "$PROFILE" ip)
grep -q "^KFP_HOST=" .env || echo "KFP_HOST=" >> .env
sed -i "s#^KFP_HOST=.*#KFP_HOST=http://${NODE_IP}:30888#" .env

# Secret consumed by KFP component pods (optional keys: empty ones are omitted).
grep -E '^(MLFLOW_TRACKING_URI|MLFLOW_TRACKING_USERNAME|MLFLOW_TRACKING_PASSWORD|S3_ACCESS_KEY_ID|S3_SECRET_ACCESS_KEY|S3_ENDPOINT_URL|GITHUB_REPOSITORY|GITHUB_DISPATCH_TOKEN)=.+' .env \
  > secrets/pipeline.env || true
$K -n kubeflow create secret generic churn-pipeline-env --from-env-file=secrets/pipeline.env \
  --dry-run=client -o yaml | $K apply -f - >/dev/null
echo "setup complete: .env, secrets/ and kubeflow/churn-pipeline-env updated (keys: $(cut -d= -f1 secrets/pipeline.env | tr '\n' ' '))"
