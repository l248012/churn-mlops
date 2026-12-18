#!/usr/bin/env bash
# Step 2 (after aws/budget.sh): create the stack and the few things CloudFormation does not hold.
#   aws/setup.sh <region> [instance_type, default t3.small]
#   1. CloudFormation stack churn-mlops (ECR, S3, log group, alarm, EC2, IAM, GitHub OIDC role)
#   2. API key -> SSM Parameter Store SecureString /churn-mlops/api-key (read from .env, never printed)
#   3. versioned data snapshot -> S3 data/ (same file DVC tracks, with its md5)
#   4. GitHub: environment aws-production + repository variables used by .github/workflows/deploy-aws.yml
set -euo pipefail
cd "$(dirname "$0")/.."
REGION=$1; TYPE=${2:-t3.small}
export AWS_REGION=$REGION AWS_DEFAULT_REGION=$REGION
MYIP=$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')
OIDC=true
if aws cloudformation describe-stacks --stack-name churn-mlops >/dev/null 2>&1; then
  # re-run: keep the stack's own choice (else an existing, stack-owned provider would be deleted)
  OIDC=$(aws cloudformation describe-stacks --stack-name churn-mlops \
    --query "Stacks[0].Parameters[?ParameterKey=='CreateOidcProvider'].ParameterValue" --output text)
elif aws iam list-open-id-connect-providers --output text | grep -q token.actions.githubusercontent.com; then
  OIDC=false   # provider created outside this stack: reuse it
fi
SUBJECT=$(gh api "repos/{owner}/{repo}/actions/oidc/customization/sub" -q .sub_claim_prefix)

aws cloudformation deploy --stack-name churn-mlops --template-file aws/churn-stack.yaml \
  --capabilities CAPABILITY_IAM --tags Project=churn-mlops \
  --parameter-overrides AllowedCidr="$MYIP/32" InstanceType="$TYPE" CreateOidcProvider="$OIDC" \
    GitHubSubjectPrefix="$SUBJECT"
out() { aws cloudformation describe-stacks --stack-name churn-mlops \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }

# API key: written to a private temp file so it never appears on a command line or in output
KEYFILE=$(mktemp); chmod 600 "$KEYFILE"; trap 'rm -f "$KEYFILE"' EXIT
set -a; . ./.env; set +a
python3 -c "import json,os; print(json.dumps({'Name':'/churn-mlops/api-key','Type':'SecureString','Overwrite':True,'Value':os.environ['API_KEY']}))" > "$KEYFILE"
aws ssm put-parameter --cli-input-json "file://$KEYFILE" >/dev/null

BUCKET=$(out Bucket)
aws s3 cp data/raw/telco_churn.csv "s3://$BUCKET/data/telco_churn.csv" \
  --metadata "md5=$(md5sum data/raw/telco_churn.csv | cut -d' ' -f1)"
aws s3 cp data/raw/telco_churn.csv.dvc "s3://$BUCKET/data/telco_churn.csv.dvc"

gh api -X PUT "repos/{owner}/{repo}/environments/aws-production" >/dev/null
gh variable set AWS_REGION --body "$REGION"
gh variable set AWS_ROLE_ARN --body "$(out DeployRoleArn)"
gh variable set AWS_INSTANCE_ID --body "$(out InstanceId)"
gh variable set AWS_BUCKET --body "$BUCKET"
aws cloudformation describe-stacks --stack-name churn-mlops --query 'Stacks[0].Outputs' --output table
