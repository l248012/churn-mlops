#!/usr/bin/env bash
# Prepare local secrets for the Compose stack and the KFP cluster. Idempotent.
# - fills EMPTY generated values in .env (never overwrites what you typed, never prints values)
# - writes ./secrets/{airflow_passwords.json,kfp-token,kfp-ca.crt}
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

# Least-privilege identity for Airflow -> KFP (see k8s/kfp-client-rbac.yaml); 30-day token.
$K apply -f k8s/kfp-client-rbac.yaml >/dev/null
$K -n kubeflow create token airflow-kfp-client --duration=720h > secrets/kfp-token
cp "$($K config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority}')" secrets/kfp-ca.crt
NODE_IP=$(minikube -p "$PROFILE" ip)
sed -i "s#^KFP_K8S_API=.*#KFP_K8S_API=https://${NODE_IP}:8443#" .env

# Secret consumed by KFP component pods (optional keys: empty ones are omitted).
grep -E '^(MLFLOW_TRACKING_URI|MLFLOW_TRACKING_USERNAME|MLFLOW_TRACKING_PASSWORD|AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|S3_ENDPOINT_URL|GITHUB_REPOSITORY|GITHUB_DISPATCH_TOKEN)=.+' .env \
  > secrets/pipeline.env || true
$K -n kubeflow create secret generic churn-pipeline-env --from-env-file=secrets/pipeline.env \
  --dry-run=client -o yaml | $K apply -f - >/dev/null
echo "setup complete: .env, secrets/ and kubeflow/churn-pipeline-env updated (keys: $(cut -d= -f1 secrets/pipeline.env | tr '\n' ' '))"
