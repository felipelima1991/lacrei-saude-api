# Validação da integração no sandbox do Asaas

## O que já foi conferido, e como

| Item | Situação | Fonte |
|---|---|---|
| URL base do sandbox: `https://api-sandbox.asaas.com/v3` | Conferido | Documentação oficial (autenticação e sandbox). `sandbox.asaas.com/api/v3` **não** aparece na documentação: `sandbox.asaas.com` é só o painel web. |
| URL de produção: `https://api.asaas.com/v3` | Conferido | Documentação oficial |
| Chave no header `access_token`; `User-Agent` obrigatório para contas criadas a partir de 13/06/2024 | Conferido | Documentação; o gateway envia os dois |
| Prefixo da chave: `$aact_hmlg_` (sandbox) e `$aact_prod_` (produção) | Conferido | Documentação; a produção recusa subir com chave de outro ambiente |
| Formato de erro `{"errors": [{"code": ...}]}` e 401 com chave inválida | **Observado no sandbox** | Resposta real: `401` com `invalid_access_token_format` |
| Filtro `externalReference` em `GET /payments`, resposta com `data[]`, campo `deleted` | Conferido | Documentação (list payments) |
| Split: `split[].walletId` e `split[].percentualValue` | Conferido | Documentação (create payment) |
| Webhook: header `asaas-access-token`, token de 32 a 255 caracteres, `id` do evento no topo, entrega "pelo menos uma vez" | Conferido | Documentação (eventos e webhooks) |
| Chave de idempotência para POST | **Não existe** na documentação | Por isso POST não é repetido às cegas (veja abaixo) |
| 429 sem `Retry-After`; "não repita imediatamente" | Conferido | Documentação (limites da API) |
| Criar cliente, cobrança, split, consulta e reconciliação com chave real | **Pendente: exige a chave do sandbox** | `scripts/validate_asaas_sandbox.py` |

Um bug real apareceu nessa verificação. As chaves do Asaas começam com `$`, e o
`django-environ` trata todo valor iniciado por `$` como referência a outra variável. A
chave virava uma string vazia sem nenhum aviso. Agora `ASAAS_API_KEY` e
`ASAAS_WEBHOOK_TOKEN` são lidos direto de `os.environ`, e há um teste de regressão para isso.

## Política de timeouts e retry

| Situação | O que acontece | Por quê |
|---|---|---|
| `GET` com timeout, erro de rede ou 5xx | Até `ASAAS_MAX_RETRIES` (2) repetições, com backoff exponencial e jitter (0,5 s, 1 s) | Leitura é idempotente |
| `POST` em que a conexão nem abriu (`ConnectError`, `ConnectTimeout`) | Repete | Nada chegou ao Asaas |
| `POST` com timeout de leitura ou 5xx | **Não repete.** A cobrança fica `pending_gateway`, e a próxima tentativa procura por `externalReference` antes de criar | O Asaas pode ter criado a cobrança e não tem chave de idempotência |
| 429 | Não repete; erro marcado como repetível (`rate_limited`) | A documentação pede para não repetir em seguida |
| 401 | Não repete; código `invalid_api_key` | Configuração errada; repetir não resolve |
| 4xx de validação | Não repete; cobrança vira `failed` com os códigos do Asaas | Nada foi criado |

Timeouts configuráveis: `ASAAS_TIMEOUT_SECONDS` (10) e `ASAAS_CONNECT_TIMEOUT_SECONDS` (5).
O pior caso de uma tentativa, com busca, cliente e cobrança, fica abaixo de
`PAYMENT_GATEWAY_LEASE_SECONDS` (90).

## Como rodar a validação (gera a evidência)

Pré-requisitos:

1. Conta no sandbox (https://sandbox.asaas.com). A chave fica em Integrações → Chave de
   API e começa com `$aact_hmlg_`.
2. Para testar o split: uma **segunda** conta do sandbox, ou uma subconta. Copie o `walletId`
   dela (em `GET /v3/myAccount`, ou na tela da subconta). Sem isso, o script testa tudo menos
   o split, e o relatório registra `"split_tested": false`.
3. PostgreSQL local com as migrations aplicadas (`docker compose up -d db` e
   `python manage.py migrate`).

```bash
export DJANGO_SETTINGS_MODULE=config.settings.dev
export DATABASE_URL=postgres://lacrei:lacrei-local-only@localhost:5432/lacrei
read -rs ASAAS_API_KEY && export ASAAS_API_KEY   # cola a chave sem ela ir para o histórico
poetry run python scripts/validate_asaas_sandbox.py \
  --wallet-id "<walletId da subconta>" \
  --output docs/evidence/asaas-sandbox-$(date +%F).json
```

O script **se recusa** a rodar com URL ou chave de produção. Ele cria um cliente e
cobranças de R$ 10,00, verifica os nove passos listados no topo do arquivo e, no fim,
remove do sandbox as cobranças que criou. O JSON de evidência não tem a chave, o CPF nem o
e-mail: só ids do sandbox, status HTTP, códigos de erro e tempos. Revise o arquivo antes de
versioná-lo.

Os nove passos:

1. Chave inválida → 401, sem repetir.
2. Cria o cliente, com CPF sintético válido.
3. Cria a cobrança, com split se houver `--wallet-id`.
4. Consulta a cobrança pelo id.
5. Busca a cobrança pela `externalReference`.
6. Erro de validação → 400, não repetível.
7. **Ponta a ponta pelo `PaymentService`:** a cobrança é criada no Asaas, mas a resposta
   "se perde". A API responde 502 e a cobrança fica `pending_gateway`. A nova tentativa
   acha a cobrança pela `externalReference`, e o Asaas fica com **uma** cobrança só.
8. Webhook (local): token errado → 401; evento aplicado; reentrega → `duplicate`.
9. Limpeza.

## Webhook real (entrega feita pelo Asaas)

O passo 8 testa o endpoint localmente. Para a entrega de verdade, o Asaas precisa de uma URL
pública, como a do ALB depois do deploy (`docs/DEPLOY_AWS.md`), ou um túnel temporário:

1. No painel do sandbox, abra Integrações → Webhooks e informe a URL
   `https://<host>/api/v1/webhooks/asaas/`.
2. Use como token de autenticação o mesmo valor de `ASAAS_WEBHOOK_TOKEN` (de 32 a 255
   caracteres, sem espaços).
3. Escolha os eventos de cobrança: `PAYMENT_CONFIRMED`, `PAYMENT_RECEIVED`,
   `PAYMENT_OVERDUE`, `PAYMENT_REFUNDED` e `PAYMENT_DELETED`.
4. Crie uma cobrança pela API e, no painel do sandbox, confirme o pagamento.
5. Para a evidência, colete três coisas: a linha `asaas_webhook` com `result: applied` no
   CloudWatch, a cobrança com `status: received` em `GET /api/v1/payments/{id}/`, e a fila
   de webhooks do painel mostrando a entrega com resposta 200.
