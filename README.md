# Lacrei Saúde: API de Consultas Médicas

[![CI](https://github.com/felipelima1991/lacrei-saude-api/actions/workflows/lacrei-api-ci.yml/badge.svg)](https://github.com/felipelima1991/lacrei-saude-api/actions/workflows/lacrei-api-ci.yml)
![Python](https://img.shields.io/badge/python-3.13-blue)
![Django](https://img.shields.io/badge/django-5.2%20LTS-0c4b33)
![Cobertura](https://img.shields.io/badge/cobertura-99%25-brightgreen)

API RESTful para gerenciar profissionais de saúde, pacientes, consultas e cobranças com
split de pagamento, feita para o desafio técnico de voluntariado da Lacrei Saúde.
O foco é segurança de dados sensíveis e inclusão da comunidade LGBTQIAPN+.

**Em 2 minutos:** `docker compose up`, `seed_demo` e Swagger em
`http://localhost:8000/api/docs/` ([passo a passo](#como-rodar)).

**Demo no ar (Render, não é AWS):** [Swagger](https://lacrei-saude-api-demo.onrender.com/api/docs/)
· [health](https://lacrei-saude-api-demo.onrender.com/api/health/). Plano gratuito: a primeira
requisição depois de um período ocioso leva cerca de 50 s ([detalhes](#deploy-de-demonstração-render-não-é-aws)).

## Sumário

- [Destaques](#destaques)
- [Decisões de domínio](#decisões-de-domínio)
- [Arquitetura](#arquitetura)
- [Endpoints](#endpoints)
- [Como rodar](#como-rodar)
- [Testes](#testes)
- [Segurança](#segurança)
- [Autorização por objeto (BOLA/IDOR)](#autorização-por-objeto-bolaidor)
- [Pagamentos com split (Asaas)](#pagamentos-com-split-asaas)
- [CI/CD, deploy na AWS e rollback](#cicd-deploy-na-aws-e-rollback)
- [ADR e troubleshooting (diário de bordo)](#adr-e-troubleshooting-diário-de-bordo)
- [Limitações e melhorias propostas](#limitações-e-melhorias-propostas)

## Destaques

- **Nome social como identificador principal** de profissionais e pacientes.
- **CPF cifrado no banco e write-only na API:** criptografia Fernet por campo, mais um
  blind index HMAC com `UNIQUE` para unicidade e busca exata. Não existe coluna com o CPF
  em texto. A API recebe o CPF, mas nunca o devolve inteiro
  ([detalhes](docs/data-protection.md)).
- **Erros 100% em JSON** num formato único, inclusive 404 e 500 fora do DRF.
- **Sem agendamento duplo nem cobrança dupla sob concorrência**, garantido no banco e
  testado com threads reais. Nenhuma transação fica aberta durante a chamada ao Asaas, e
  depois de um timeout a cobrança é recuperada sem ser duplicada.
- **Autorização por objeto (BOLA/IDOR):** admin, profissional e paciente só leem e alteram
  o que lhes pertence, com 52 testes de acesso indevido (GET, PUT, PATCH e DELETE em
  registros de terceiros).
- **309 testes, 99% de cobertura (branch)**. Cada bug encontrado durante o
  desenvolvimento virou um teste de regressão, e a suíte foi validada por mutação
  (12 de 12 bugs reintroduzidos foram detectados; na autorização, 8 de 8).
- **Pipeline com rollback em três camadas** e imagens imutáveis por SHA.

## Decisões de domínio

| Decisão | Motivo |
|---|---|
| `social_name` é o identificador das pessoas; não existe campo "nome civil" | É o nome pelo qual a pessoa escolhe ser chamada. Dado que não é coletado não pode vazar (LGPD, art. 6º, III: minimização). |
| `notes` (observações clínicas) só aparece no detalhe da consulta | É dado pessoal sensível de saúde (LGPD, art. 5º, II). Listagens não precisam dele. |
| CPF do paciente é write-only e imutável | Só o gateway de pagamento precisa dele. Mudá-lo dessincronizaria o cliente no Asaas. |
| CPF cifrado por campo + blind index | Um dump do banco não expõe CPFs, e a unicidade continua garantida pelo banco ([docs/data-protection.md](docs/data-protection.md)). |
| Sem filtro `?cpf=`; busca só por `POST` e só para admin | Query strings acabam em logs de ALB e CDN, fora do controle da aplicação. |
| Consulta tem `status` (`scheduled`, `completed`, `cancelled`) | Cancelar libera o horário; só consultas agendadas podem ser cobradas. |
| `price` em Decimal; 0 = consulta gratuita | Dinheiro nunca em float. Consultas gratuitas existem e não geram cobrança. |

## Arquitetura

```mermaid
flowchart LR
    Client[Cliente / Frontend] -->|HTTPS + JWT| ALB[ALB]
    ALB --> API[Django + DRF<br/>gunicorn, ECS Fargate]
    Asaas[Asaas] -->|webhook + token| ALB
    API -->|ORM| DB[(PostgreSQL 16<br/>RDS)]
    API -->|httpx| Asaas
    API -->|logs JSON| CW[CloudWatch]
```

Cada app Django é um contexto de domínio. As dependências apontam num só sentido:
`payments` → `appointments` → `professionals` / `patients` → `core`.

```
lacrei-saude-api/
├── apps/
│   ├── core/            # modelo base (UUID), sanitização, erros, logs, healthcheck, OpenAPI
│   ├── professionals/   # profissionais de saúde
│   ├── patients/        # pacientes (cadastro mínimo)
│   ├── appointments/    # consultas
│   └── payments/        # cobrança e split
│       └── services/
│           ├── asaas_service.py    # integração com o Asaas (único lugar que conhece a API dele)
│           └── payment_service.py  # regras de negócio de cobrança e webhook
├── config/settings/     # base, dev, test, prod (12-factor, tudo via variáveis de ambiente)
├── docs/asaas-split.md  # fluxo de pagamento, diagramas e checklist do Asaas
├── docker/entrypoint.sh
├── Dockerfile           # multi-stage: builder -> dev -> runtime (não-root)
└── docker-compose.yml
```

**Stack:** Python 3.13, Django 5.2 LTS, Django REST Framework, SimpleJWT, PostgreSQL 16,
drf-spectacular, Poetry, Ruff, Coverage.py, Docker, GitHub Actions.

## Endpoints

Todas as rotas de `/api/v1/` exigem `Authorization: Bearer <token>`, exceto as de
autenticação e o webhook (que usa o próprio token). A documentação interativa fica em
`/api/docs/` (Swagger), `/api/redoc/` e `/api/schema/`, todas públicas.

| Método | Rota | Descrição |
|---|---|---|
| `GET` | `/api/health/` | Healthcheck da aplicação e do banco (público) |
| `POST` | `/api/v1/auth/token/` | Obtém `access` (15 min) e `refresh` (limite de 5 tentativas/min) |
| `POST` | `/api/v1/auth/token/refresh/` | Renova o `access` (com rotação do `refresh`) |
| `GET` `POST` | `/api/v1/professionals/` | Lista (filtros `social_name`, `profession`) e cadastra |
| `GET` `PUT` `PATCH` `DELETE` | `/api/v1/professionals/{id}/` | Detalha, atualiza e remove (409 se houver consultas) |
| `GET` | `/api/v1/professionals/{id}/appointments/` | **Consultas de um profissional** |
| `GET` `POST` | `/api/v1/patients/` | Lista (sem CPF) e cadastra |
| `GET` `PUT` `PATCH` `DELETE` | `/api/v1/patients/{id}/` | Detalha (CPF mascarado), atualiza e remove |
| `POST` | `/api/v1/patients/search-by-cpf/` | Busca exata por CPF no corpo (admin, limite de 10/min) |
| `GET` `POST` | `/api/v1/appointments/` | Lista (filtros `professional_id`, `patient_id`, `status`, `date_after`, `date_before`) e agenda |
| `GET` `PUT` `PATCH` `DELETE` | `/api/v1/appointments/{id}/` | Detalha, atualiza e remove |
| `POST` | `/api/v1/appointments/{id}/charge/` | Gera a cobrança com split (idempotente) |
| `GET` | `/api/v1/payments/`, `/api/v1/payments/{id}/` | Consulta cobranças (somente leitura) |
| `POST` | `/api/v1/webhooks/asaas/` | Recebe eventos do Asaas |

A busca de consultas por profissional funciona das duas formas pedidas no desafio:
`GET /api/v1/professionals/{id}/appointments/` e `GET /api/v1/appointments/?professional_id={id}`.

Formato de erro, igual em todas as rotas:

```json
{
  "error": {
    "status_code": 400,
    "code": "validation_error",
    "message": "Dados inválidos.",
    "details": {"date": ["A consulta deve ser agendada para uma data futura."]}
  }
}
```

## Como rodar

### Com Docker (recomendado)

Pré-requisito: Docker com Compose v2.

```bash
cp .env.example .env
# Gere uma chave e coloque em DJANGO_SECRET_KEY no .env:
python -c "import secrets; print(secrets.token_urlsafe(64))"

docker compose up --build
```

Em outro terminal, crie dados de demonstração e um usuário por perfil:

```bash
docker compose exec api python manage.py seed_demo --password 'Escolha-Uma-Senha!'
```

Abra `http://localhost:8000/api/docs/`, faça `POST /api/v1/auth/token/` com um dos
usuários abaixo e a senha escolhida, clique em **Authorize** e cole o `access`.

| Usuário | Perfil | O que enxerga |
|---|---|---|
| `demo` | admin | Tudo |
| `maria`, `rafael` | profissional | A própria agenda e os próprios pacientes (só nome social) |
| `alex`, `bia` | paciente | O próprio cadastro, as próprias consultas e cobranças |

Para ver o isolamento: entre como `alex` e tente abrir uma consulta da `bia` (404).

Para validar a imagem de produção localmente (gunicorn, usuário não-root, settings de
produção) na porta 8001:

```bash
docker compose --profile prod up --build api-prod
```

### Sem Docker (Poetry)

Pré-requisitos: Python 3.13, Poetry 2 e um PostgreSQL 16 acessível.

```bash
poetry install
cp .env.example .env   # ajuste DATABASE_URL para o seu Postgres (ex.: host localhost)
poetry run python manage.py migrate
poetry run python manage.py seed_demo
poetry run python manage.py runserver
```

### Variáveis de ambiente principais

| Variável | Para que serve |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.dev`, `.test` ou `.prod` |
| `DJANGO_SECRET_KEY` | Obrigatória. Nunca versionada. |
| `DATABASE_URL` | Conexão com o Postgres |
| `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS` | Listas explícitas, sem curinga |
| `ASAAS_GATEWAY` | `mock` (padrão, sem rede) ou `http` |
| `ASAAS_PLATFORM_FEE_PERCENT` | Percentual retido pela plataforma (padrão 10) |
| `ASAAS_WEBHOOK_TOKEN` | Token do webhook. Vazio = webhook recusa tudo. |
| `FIELD_ENCRYPTION_KEYS` | Chaves Fernet do CPF (a primeira cifra; todas decifram). Obrigatória em produção. |
| `BLIND_INDEX_KEY` | Chave do HMAC do blind index (32+ caracteres). Obrigatória em produção. |

A lista completa e comentada está em [`.env.example`](.env.example).

## Testes

```bash
# Com Docker
docker compose exec -e DJANGO_SETTINGS_MODULE=config.settings.test api \
  sh -c "coverage run manage.py test && coverage report"

# Com Poetry
DJANGO_SETTINGS_MODULE=config.settings.test poetry run coverage run manage.py test
poetry run coverage report
```

O build falha abaixo de 85% de cobertura (`fail_under`). A suíte roda contra PostgreSQL,
não SQLite, porque depende de recursos do banco (constraint parcial e `SELECT ... FOR UPDATE`).

| Área | O que é coberto |
|---|---|
| CRUD e regras | Todos os endpoints, filtros, paginação, validações, `PROTECT` (409) |
| Autenticação | JWT obrigatório em todas as rotas protegidas, token inválido, refresh com rotação, limite de tentativas no login |
| Controle de acesso (BOLA/IDOR) | Cada perfil tentando GET, PUT, PATCH e DELETE em pacientes, profissionais, consultas e cobranças de terceiros (404/403), regras por campo, ausência de enumeração |
| XSS e SQL injection | Payloads com tags, handlers, entidades codificadas e duplamente codificadas; SQLi em filtros e no corpo |
| LGPD | CPF ausente de respostas, listagens, schema e logs; observações fora das listagens |
| CPF em repouso | Nenhum CPF em texto no banco (SQL direto), adulteração e chave desconhecida recusadas, rotação de chaves, guarda de produção contra chave ausente ou de dev, busca por CPF (admin, 405 com query string, limite de taxa), migrations expand/backfill/contract ida e volta com dados |
| Concorrência | 8 agendamentos simultâneos geram 1 consulta; 6 cobranças simultâneas geram 1 chamada ao provedor (`TransactionTestCase` + threads) |
| Pagamentos | Split com centavos exatos, idempotência, webhook (token, duplicatas, eventos fora de ordem, evento antes da resposta do provedor) |
| Máquina de estados da cobrança | Nenhuma transação nem lock durante o HTTP (verificado com `NOWAIT` de outra conexão), resposta perdida recuperada sem cobrança dupla, recusa → `failed` → nova tentativa, lease, tentativa atrasada sem efeito, `reconcile_payments`, migration de status ida e volta |
| Gateway Asaas | Payload, headers, erros 4xx/5xx, timeout e ausência de dados pessoais no log, com `httpx.MockTransport` |
| Documentação | Schema OpenAPI válido, formato de erro em todas as operações |

**Validação por mutação:** cada bug corrigido no desenvolvimento foi reintroduzido, um por
vez, para confirmar que algum teste falha. Os 12 foram detectados.

## Segurança

| Risco (OWASP Top 10 2021) | Mitigação |
|---|---|
| A01 Controle de acesso | JWT obrigatório por padrão. Autorização por objeto em todos os recursos (veja a seção seguinte). UUID como chave primária impede enumeração por sequência. |
| A02 Falhas criptográficas | HSTS, redirecionamento para HTTPS e cookies `Secure` em produção. CPF cifrado por campo (Fernet) com blind index HMAC; produção não sobe sem chaves próprias. Segredos só por variável de ambiente. Hash de senha padrão do Django (PBKDF2). |
| A03 Injeção | Somente ORM, sem SQL cru. Texto livre sanitizado com `nh3` (veja ADR-02). Apenas JSON é aceito (formulários dão 415). |
| A04 Design inseguro | Constraint parcial no banco contra agendamento duplo; lock e `OneToOne` contra cobrança dupla; webhook fecha quando o token não está configurado. |
| A05 Configuração | `check --deploy` sem warnings no CI; CORS com origens explícitas; Browsable API só em dev; container não-root; docs sem CDN de terceiros. |
| A07 Autenticação | Access token de 15 min, refresh com rotação, limite de 5 tentativas/min no login, comparação do token do webhook em tempo constante. |
| A09 Logs e monitoramento | Log de acesso em JSON com `request_id`, sem corpo, query string, token, CPF ou e-mail. IP truncado (/24). Falhas de autenticação em WARNING. |

Headers enviados em todas as respostas: `X-Frame-Options: DENY`,
`X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`,
`Cross-Origin-Opener-Policy: same-origin`.

## Autorização por objeto (BOLA/IDOR)

UUID dificulta adivinhar IDs, mas não é controle de acesso. O controle vem de duas
camadas, em [`apps/core/permissions.py`](apps/core/permissions.py):

1. **Escopo (`get_queryset` → `visible_to(user)`):** define o que o usuário pode *saber
   que existe*. Fora do escopo, a resposta é **404**, igual a um ID inexistente: não há
   como descobrir se um registro de terceiro existe.
2. **Ação (permissões do DRF e regras de campo no serializer):** define o que o usuário
   pode *fazer* com o que vê. Ação proibida: **403**.

Perfis: **admin** (`is_staff`), **profissional** (usuário vinculado a um `Professional`) e
**paciente** (usuário vinculado a um `Patient`). Só o admin vincula contas.

| Recurso | Ver | Criar | Editar | Excluir |
|---|---|---|---|---|
| Profissionais | Todos os autenticados (diretório para agendar); carteira Asaas só o dono e o admin | Admin | O próprio ou admin | Admin |
| Pacientes | Admin: todos. Paciente: a si. Profissional: quem atende, só id e nome social | Admin | O próprio ou admin | Admin |
| Consultas | Só as partes e o admin | Admin; paciente para si (sem valor); profissional na própria agenda | As partes, com regras por campo | Admin (as partes cancelam pelo status) |
| Cobranças | Só as partes da consulta e o admin | As partes ou admin | — | — |

Regras por campo em consultas: só o admin transfere a consulta para outra pessoa; valor
e status "realizada" são do profissional; o paciente remarca, anota e cancela. Um ID de
paciente fora do escopo recebe o mesmo 400 de um ID inexistente.

Ações exclusivas de admin (criar e excluir cadastros, excluir consultas) respondem 403
antes de buscar o registro, para qualquer ID: a resposta não depende de o registro existir.

Testes em `apps/*/tests/test_access_control.py`: dois "mundos" isolados (profissional A
atende paciente A; B atende B), e cada perfil de um mundo tenta ler, alterar e apagar o
outro. Removendo cada proteção, uma de cada vez, a suíte falha (8 de 8).

## Pagamentos com split (Asaas)

`POST /api/v1/appointments/{id}/charge/` cria o cliente no Asaas (na primeira cobrança do
paciente) e uma cobrança com split: o percentual do profissional vai para a carteira dele
(`asaas_wallet_id`) e o restante fica com a plataforma. A chamada é idempotente: repeti-la
devolve a mesma cobrança. O status é atualizado pelo webhook.

Nenhuma transação de banco fica aberta durante a chamada ao Asaas. A cobrança passa por
`pending_gateway` → `awaiting_payment` (ou `failed`), com transações curtas antes e depois
do HTTP. Depois de um timeout, repetir a requisição é seguro: a nova tentativa procura a
cobrança no Asaas pelo `externalReference` antes de criar outra. O comando
`reconcile_payments` resolve as cobranças que ficaram pendentes.

Fluxos, diagramas de sequência e decisões: [`docs/asaas-split.md`](docs/asaas-split.md).

> **Transparência sobre o estado da integração.** O gateway padrão é um **mock**
> (`ASAAS_GATEWAY=mock`), então a API funciona por completo sem conta no Asaas. Os
> contratos do gateway HTTP foram conferidos na documentação oficial, e a autenticação e o
> formato de erro foram observados no sandbox. O fluxo completo com uma chave real (cliente,
> cobrança com split, reconciliação e webhook) é validado por
> [`scripts/validate_asaas_sandbox.py`](scripts/validate_asaas_sandbox.py), que gera um JSON
> de evidência. Veja [`docs/asaas-sandbox.md`](docs/asaas-sandbox.md).

## CI/CD, deploy na AWS e rollback

### Integração contínua ([`lacrei-api-ci.yml`](.github/workflows/lacrei-api-ci.yml))

Em todo push e pull request:

1. **Lint:** `ruff check` e `ruff format --check`, com a versão travada no `poetry.lock`.
2. **Testes:** PostgreSQL 16 como service container; migrations em dia com os models;
   `check --deploy` com as settings de produção; schema OpenAPI validado; testes com
   cobertura mínima de 85%.
3. **Imagem:** build da imagem de runtime e smoke test (healthcheck, usuário não-root,
   401 sem token, assets do Swagger servidos).
4. **Publicação** (só na `main`): imagem no GHCR com tag imutável `sha-<commit>`.

O Dependabot abre PRs semanais para dependências Python, imagem base e actions.

### Deploy ([`lacrei-api-deploy.yml`](.github/workflows/lacrei-api-deploy.yml))

Disparado manualmente, escolhendo o ambiente (`staging` ou `production`) e a tag
`sha-<commit>`. Produção exige aprovação manual (GitHub Environments). A autenticação na
AWS usa OIDC, sem chaves estáticas.

```mermaid
flowchart LR
    A[main: CI verde] --> B[Imagem sha-abc no GHCR]
    B -->|deploy manual| C[Staging]
    C -->|aprovação| D[Produção]
```

Etapas: promove a imagem do GHCR para o ECR (mesmo digest, sem rebuild), detecta
migrations de *contract*, renderiza a task definition versionada
([`infra/ecs/task-definition.json`](infra/ecs/task-definition.json), do mesmo commit da
imagem), roda as migrations numa task one-off, atualiza o serviço ECS e faz um smoke test.
O smoke test confere saúde, a **versão** (SHA) que respondeu e o 401 na rota protegida.

Infraestrutura alvo: ECS Fargate em subnets privadas atrás de um ALB (health check em
`/api/health/`), RDS PostgreSQL privado e cifrado (KMS), um secret JSON por ambiente no
Secrets Manager (injetado como `secrets` na task definition, nunca em `environment`), logs
JSON no CloudWatch e `reconcile_payments` agendado pelo EventBridge Scheduler. As políticas
IAM de menor privilégio estão em [`infra/iam/`](infra/iam/).

**Passo a passo para subir e gerar evidência real** (CloudWatch, status do ECS, healthcheck
e saídas da CLI sanitizadas por [`scripts/collect_aws_evidence.sh`](scripts/collect_aws_evidence.sh)):
[`docs/DEPLOY_AWS.md`](docs/DEPLOY_AWS.md).

### Estratégia de rollback

| Camada | Gatilho | Ação |
|---|---|---|
| 1. Circuit breaker do ECS | Novas tasks não ficam saudáveis | O ECS volta sozinho para a versão anterior |
| 2. Workflow de deploy | Smoke test (saúde, versão ou 401) falha | Reaplica a task definition anterior |
| 3. Manual | Problema percebido depois | Deploy com o `sha-` anterior, ou `update-service` para a revisão anterior |

**Exceção: migration de contract** (marcada com `MIGRATION_PHASE: contract`). Voltar só
a imagem subiria código incompatível com o banco. O workflow detecta a migration, exige
confirmação, tira um snapshot do RDS e desliga os rollbacks automáticos. A volta segue um
runbook: migrations primeiro, imagem depois. Detalhes, com o CPF como caso real de
expand/backfill/contract: [`docs/ROLLBACK_STRATEGY.md`](docs/ROLLBACK_STRATEGY.md).

> Os workflows passam no `actionlint` e no `shellcheck`, e a task definition renderizada
> passa na validação do schema oficial da API do ECS. **O deploy ainda não foi executado
> numa conta AWS real:** a evidência sai da execução do `docs/DEPLOY_AWS.md`.

### Deploy de demonstração (Render, não é AWS)

A conta AWS não pôde ser ativada (cartão recusado na verificação de US$ 1). Para a API
poder ser testada rodando de verdade, a **mesma imagem** publicada pela CI
(`sha-d6b4a32…`, sem rebuild) foi implantada no plano gratuito do Render, com PostgreSQL
gerenciado na rede privada e o gateway de pagamento em modo `mock`.

- **URL:** https://lacrei-saude-api-demo.onrender.com
  ([Swagger](https://lacrei-saude-api-demo.onrender.com/api/docs/) ·
  [health](https://lacrei-saude-api-demo.onrender.com/api/health/))
- **Evidência:** [`docs/evidence/render-demo-2026-12-12.txt`](docs/evidence/render-demo-2026-12-12.txt):
  health 200 com `database: ok` e versão igual ao SHA, 401 sem token, headers de segurança.
- **Diferenças em relação à arquitetura alvo e limitações** (cold start, banco Free que
  expira em 30 dias, sem rollback automático): [`docs/DEPLOY_RENDER_DEMO.md`](docs/DEPLOY_RENDER_DEMO.md).

Isso **não** conta como evidência do deploy ECS/Fargate. Esse deploy continua pendente,
com o runbook pronto.

## ADR e troubleshooting (diário de bordo)

### Decisões de arquitetura

**ADR-01: UUID como chave primária.** IDs sequenciais permitem enumerar registros
(`/patients/1`, `/patients/2`...). UUID v4 elimina isso e permite gerar o ID fora do banco,
o que ajuda em integrações como o `externalReference` do Asaas. Custo: índices maiores,
irrelevante neste volume.

**ADR-02: `nh3` em vez de `bleach`.** O `bleach` está obsoleto desde 2023. O `nh3`
(Rust, recomendado pelos próprios mantenedores do bleach) é o substituto. A API guarda
**texto puro**: toda tag é removida.

**ADR-03: `on_delete=PROTECT` nas consultas.** Consulta é registro histórico, clínico e
financeiro. Com `CASCADE`, apagar um profissional apagaria em silêncio o histórico de
atendimentos de todos os pacientes dele. Com `PROTECT`, a API responde 409 e obriga a
tratar as consultas antes.

**ADR-04: integridade garantida no banco, não só na aplicação.** A checagem de horário
ocupado no serializer dá uma mensagem amigável, mas duas requisições simultâneas passam
por ela ao mesmo tempo. Uma `UniqueConstraint` parcial (`professional + date` quando
`status = scheduled`) barra a segunda no banco, e a API responde 409.

**ADR-05: Ruff em vez de Flake8 + Black + isort.** Uma ferramenta, uma configuração e
execução em milissegundos. As regras de segurança do bandit (`S`) entram no mesmo lint.

**ADR-06: gateway de pagamento atrás de uma interface.** O domínio conhece só a interface
`PaymentGateway`. O mock permite desenvolver e testar sem conta no provedor, e trocar de
provedor ou corrigir um campo da API do Asaas não afeta o resto do código.

**ADR-07: settings divididos e 12-factor.** `base`, `dev`, `test` e `prod`, com toda
configuração sensível vinda de variáveis de ambiente (`django-environ`).

### Problemas encontrados e resolvidos

| # | Problema | Causa | Solução |
|---|---|---|---|
| 1 | Com o banco fora, o healthcheck devolvia 500 em HTML, não 503 em JSON | `ATOMIC_REQUESTS` abre a transação antes da view; o erro de conexão escapava do `try` | Healthcheck fora das transações automáticas (`non_atomic_requests`) |
| 2 | `"Rua A & B"` era gravado como `"Rua A &amp; B"` | `nh3.clean` escapa entidades | Remover tags e desfazer o escape em loop até o texto estabilizar |
| 3 | 404 com `code: "error"` e mensagem vazia | O handler lia o `Http404` original, que o DRF converte internamente | Traduzir `Http404` e `PermissionDenied` antes de montar o erro |
| 4 | Horário duplicado retornava "Os campos professional, date devem criar um set único." | O DRF gera um validador automático a partir da constraint | Desligar o validador automático e validar com mensagem clara |
| 5 | Cada erro 4xx aparecia 2 a 3 vezes no log | Middleware, `django.request` e gunicorn registravam o mesmo evento | Middleware como fonte única; `django.request` só para 5xx; gunicorn sem access log |
| 6 | Webhook com token errado respondia 403 com `code: authentication_failed` | O DRF só responde 401 quando a autenticação anuncia o header `WWW-Authenticate` | Classe de autenticação dedicada para o webhook |
| 7 | Swagger abria em branco em produção | gunicorn não serve arquivos estáticos | WhiteNoise, com compressão e cache `immutable` |
| 8 | A biblioteca `httpx` registrava a URL completa de cada chamada | Log em nível INFO por padrão | Logger do `httpx` em WARNING: um futuro `?cpfCnpj=` não vaza para o log |
| 9 | `dev.py` e `test.py` alteravam os dicionários de `base.py` | `import *` copia a referência, não o dicionário | `copy.deepcopy` antes de alterar |

## Limitações e melhorias propostas

- **Autocadastro:** hoje só o admin cria cadastros e vincula contas. Um fluxo de cadastro
  de paciente com verificação de e-mail é o próximo passo de produto.
- **Integração Asaas real:** rodar a [validação no sandbox](docs/asaas-sandbox.md) com
  uma chave real e versionar a evidência, e buscar o cliente por `externalReference` antes
  de criar.
- **Cobrança assíncrona:** hoje a cobrança é síncrona (devolve a fatura na hora), com lease
  e reconciliação. Em escala, um worker (SQS/Celery) reaproveitaria o mesmo serviço.
- **Chaves do CPF na aplicação:** quem compromete o container tem as chaves. O próximo
  nível é cifrar com uma data key do KMS (envelope encryption), auditando cada uso no
  CloudTrail.
- **Auditoria:** trilha de quem alterou o quê (por exemplo, `django-simple-history`).
- **Observabilidade:** métricas e tracing (OpenTelemetry) além dos logs estruturados.
