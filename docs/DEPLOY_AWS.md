# Deploy na AWS (ECS Fargate + RDS): checklist com evidência real

Este checklist é para **você executar** na sua conta AWS. Nada aqui foi rodado contra uma
conta real pelo autor do código, e a evidência só vale se for gerada por quem executou.
Cada fase termina com um **✅ Evidência**: o comando que comprova a fase, cuja saída
sanitizada entra em `docs/evidence/`.

O que já está validado sem conta AWS:

- a imagem builda e sobe no smoke test da CI (healthcheck, usuário não-root, 401 sem token,
  recusa de subir sem chaves);
- `infra/ecs/task-definition.json` renderizada passa na validação do schema oficial do
  `RegisterTaskDefinition` (botocore);
- os workflows passam no `actionlint` e no `shellcheck`.

## Arquitetura

```mermaid
flowchart LR
    U[Cliente] -->|HTTPS 443| ALB[ALB<br/>subnets públicas]
    ALB -->|8000, health /api/health/| ECS[ECS Fargate<br/>subnets privadas<br/>2 tasks]
    ECS -->|5432| RDS[(RDS PostgreSQL 16<br/>privado, KMS)]
    ECS -->|secrets na partida| SM[Secrets Manager]
    ECS -->|logs JSON| CW[CloudWatch Logs]
    ECS -->|NAT| ASAAS[Asaas API]
    GH[GitHub Actions<br/>OIDC, sem chave] -->|ECR push, RegisterTaskDefinition,<br/>RunTask, UpdateService| ECS
    EB[EventBridge Scheduler<br/>5 min] -->|RunTask reconcile_payments| ECS
```

Custo aproximado em staging **[Chute, confira na calculadora da AWS]**: ~US$ 80–110/mês.
O maior item é o NAT Gateway (~US$ 35 + tráfego). Depois o ALB (~US$ 20), o RDS
`db.t4g.micro` (~US$ 15–20) e duas tasks de 0,5 vCPU / 1 GB (~US$ 36). Para só gerar a
evidência, suba, colete e **destrua** (fase 12): algumas horas custam poucos dólares.

## Fase 0: preparação

```bash
aws --version                      # AWS CLI v2
aws sts get-caller-identity        # confirme a conta CERTA antes de criar qualquer coisa
export AWS_REGION=sa-east-1 ENV=staging
export ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export REPO=felipelima1991/lacrei-saude-api
```

Crie um alarme de orçamento (Billing → Budgets) antes de tudo.

## Fase 1: rede

No console, VPC → **Create VPC → "VPC and more"**: 2 AZs, 2 subnets públicas,
2 privadas, **1 NAT Gateway** e S3 Gateway endpoint ligado. Anote os IDs:

```bash
export VPC_ID=vpc-... PUBLIC_SUBNETS=subnet-a,subnet-b PRIVATE_SUBNETS=subnet-c,subnet-d
```

Security groups (cada um só aceita o anterior):

```bash
ALB_SG=$(aws ec2 create-security-group --group-name lacrei-$ENV-alb --description "ALB" --vpc-id $VPC_ID --query GroupId --output text)
APP_SG=$(aws ec2 create-security-group --group-name lacrei-$ENV-app --description "API" --vpc-id $VPC_ID --query GroupId --output text)
DB_SG=$(aws ec2 create-security-group --group-name lacrei-$ENV-db --description "RDS" --vpc-id $VPC_ID --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id $ALB_SG --protocol tcp --port 443 --cidr 0.0.0.0/0
aws ec2 authorize-security-group-ingress --group-id $ALB_SG --protocol tcp --port 80 --cidr 0.0.0.0/0
aws ec2 authorize-security-group-ingress --group-id $APP_SG --protocol tcp --port 8000 --source-group $ALB_SG
aws ec2 authorize-security-group-ingress --group-id $DB_SG --protocol tcp --port 5432 --source-group $APP_SG
```

✅ Evidência: `aws ec2 describe-security-groups --group-ids $ALB_SG $APP_SG $DB_SG --query 'SecurityGroups[].{name:GroupName,in:IpPermissions[].{port:FromPort,from:[IpRanges[].CidrIp,UserIdGroupPairs[].GroupId]}}'`

## Fase 2: RDS PostgreSQL

```bash
aws rds create-db-subnet-group --db-subnet-group-name lacrei-$ENV \
  --db-subnet-group-description "lacrei $ENV" --subnet-ids ${PRIVATE_SUBNETS//,/ }

DB_PASSWORD=$(openssl rand -base64 30 | tr -d '/+=' | cut -c1-32)   # não ecoe, não salve
aws rds create-db-instance --db-instance-identifier lacrei-$ENV \
  --engine postgres --engine-version 16 --db-instance-class db.t4g.micro \
  --allocated-storage 20 --storage-type gp3 --storage-encrypted \
  --db-name lacrei --master-username lacrei --master-user-password "$DB_PASSWORD" \
  --db-subnet-group-name lacrei-$ENV --vpc-security-group-ids $DB_SG \
  --no-publicly-accessible --backup-retention-period 7 --deletion-protection \
  --copy-tags-to-snapshot > /dev/null
aws rds wait db-instance-available --db-instance-identifier lacrei-$ENV
DB_HOST=$(aws rds describe-db-instances --db-instance-identifier lacrei-$ENV --query 'DBInstances[0].Endpoint.Address' --output text)
```

✅ Evidência: `scripts/collect_aws_evidence.sh` (arquivo `05-rds.json`) mostra
`encrypted: true`, `publiclyAccessible: false` e `backupRetentionDays: 7`.

## Fase 3: Secrets Manager (um secret JSON por ambiente)

Os valores são gerados localmente num arquivo temporário com permissão 600 e apagados em
seguida. Nunca entram no histórico do shell nem no repositório. Rode dentro do ambiente do
projeto (`poetry shell`), porque a geração da chave Fernet usa a biblioteca `cryptography`.

```bash
umask 077; TMP=$(mktemp)
python3 - "$TMP" <<PY
import json, secrets, sys
from cryptography.fernet import Fernet
json.dump({
  "DJANGO_SECRET_KEY": secrets.token_urlsafe(64),
  "DATABASE_URL": "postgres://lacrei:${DB_PASSWORD}@${DB_HOST}:5432/lacrei?sslmode=require",
  "FIELD_ENCRYPTION_KEYS": Fernet.generate_key().decode(),
  "BLIND_INDEX_KEY": secrets.token_urlsafe(48),
  "ASAAS_API_KEY": "",
  "ASAAS_WEBHOOK_TOKEN": secrets.token_urlsafe(32),
}, open(sys.argv[1], "w"))
PY
APP_SECRET_ARN=$(aws secretsmanager create-secret --name lacrei/$ENV/app \
  --secret-string file://$TMP --query ARN --output text)
shred -u "$TMP" 2>/dev/null || rm -f "$TMP"; unset DB_PASSWORD
```

- Para usar o Asaas real: `aws secretsmanager put-secret-value` com `ASAAS_API_KEY`
  preenchida, e defina `vars.ASAAS_GATEWAY=http`. A produção recusa subir com chave de
  outro ambiente que a URL.
- **Faça backup da `FIELD_ENCRYPTION_KEYS` e da `BLIND_INDEX_KEY` fora da AWS** (cofre da
  organização). Perder a chave Fernet é perder os CPFs (`docs/data-protection.md`).

✅ Evidência: `aws secretsmanager describe-secret --secret-id lacrei/$ENV/app --query '{name:Name,kms:KmsKeyId,rotation:RotationEnabled}'` (descreve o secret, sem o valor).

## Fase 4: ECR, logs e IAM

```bash
aws ecr create-repository --repository-name lacrei-api \
  --image-tag-mutability IMMUTABLE --image-scanning-configuration scanOnPush=true
aws logs create-log-group --log-group-name /ecs/lacrei-api-$ENV
aws logs put-retention-policy --log-group-name /ecs/lacrei-api-$ENV --retention-in-days 30
```

Roles (os documentos estão em `infra/iam/`; os placeholders são preenchidos com `envsubst`):

```bash
export ENVIRONMENT=$ENV AWS_ACCOUNT_ID=$ACCOUNT_ID APP_SECRET_ARN GITHUB_REPOSITORY=$REPO
TRUST_ECS='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ecs-tasks.amazonaws.com"},"Action":"sts:AssumeRole"}]}'

# Execution role: puxa a imagem, escreve logs e lê SÓ o secret do app.
aws iam create-role --role-name lacrei-api-$ENV-execution --assume-role-policy-document "$TRUST_ECS"
aws iam attach-role-policy --role-name lacrei-api-$ENV-execution \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
# Com a chave KMS padrão do Secrets Manager, remova o statement de KMS do arquivo.
jq 'del(.Statement[] | select(.Sid=="DecryptWithSecretKmsKey"))' infra/iam/execution-role-policy.json \
  | envsubst > /tmp/exec-policy.json
aws iam put-role-policy --role-name lacrei-api-$ENV-execution --policy-name read-app-secret \
  --policy-document file:///tmp/exec-policy.json

# Task role: a aplicação não chama nenhuma API da AWS; role sem permissões.
aws iam create-role --role-name lacrei-api-$ENV-task --assume-role-policy-document "$TRUST_ECS"

# GitHub OIDC (uma vez por conta) + role de deploy restrita ao environment do repositório.
aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com \
  --client-id-list sts.amazonaws.com 2>/dev/null || true
envsubst < infra/iam/github-oidc-trust.json > /tmp/gh-trust.json
envsubst < infra/iam/github-deploy-role-policy.json > /tmp/gh-policy.json
aws iam create-role --role-name lacrei-github-deploy-$ENV --assume-role-policy-document file:///tmp/gh-trust.json
aws iam put-role-policy --role-name lacrei-github-deploy-$ENV --policy-name deploy \
  --policy-document file:///tmp/gh-policy.json
```

✅ Evidência: `aws iam get-role --role-name lacrei-github-deploy-$ENV --query 'Role.AssumeRolePolicyDocument'`.
O `sub` precisa ser `repo:<repo>:environment:<env>`, ou seja, só esse environment assume a
role.

## Fase 5: ALB

```bash
ALB_ARN=$(aws elbv2 create-load-balancer --name lacrei-$ENV --type application \
  --subnets ${PUBLIC_SUBNETS//,/ } --security-groups $ALB_SG --query 'LoadBalancers[0].LoadBalancerArn' --output text)
TG_ARN=$(aws elbv2 create-target-group --name lacrei-$ENV-api --protocol HTTP --port 8000 \
  --vpc-id $VPC_ID --target-type ip --health-check-path /api/health/ --matcher HttpCode=200 \
  --health-check-interval-seconds 15 --healthy-threshold-count 2 \
  --query 'TargetGroups[0].TargetGroupArn' --output text)
aws elbv2 modify-target-group-attributes --target-group-arn $TG_ARN \
  --attributes Key=deregistration_delay.timeout_seconds,Value=30
```

- **Com domínio (recomendado):** emita o certificado no ACM e crie um listener 443 com
  `--certificate-arn` encaminhando para `$TG_ARN`, mais um listener 80 que redireciona para
  443.
- **Sem domínio (só para avaliação):** crie um listener 80 encaminhando para `$TG_ARN` e
  defina `vars.SECURE_SSL_REDIRECT=False`, senão a API redireciona para um HTTPS que não
  existe. Registre isso na evidência: sem TLS, não é produção.

```bash
aws elbv2 create-listener --load-balancer-arn $ALB_ARN --protocol HTTP --port 80 \
  --default-actions Type=forward,TargetGroupArn=$TG_ARN        # variante sem domínio
API_HOST=$(aws elbv2 describe-load-balancers --load-balancer-arns $ALB_ARN --query 'LoadBalancers[0].DNSName' --output text)
```

## Fase 6: imagem e primeira task definition

A imagem vem da CI: todo push na `main` publica `ghcr.io/<owner>/lacrei-saude-api:sha-<commit>`.

```bash
SHA=$(git rev-parse origin/main); TAG=sha-$SHA
ECR=$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com
aws ecr get-login-password | docker login --username AWS --password-stdin $ECR
docker pull ghcr.io/felipelima1991/lacrei-saude-api:$TAG
docker tag ghcr.io/felipelima1991/lacrei-saude-api:$TAG $ECR/lacrei-api:$TAG
docker push $ECR/lacrei-api:$TAG

export IMAGE=$ECR/lacrei-api:$TAG ALLOWED_HOSTS=$API_HOST CORS_ALLOWED_ORIGINS=https://$API_HOST \
  ASAAS_GATEWAY=mock ASAAS_API_URL=https://api-sandbox.asaas.com/v3 SECURE_SSL_REDIRECT=True
envsubst '${ENVIRONMENT} ${AWS_ACCOUNT_ID} ${AWS_REGION} ${IMAGE} ${ALLOWED_HOSTS} ${CORS_ALLOWED_ORIGINS} ${APP_SECRET_ARN} ${ASAAS_GATEWAY} ${ASAAS_API_URL} ${SECURE_SSL_REDIRECT}' \
  < infra/ecs/task-definition.json > /tmp/taskdef.json
TD_ARN=$(aws ecs register-task-definition --cli-input-json file:///tmp/taskdef.json \
  --query taskDefinition.taskDefinitionArn --output text)
```

## Fase 7: cluster, migrations e serviço

```bash
aws ecs create-cluster --cluster-name lacrei-$ENV --settings name=containerInsights,value=enabled
NET="awsvpcConfiguration={subnets=[$PRIVATE_SUBNETS],securityGroups=[$APP_SG],assignPublicIp=DISABLED}"

# Migrations numa task one-off. Deve terminar com exitCode 0.
MIG=$(aws ecs run-task --cluster lacrei-$ENV --task-definition $TD_ARN --launch-type FARGATE \
  --network-configuration "$NET" --started-by first-deploy \
  --overrides '{"containerOverrides":[{"name":"api","command":["python","manage.py","migrate","--noinput"]}]}' \
  --query 'tasks[0].taskArn' --output text)
aws ecs wait tasks-stopped --cluster lacrei-$ENV --tasks $MIG
aws ecs describe-tasks --cluster lacrei-$ENV --tasks $MIG --query 'tasks[0].containers[0].exitCode'

aws ecs create-service --cluster lacrei-$ENV --service-name lacrei-api \
  --task-definition $TD_ARN --desired-count 2 --launch-type FARGATE \
  --network-configuration "$NET" \
  --load-balancers targetGroupArn=$TG_ARN,containerName=api,containerPort=8000 \
  --health-check-grace-period-seconds 60 \
  --deployment-configuration "deploymentCircuitBreaker={enable=true,rollback=true},minimumHealthyPercent=100,maximumPercent=200"
aws ecs wait services-stable --cluster lacrei-$ENV --services lacrei-api
curl -s http://$API_HOST/api/health/      # {"status":"healthy","database":"ok","version":"<SHA>"}
```

Erros comuns: `ResourceInitializationError` costuma ser permissão de secret na execution
role, ou falta de rota para o ECR/Secrets Manager (o NAT). Uma task que para com
`ImproperlyConfigured` indica uma chave ausente no secret: é a proteção da produção
agindo. Veja `stoppedReason` com `aws ecs describe-tasks`.

## Fase 8: reconciliação agendada de pagamentos

```bash
TRUST_SCHED='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"scheduler.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam create-role --role-name lacrei-scheduler-$ENV --assume-role-policy-document "$TRUST_SCHED"
aws iam put-role-policy --role-name lacrei-scheduler-$ENV --policy-name run-reconcile --policy-document "{
  \"Version\":\"2012-10-17\",\"Statement\":[
   {\"Effect\":\"Allow\",\"Action\":\"ecs:RunTask\",\"Resource\":\"arn:aws:ecs:$AWS_REGION:$ACCOUNT_ID:task-definition/lacrei-api-$ENV:*\"},
   {\"Effect\":\"Allow\",\"Action\":\"iam:PassRole\",\"Resource\":[\"arn:aws:iam::$ACCOUNT_ID:role/lacrei-api-$ENV-execution\",\"arn:aws:iam::$ACCOUNT_ID:role/lacrei-api-$ENV-task\"]}]}"
aws scheduler create-schedule --name lacrei-$ENV-reconcile-payments \
  --schedule-expression 'rate(5 minutes)' --flexible-time-window Mode=OFF \
  --target "{\"Arn\":\"arn:aws:ecs:$AWS_REGION:$ACCOUNT_ID:cluster/lacrei-$ENV\",
    \"RoleArn\":\"arn:aws:iam::$ACCOUNT_ID:role/lacrei-scheduler-$ENV\",
    \"EcsParameters\":{\"TaskDefinitionArn\":\"arn:aws:ecs:$AWS_REGION:$ACCOUNT_ID:task-definition/lacrei-api-$ENV\",
      \"LaunchType\":\"FARGATE\",\"NetworkConfiguration\":{\"awsvpcConfiguration\":{
        \"Subnets\":[\"${PRIVATE_SUBNETS//,/\",\"}\"],\"SecurityGroups\":[\"$APP_SG\"],\"AssignPublicIp\":\"DISABLED\"}}},
    \"Input\":\"{\\\"containerOverrides\\\":[{\\\"name\\\":\\\"api\\\",\\\"command\\\":[\\\"python\\\",\\\"manage.py\\\",\\\"reconcile_payments\\\"]}]}\"}"
```

O ARN da task definition sem revisão aponta sempre para a revisão ativa mais recente:
cada deploy passa a valer também para o agendamento. **[Provável]** O formato do `Input`
(overrides do container) segue a documentação do EventBridge Scheduler para alvos ECS.
Se a task não receber o comando, confira no console, em Scheduler → schedule → Target.

✅ Evidência: depois de 5 minutos,
`aws logs filter-log-events --log-group-name /ecs/lacrei-api-$ENV --filter-pattern '"Reconciliação concluída"' --limit 3`.

## Fase 9: GitHub (deploys seguintes pelo workflow)

Em Settings → Environments, crie `staging` e `production`. Em `production`, configure
**Required reviewers**. Defina as variáveis (são *variables*, não secrets: nenhuma é
sensível):

| Variável | Valor |
|---|---|
| `AWS_REGION`, `AWS_ACCOUNT_ID` | `sa-east-1`, a conta |
| `AWS_ROLE_ARN` | `arn:aws:iam::<conta>:role/lacrei-github-deploy-<env>` |
| `ECR_REPOSITORY` | `lacrei-api` |
| `ECS_CLUSTER`, `ECS_SERVICE` | `lacrei-<env>`, `lacrei-api` |
| `ECS_SUBNETS`, `ECS_SECURITY_GROUPS` | `$PRIVATE_SUBNETS`, `$APP_SG` |
| `API_BASE_URL`, `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS` | URL do ALB ou domínio |
| `APP_SECRET_ARN` | `$APP_SECRET_ARN` |
| `ASAAS_GATEWAY`, `ASAAS_API_URL` | `mock` ou `http`; URL do sandbox ou de produção |
| `RDS_INSTANCE_ID` | `lacrei-<env>` (snapshot antes de migration de contract) |
| `SECURE_SSL_REDIRECT` | só `False` sem TLS |

Rode **Actions → lacrei-api-deploy → Run workflow** com `image_tag=sha-<commit>`.

✅ Evidência: o link do run e o resumo do job (versão anterior, versão nova, contract
sim/não).

## Fase 10: coletar a evidência

```bash
CLUSTER=lacrei-$ENV SERVICE=lacrei-api ENVIRONMENT=$ENV API_BASE_URL=http://$API_HOST \
RDS_INSTANCE_ID=lacrei-$ENV scripts/collect_aws_evidence.sh
```

O script gera `docs/evidence/aws-<data>/` com:

1. serviço ECS (status, contagem de tasks, deployments, circuit breaker e últimos eventos);
2. tasks com `healthStatus`;
3. task definition (só nomes de variáveis e origens dos secrets);
4. saúde dos targets no ALB;
5. RDS (cifrado, privado, backups);
6. smoke HTTP (health com versão, 401 sem token);
7. 20 linhas de log do CloudWatch;
8. retenção de logs;
9. scan da imagem no ECR.

O ID da conta, o sufixo dos ARNs de secret e os IPs privados saem mascarados. **Revise
antes de versionar.**

Prints do console que complementam o JSON:

- serviço ECS com 2/2 tasks *Running* e *Healthy*;
- target group com os targets *healthy*;
- log group com as linhas JSON;
- RDS com *Encryption: Enabled* e *Publicly accessible: No*.

## Fase 11: testar o rollback (evidência de que ele funciona)

1. Rollback manual: rode o workflow com o `sha-` anterior. O serviço volta, e o
   health mostra a versão antiga.
2. Circuit breaker: registre uma revisão com `DATABASE_URL` apontando para um host
   inválido (um secret de teste) e faça `update-service`. As tasks não ficam saudáveis, e o
   ECS volta sozinho. A evidência é o `01-ecs-service.json` com `rollout: FAILED` e o
   evento `circuit breaker`.

Detalhes e o caso de migration de *contract*: [`ROLLBACK_STRATEGY.md`](ROLLBACK_STRATEGY.md).

## Fase 12: destruir (evita custo)

```bash
aws scheduler delete-schedule --name lacrei-$ENV-reconcile-payments
aws ecs update-service --cluster lacrei-$ENV --service lacrei-api --desired-count 0
aws ecs delete-service --cluster lacrei-$ENV --service lacrei-api --force
aws ecs delete-cluster --cluster lacrei-$ENV
aws elbv2 delete-load-balancer --load-balancer-arn $ALB_ARN
aws elbv2 delete-target-group --target-group-arn $TG_ARN
aws rds modify-db-instance --db-instance-identifier lacrei-$ENV --no-deletion-protection --apply-immediately
aws rds delete-db-instance --db-instance-identifier lacrei-$ENV --final-db-snapshot-identifier lacrei-$ENV-final
aws secretsmanager delete-secret --secret-id lacrei/$ENV/app --recovery-window-in-days 7
# NAT Gateway e VPC: VPC → NAT gateways → Delete; depois a VPC (o maior custo é o NAT).
```
