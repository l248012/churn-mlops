#!/usr/bin/env bash
# Remove every billable churn-mlops resource after the demo (run only when the evidence is saved).
#   aws/cleanup.sh <region>
# The stack deletion terminates EC2 and deletes ECR (with its images), IAM roles, the OIDC provider (if the
# stack created it), the log group, alarm and security group. The S3 bucket must be emptied first
# (versioned, so all versions), and the SSM parameter is deleted separately. The budget is free and kept.
set -euo pipefail
REGION=$1
export AWS_REGION=$REGION AWS_DEFAULT_REGION=$REGION
BUCKET=$(aws cloudformation describe-stacks --stack-name churn-mlops \
  --query "Stacks[0].Outputs[?OutputKey=='Bucket'].OutputValue" --output text)
python3 - "$BUCKET" <<'EOF'
import json, subprocess, sys
bucket = sys.argv[1]
while True:
    page = json.loads(subprocess.check_output(["aws", "s3api", "list-object-versions", "--bucket", bucket,
                                               "--max-items", "500", "--output", "json"]) or "{}")
    objs = [{"Key": o["Key"], "VersionId": o["VersionId"]}
            for o in page.get("Versions", []) + page.get("DeleteMarkers", [])]
    if not objs:
        break
    subprocess.check_call(["aws", "s3api", "delete-objects", "--bucket", bucket,
                           "--delete", json.dumps({"Objects": objs, "Quiet": True})])
EOF
aws ssm delete-parameter --name /churn-mlops/api-key || true
aws cloudformation delete-stack --stack-name churn-mlops
aws cloudformation wait stack-delete-complete --stack-name churn-mlops
echo "stack deleted; remaining tagged resources (should be none):"
aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=churn-mlops \
  --query 'ResourceTagMappingList[].ResourceARN' --output text
