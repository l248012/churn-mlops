#!/usr/bin/env bash
# Step 1, BEFORE any billable resource: a monthly cost budget that emails at 50% and 100% of actual spend
# and at 100% of forecast spend. Budgets themselves are free.
#   aws/budget.sh <alert_email> [limit_usd, default 5]
set -euo pipefail
EMAIL=$1; LIMIT=${2:-5}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
notify() {  # type threshold
  printf '{"Notification":{"NotificationType":"%s","ComparisonOperator":"GREATER_THAN","Threshold":%s,"ThresholdType":"PERCENTAGE"},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"%s"}]}' \
    "$1" "$2" "$EMAIL"
}
aws budgets create-budget --account-id "$ACCOUNT" \
  --budget "{\"BudgetName\":\"churn-mlops\",\"BudgetLimit\":{\"Amount\":\"$LIMIT\",\"Unit\":\"USD\"},\"TimeUnit\":\"MONTHLY\",\"BudgetType\":\"COST\"}" \
  --notifications-with-subscribers "[$(notify ACTUAL 50),$(notify ACTUAL 100),$(notify FORECASTED 100)]"
aws budgets describe-budget --account-id "$ACCOUNT" --budget-name churn-mlops \
  --query 'Budget.[BudgetName,BudgetLimit.Amount,BudgetLimit.Unit,TimeUnit]' --output text
