# Estratégia de rollback

Um rollback é seguro quando só o código volta e o banco continua servindo aos dois códigos,
o antigo e o novo. Este documento separa esse caso, que é o comum e automático, do caso em
que o banco mudou de forma incompatível (migration de **contract**), que é raro, manual e
planejado.

## 1. Fundamentos

| Fundamento | Como está implementado |
|---|---|
| Imagens imutáveis | Toda imagem é `sha-<commit completo>`. O ECR tem `IMMUTABLE` tags, e o workflow recusa tags móveis. |
| Configuração versionada com o código | A task definition é renderizada de `infra/ecs/task-definition.json` **do mesmo commit da imagem**. Voltar um SHA volta código e configuração juntos. |
| Cada deploy é uma revisão nova da task definition | As revisões anteriores continuam registradas. Voltar uma revisão é um `update-service`. |
| Migrations antes da troca de versão | Rodam numa task one-off. Se falharem, o deploy aborta com o serviço intacto. |
| Versão observável | `/api/health/` devolve `version` (o SHA). O smoke test só aprova se quem responde é a versão nova. |
| Migrations classificadas | As de contract carregam a marca `# MIGRATION_PHASE: contract`, e o workflow as detecta (seção 3). |

## 2. Rollback de imagem/task definition (sem contract)

| Camada | Gatilho | Ação | Tempo |
|---|---|---|---|
| 1. Circuit breaker do ECS | Tasks novas não ficam saudáveis (ALB ou healthcheck do container) | O ECS volta sozinho para a revisão anterior | Automático, poucos minutos |
| 2. Workflow de deploy | Smoke test falha (health, versão ou 401 na rota protegida) | Reaplica a task definition capturada antes do deploy | Automático |
| 3. Manual pelo workflow | Bug percebido depois | Rodar `lacrei-api-deploy` com o `sha-` anterior | ~5–10 min |
| 4. Manual direto (emergência) | O GitHub fora do ar, ou pressa | `aws ecs update-service --task-definition lacrei-api-<env>:<revisão anterior>` | ~3–5 min |

Runbook da camada 4:

```bash
aws ecs list-task-definitions --family-prefix lacrei-api-$ENV --sort DESC --max-items 5
aws ecs update-service --cluster lacrei-$ENV --service lacrei-api \
  --task-definition lacrei-api-$ENV:<REVISÃO_ANTERIOR>
aws ecs wait services-stable --cluster lacrei-$ENV --services lacrei-api
curl -s https://<host>/api/health/   # "version" deve ser o SHA anterior
```

**Por que isso funciona:** migrations de *expand* (adicionar tabela, coluna nulável ou
índice) não quebram o código anterior, que simplesmente ignora o que não conhece. Voltar
a imagem não exige mexer no banco.

## 3. Rollback com migration de contract

Uma migration de **contract** remove ou muda algo de que o código anterior depende. Depois
dela, o código antigo **não funciona**, então voltar só a imagem troca um problema por uma
indisponibilidade. Nesta branch há duas:

| Migration | O que o código antigo faz e quebra |
|---|---|
| `patients/0005_cpf_protection_contract` | Faz SELECT na coluna `cpf`, que deixou de existir |
| `payments/0002_payment_state_machine` | Não conhece os status `awaiting_payment`, `pending_gateway` e `failed`, nem `external_id` nulo |

### O que o deploy faz automaticamente quando detecta contract

1. Compara as migrations **adicionadas** entre o SHA em produção e o SHA novo, procurando
   a marca `MIGRATION_PHASE: contract`. Na dúvida (SHA anterior desconhecido), trata como
   contract.
2. **Para** e exige `confirm_contract_migration=true`. Ninguém aplica um contract sem querer.
3. Tira um **snapshot do RDS** (`lacrei-<env>-pre-<run_id>`) antes das migrations.
4. Liga o circuit breaker **sem** rollback, e o passo de rollback do workflow não roda.
   Se algo falhar, o job aponta para este runbook.

### Runbook: voltar depois de um contract

A decisão vem primeiro. **Corrigir para frente** (um hotfix com a imagem nova) quase sempre é
melhor. Volte para trás só se a versão nova estiver inutilizável e sem correção rápida.

Voltar para trás exige uma **janela de manutenção curta**. Nenhum dos dois códigos serve
durante a reversão do banco: o novo precisa do esquema novo, e o antigo precisa do antigo.

```bash
# 0. Pré-condições: as chaves de criptografia continuam no secret (o reverse da 0004
#    precisa decifrar os CPFs), e existe o snapshot pré-deploy.
NEW_TD=lacrei-api-$ENV:<revisão nova>; OLD_TD=lacrei-api-$ENV:<revisão anterior>

# 1. Resolva as cobranças sem equivalente no esquema antigo (o reverse da
#    payments/0002 se recusa a rodar enquanto existirem). Depois, confira as `failed`.
aws ecs run-task ... --task-definition $NEW_TD \
  --overrides '{"containerOverrides":[{"name":"api","command":["python","manage.py","reconcile_payments","--older-than","0"]}]}'

# 2. Tire o tráfego: o serviço vai a zero tasks (o ALB responde 503).
aws ecs update-service --cluster lacrei-$ENV --service lacrei-api --desired-count 0
aws ecs wait services-stable --cluster lacrei-$ENV --services lacrei-api

# 3. Reverta as migrations com a imagem NOVA: só ela conhece as migrations a desfazer.
aws ecs run-task ... --task-definition $NEW_TD \
  --overrides '{"containerOverrides":[{"name":"api","command":["sh","-c","python manage.py migrate payments 0001 && python manage.py migrate patients 0002"]}]}'
#    O exitCode tem que ser 0. Se não for, siga para o passo 6.

# 4. Volte a imagem e o tráfego.
aws ecs update-service --cluster lacrei-$ENV --service lacrei-api \
  --task-definition $OLD_TD --desired-count 2
aws ecs wait services-stable --cluster lacrei-$ENV --services lacrei-api

# 5. Verifique: health com a versão antiga, um GET de paciente e um de pagamento.

# 6. Último recurso, se o reverse falhar: restaure o snapshot pré-deploy numa instância
#    nova (restore-db-instance-from-db-snapshot), aponte DATABASE_URL para ela e faça
#    o passo 4. Dados escritos depois do snapshot se perdem (RPO = hora do snapshot).
```

O passo 3 está testado nos dois sentidos com dados no PostgreSQL:

- `apps/patients/tests/test_cpf_migration.py`: cifra, remove a coluna em texto puro e, na
  volta, restaura cada CPF exatamente;
- `apps/payments/tests/test_state_machine.py` (`PaymentStatusMigrationTests`): converte
  os status e recusa a reversão com cobranças sem equivalente.

**Efeito colateral a registrar:** reverter a proteção do CPF devolve o CPF **em texto puro**
ao banco. É uma decisão consciente de risco LGPD, e precisa ser temporária. Reaplique a
versão nova assim que o problema for corrigido.

## 4. O caso do CPF como expand/contract

| Fase | Migration | Compatível com o código anterior? | Rollback só de imagem? |
|---|---|---|---|
| Expand | `0003`: colunas novas nuláveis; `cpf` passa a aceitar nulo | Sim | Sim |
| Backfill | `0004`: cifra e indexa as linhas existentes, idempotente | Sim | Sim |
| Contract | `0005`: remove `cpf` e torna as colunas novas obrigatórias | **Não** | **Não**: use o runbook da seção 3 |

**Como deveria ir para produção com dados reais (três releases):**

1. **Release N:** `0003` + `0004`, mais um código que grava nas duas representações
   (dual-write) e ainda lê `cpf`. Rollback só de imagem, seguro.
2. **Release N+1:** um código que lê só das colunas novas. Rode a `0004` de novo para pegar
   linhas gravadas no meio do caminho. Rollback só de imagem, seguro: a coluna antiga
   ainda existe e está preenchida.
3. **Release N+2:** `0005` (contract), quando a N+1 estiver estável. É o único passo que
   cai na seção 3, e a essa altura a N+1 já provou que não precisa da coluna antiga.

**O que esta entrega fez:** as três fases no mesmo release, porque o projeto não tem
produção com dados. O workflow trata isso como contract: confirmação explícita, snapshot e
nenhum rollback automático. Essa limitação está documentada em `docs/data-protection.md`.

## 5. Outros rollbacks

| Situação | Como voltar |
|---|---|
| Rotação da chave Fernet deu errado | A chave antiga continua em `FIELD_ENCRYPTION_KEYS` (`nova,antiga`) até o `rotate_patient_crypto --dry-run` passar. Voltar é reordenar a lista no secret e fazer `update-service --force-new-deployment`. |
| Rotação da `BLIND_INDEX_KEY` deu errado | Restaure a chave anterior no secret e rode `rotate_patient_crypto`, que recalcula os índices com ela. |
| Secret com valor errado | `aws secretsmanager put-secret-value` com o valor anterior (ou `update-secret-version-stage` para promover a versão `AWSPREVIOUS`), depois `update-service --force-new-deployment`. A produção recusa subir com chave ausente ou de dev, e o circuit breaker volta a revisão anterior. |
| Corrupção de dados | Point-in-time recovery do RDS (retenção de 7 dias) para uma instância nova, depois trocar `DATABASE_URL`. |

## 6. O que está testado e o que não está

| Item | Estado |
|---|---|
| Reversibilidade das migrations de contract, com dados | Testado (suíte) |
| Workflows de CI e deploy | `actionlint` + `shellcheck` |
| Task definition renderizada | Validada contra o schema do `RegisterTaskDefinition` (botocore) |
| Detecção de contract pelo histórico do git | Executada localmente contra o histórico real do repositório |
| Deploy, circuit breaker e rollback numa conta AWS real | **Não executado.** É a fase 11 do `docs/DEPLOY_AWS.md`, que gera a evidência. |
