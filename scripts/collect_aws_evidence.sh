#!/usr/bin/env bash
# Coleta evidências REAIS do ambiente na AWS, já sanitizadas, em docs/evidence/aws-<data>/.
#
# Uso (com credenciais AWS de leitura no terminal):
#   CLUSTER=lacrei-staging SERVICE=lacrei-api ENVIRONMENT=staging \
#   API_BASE_URL=https://api.exemplo.com RDS_INSTANCE_ID=lacrei-staging \
#   scripts/collect_aws_evidence.sh
#
# Sanitização: o ID da conta vira <ACCOUNT_ID>, o sufixo aleatório dos ARNs de secret é
# removido e IPs privados viram 10.x.x.x. Nada aqui lê VALORES de secrets: só os nomes.
# Revise os arquivos antes de versionar.
set -euo pipefail

: "${CLUSTER:?defina CLUSTER}" "${SERVICE:?defina SERVICE}" "${ENVIRONMENT:?defina ENVIRONMENT}"
: "${API_BASE_URL:?defina API_BASE_URL}" "${RDS_INSTANCE_ID:?defina RDS_INSTANCE_ID}"
LOG_GROUP="/ecs/lacrei-api-${ENVIRONMENT}"
OUT="docs/evidence/aws-$(date -u +%Y-%m-%d)"
mkdir -p "$OUT"

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
sanitize() {
  sed -E \
    -e "s/${ACCOUNT_ID}/<ACCOUNT_ID>/g" \
    -e 's/(secret:[A-Za-z0-9/_+=.@-]+)-[A-Za-z0-9]{6}/\1-XXXXXX/g' \
    -e 's/\b10\.[0-9]+\.[0-9]+\.[0-9]+\b/10.x.x.x/g' \
    -e 's/\b172\.(1[6-9]|2[0-9]|3[01])\.[0-9]+\.[0-9]+\b/172.x.x.x/g'
}
save() { sanitize > "$OUT/$1"; echo "  $OUT/$1"; }

echo "Coletando em $OUT"

aws ecs describe-services --cluster "$CLUSTER" --services "$SERVICE" --query 'services[0].{
  status:status, desired:desiredCount, running:runningCount, pending:pendingCount,
  taskDefinition:taskDefinition, launchType:launchType,
  circuitBreaker:deploymentConfiguration.deploymentCircuitBreaker,
  deployments:deployments[].{status:status,rollout:rolloutState,taskDefinition:taskDefinition,
    running:runningCount,updatedAt:updatedAt},
  lastEvents:events[:8].[createdAt,message]}' --output json | save 01-ecs-service.json

TASKS=$(aws ecs list-tasks --cluster "$CLUSTER" --service-name "$SERVICE" --query 'taskArns' --output text)
if [ -n "$TASKS" ]; then
  # shellcheck disable=SC2086 # lista de ARNs separada por espaço, de propósito
  aws ecs describe-tasks --cluster "$CLUSTER" --tasks $TASKS --query 'tasks[].{
    task:taskArn, lastStatus:lastStatus, health:healthStatus, startedAt:startedAt,
    taskDefinition:taskDefinitionArn, az:availabilityZone,
    containers:containers[].{name:name,image:image,health:healthStatus,status:lastStatus}}' \
    --output json | save 02-ecs-tasks.json
fi

TD=$(aws ecs describe-services --cluster "$CLUSTER" --services "$SERVICE" \
  --query 'services[0].taskDefinition' --output text)
# Só os NOMES das variáveis e de onde vêm os secrets: nunca valores.
aws ecs describe-task-definition --task-definition "$TD" --query 'taskDefinition.{
  family:family, revision:revision, cpu:cpu, memory:memory,
  executionRole:executionRoleArn, taskRole:taskRoleArn,
  image:containerDefinitions[0].image, user:containerDefinitions[0].user,
  environmentNames:containerDefinitions[0].environment[].name,
  secrets:containerDefinitions[0].secrets[].{name:name,from:valueFrom},
  logs:containerDefinitions[0].logConfiguration}' --output json | save 03-task-definition.json

TG=$(aws elbv2 describe-target-groups --query \
  "TargetGroups[?contains(TargetGroupName, 'lacrei-${ENVIRONMENT}')].TargetGroupArn | [0]" --output text)
if [ "$TG" != "None" ]; then
  aws elbv2 describe-target-health --target-group-arn "$TG" \
    --query 'TargetHealthDescriptions[].{target:Target.Id,port:Target.Port,state:TargetHealth.State}' \
    --output json | save 04-alb-target-health.json
fi

aws rds describe-db-instances --db-instance-identifier "$RDS_INSTANCE_ID" --query 'DBInstances[0].{
  status:DBInstanceStatus, engine:Engine, version:EngineVersion, class:DBInstanceClass,
  encrypted:StorageEncrypted, publiclyAccessible:PubliclyAccessible, multiAZ:MultiAZ,
  backupRetentionDays:BackupRetentionPeriod, deletionProtection:DeletionProtection}' \
  --output json | save 05-rds.json

{
  echo "# GET $API_BASE_URL/api/health/  ($(date -u +%FT%TZ))"
  curl -sS -i --max-time 10 "$API_BASE_URL/api/health/" | grep -iE '^(HTTP|content-type|strict-transport|x-request-id)|^\{'
  echo
  echo "# GET /api/v1/professionals/ sem token (espera 401)"
  curl -sS -o /dev/null -w '%{http_code}\n' --max-time 10 "$API_BASE_URL/api/v1/professionals/"
} | save 06-http-smoke.txt

# Últimas 20 linhas de log da aplicação (JSON estruturado, sem corpo nem dados pessoais).
aws logs filter-log-events --log-group-name "$LOG_GROUP" \
  --start-time $(( ($(date +%s) - 3600) * 1000 )) --limit 20 \
  --query 'events[].message' --output json | save 07-cloudwatch-logs.json

aws logs describe-log-groups --log-group-name-prefix "$LOG_GROUP" \
  --query 'logGroups[].{name:logGroupName,retentionDays:retentionInDays}' --output json \
  | save 08-log-retention.json

IMAGE=$(aws ecs describe-task-definition --task-definition "$TD" \
  --query 'taskDefinition.containerDefinitions[0].image' --output text)
aws ecr describe-image-scan-findings --repository-name lacrei-api \
  --image-id "imageTag=${IMAGE##*:}" --query 'imageScanFindings.findingSeverityCounts' \
  --output json 2>/dev/null | save 09-ecr-scan.json || true

echo "Pronto. Revise $OUT antes de versionar (git add $OUT)."
