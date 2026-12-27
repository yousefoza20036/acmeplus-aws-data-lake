#!/bin/bash
# Add day(s) of fake data to a stage and process them now.
#   bash ~/phase14/step2.sh [first_day] [last_day] [stage] [client]   e.g.  bash step2.sh 170 175   (default: day 157, dev, acmeplus)
#   1) generate the day(s) straight into the stage's landing/ (the gatekeeper registers each file)
#   2) start the pipeline now for that client (no need to wait for 10:00 Cairo) and wait for the result
#   Same from GitHub, no CloudShell: gh workflow run run-pipeline.yml -f generate_days=30 (README, section 7)
set -e
export AWS_PAGER=""
A=${1:-157}; B=${2:-$A}; STAGE=${3:-dev}; CLIENT=${4:-acmeplus}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
SM=arn:aws:states:eu-north-1:$ACCOUNT:stateMachine:dl-pipeline-$STAGE
cd "$(dirname "$0")"
python3 generate_acmeplus_v1_5.py --bucket acmeplus-lake-oza-2026-$STAGE --s3-prefix landing --add-days $A-$B
echo "waiting 60 s for the gatekeeper ..."; sleep 60
ARN=$(aws stepfunctions start-execution --state-machine-arn $SM --input "{\"client\":\"$CLIENT\"}" --query executionArn --output text)
echo "pipeline started: $ARN"
while [ "$(aws stepfunctions describe-execution --execution-arn $ARN --query status --output text)" = "RUNNING" ]; do
  sleep 60; echo "   still running ..."; done
aws stepfunctions describe-execution --execution-arn $ARN --query "[status,startDate,stopDate]" --output text
echo "If files are still pending (more than max_files_per_run), run it again: the next run takes the rest."
