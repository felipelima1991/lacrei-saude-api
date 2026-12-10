# Cobrança com split de pagamento (Asaas)

Este documento descreve como uma consulta vira uma cobrança e como o valor é dividido
entre a **plataforma** (Lacrei Saúde) e o **profissional de saúde**.

> **Status da integração:** o gateway padrão é o `MockAsaasGateway` (`ASAAS_GATEWAY=mock`),
> que simula o Asaas sem rede. O `AsaasHttpGateway` implementa as chamadas reais, mas os
> contratos da API v3 foram escritos sem acesso à documentação oficial durante o
> desenvolvimento. **Valide contra o sandbox antes de ativar `ASAAS_GATEWAY=http`.**
> Os pontos a conferir estão marcados com `[Provável]` no código.

## Checklist de validação (antes de `ASAAS_GATEWAY=http`)

O código não foi exercitado contra o Asaas real. Confira estes pontos na documentação
oficial (docs.asaas.com). Todos ficam em `apps/payments/services/asaas_service.py`,
exceto o item 5, que fica em `apps/payments/authentication.py`.

| # | O que conferir | Valor assumido no código |
|---|----------------|--------------------------|
| 1 | URL base do sandbox e de produção | `https://api-sandbox.asaas.com/v3` / `https://api.asaas.com/v3` |
| 2 | Header de autenticação da API | `access_token: <chave>` |
| 3 | Campos de `POST /customers` | `name`, `cpfCnpj`, `email`, `externalReference`, `notificationDisabled` |
| 4 | Campos de `POST /payments` e do split | `customer`, `billingType`, `value`, `dueDate`, `description`, `externalReference`, `split[].walletId`, `split[].percentualValue` (números, não strings) |
| 5 | Header do token do webhook | `asaas-access-token` |
| 6 | Nomes dos eventos e campo `id` do evento | `PAYMENT_CONFIRMED`, `PAYMENT_RECEIVED`, `PAYMENT_OVERDUE`, `PAYMENT_REFUNDED`, `PAYMENT_DELETED` |

Depois, no sandbox: cadastrar um profissional com o `walletId` de uma subconta,
cobrar uma consulta e confirmar o pagamento pelo painel para disparar o webhook.

## Modelo de divisão

- A conta Asaas **emissora** da cobrança é a da plataforma.
- O split envia `100 - ASAAS_PLATFORM_FEE_PERCENT` % para a carteira (`walletId`) do
  profissional. O restante fica na conta emissora: essa é a taxa da plataforma.
- O Asaas desconta a própria tarifa **antes** de aplicar o percentual. Por isso a API
  devolve valores `estimated_*`, calculados sobre o valor bruto.
- O percentual vigente é **copiado para o `Payment`** no momento da cobrança. Mudar a taxa
  depois não reescreve cobranças passadas.

Exemplo com taxa de 10% e consulta de R$ 199,99:

| Parte        | Percentual | Estimado (bruto) |
|--------------|-----------:|-----------------:|
| Profissional |     90,00% |        R$ 179,99 |
| Plataforma   |     10,00% |         R$ 20,00 |

A parte da plataforma é calculada por subtração: as duas parcelas sempre somam exatamente
o total, sem centavo perdido em arredondamento.

## Fluxo de cobrança (sem transação aberta durante o HTTP)

A cobrança é uma máquina de estados. A chamada ao Asaas acontece **fora** de qualquer
transação de banco; antes e depois dela há uma transação curta (milissegundos). A view
também fica fora do `ATOMIC_REQUESTS`, que de outra forma envolveria a requisição inteira
numa transação (`ManagesOwnTransactionsMixin`).

```mermaid
stateDiagram-v2
    [*] --> pending_gateway: reserva (transação curta)
    pending_gateway --> awaiting_payment: Asaas criou (ou a reconciliação achou)
    pending_gateway --> pending_gateway: timeout/5xx — lease liberado,<br/>a próxima tentativa procura antes de criar
    pending_gateway --> failed: Asaas recusou (4xx) ou<br/>a reconciliação não achou
    failed --> pending_gateway: nova tentativa (revalida a consulta)
    awaiting_payment --> confirmed: webhook
    awaiting_payment --> received: webhook
    awaiting_payment --> overdue: webhook
    confirmed --> received: webhook
    received --> refunded: webhook
    awaiting_payment --> cancelled: webhook
```

```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente da API
    participant API as Lacrei API
    participant DB as PostgreSQL
    participant A as Asaas

    C->>API: POST /api/v1/appointments/{id}/charge/
    rect rgb(235, 245, 255)
    Note over API,DB: Transação 1 (curta)
    API->>DB: SELECT consulta FOR UPDATE
    alt Já tem cobrança resolvida
        API-->>C: 200 (cobrança existente)
    else Tentativa em andamento (lease no futuro)
        API-->>C: 202 (pending_gateway)
    else Não pode ser cobrada
        API-->>C: 422
    else Nova, retomada ou nova tentativa após failed
        API->>DB: Payment = pending_gateway, attempt+1, lease = agora + 90 s
    end
    end
    Note over API,A: Sem transação e sem lock
    opt Retomada (a tentativa anterior pode ter criado a cobrança)
        API->>A: GET /payments?externalReference={id da consulta}
    end
    opt Paciente sem cliente Asaas
        API->>A: POST /customers
        API->>DB: UPDATE paciente SET customer WHERE customer = '' (o primeiro vence)
    end
    API->>A: POST /payments {externalReference, split}
    alt Sucesso
        rect rgb(235, 245, 255)
        API->>DB: Transação 2: external_id, invoice_url, awaiting_payment
        end
        API-->>C: 201
    else Timeout / 5xx / rede (ambíguo)
        API->>DB: libera o lease; status segue pending_gateway; last_error
        API-->>C: 502 (repetir é seguro)
    else 4xx (recusado: nada foi criado)
        API->>DB: failed + códigos de erro
        API-->>C: 502
    end
```

Garantias e como cada uma é testada (`apps/payments/tests/test_state_machine.py`):

| Garantia | Mecanismo | Teste |
|---|---|---|
| Nenhuma transação nem lock durante o HTTP | Transações curtas no serviço; view fora do `ATOMIC_REQUESTS` | O gateway confere `connection.in_atomic_block` e outra conexão trava a consulta com `NOWAIT` durante a chamada |
| Timeout não cobra duas vezes | Retomada procura por `externalReference` antes de criar | Resposta perdida → 502 → nova requisição → 201 com **uma** cobrança no provedor |
| Duas requisições simultâneas não chamam o provedor duas vezes | Lock curto na reserva + lease | 6 threads → 1 `create_charge` (`test_concurrency.py`); lease ativo → 202 sem chamar o provedor |
| Processo morto no meio não trava a cobrança para sempre | Lease expira; a próxima requisição ou o `reconcile_payments` retoma | Lease vencido → retomada sem cobrança duplicada |
| Tentativa atrasada não sobrescreve a mais nova | Cada tentativa tem número; gravações conferem o número | `_mark_failed` com tentativa antiga não muda nada |
| Webhook antes da resposta do provedor | Webhook liga o evento pela `externalReference` | Webhook aplica `received`; resposta atrasada não regride o status |
| Duas cobranças no provedor (lease estourado) | Mantém a primeira e registra `payment_duplicate_at_gateway` (ERROR) para ação manual | Teste dedicado |

### Reconciliação (`python manage.py reconcile_payments`)

Resolve cobranças presas em `pending_gateway` há mais de 120 s (`--older-than`). Para cada
uma, consulta o Asaas pelo `externalReference`: se encontrar, a cobrança vira
`awaiting_payment`; se não encontrar, vira `failed` e pode ser cobrada de novo. **Nunca
cria cobranças**: decidir cobrar é de quem pediu, não de um job. Usa
`SELECT ... FOR UPDATE SKIP LOCKED` e respeita o lease, então rodar duas instâncias ao
mesmo tempo é seguro. Na AWS, o comando roda como tarefa agendada do ECS (EventBridge
Scheduler, a cada 5 minutos).

## Fluxo de confirmação (webhook)

```mermaid
sequenceDiagram
    autonumber
    participant A as Asaas
    participant API as Lacrei API
    participant DB as PostgreSQL

    A->>API: POST /api/v1/webhooks/asaas/<br/>header asaas-access-token
    alt Token ausente ou inválido
        API-->>A: 401
    else Token válido
        API->>DB: INSERT WebhookEvent(event_id) único
        alt Evento já processado
            API-->>A: 200 {result: duplicate}
        else Evento novo
            API->>DB: SELECT Payment FOR UPDATE
            Note over API,DB: Status só avança:<br/>OVERDUE atrasado não desfaz RECEIVED
            API->>DB: UPDATE status
            API-->>A: 200 {result: applied}
        end
    end
```

O webhook responde **200 também para eventos ignorados ou de cobranças desconhecidas**.
Uma resposta de erro faria o Asaas reenviar o mesmo evento repetidamente.

## Mapeamento de eventos

| Evento Asaas `[Provável]` | Status local |
|---------------------------|--------------|
| `PAYMENT_CONFIRMED`       | `confirmed`  |
| `PAYMENT_RECEIVED`        | `received`   |
| `PAYMENT_OVERDUE`         | `overdue`    |
| `PAYMENT_REFUNDED`        | `refunded`   |
| `PAYMENT_DELETED`         | `cancelled`  |

## Decisões e limitações conhecidas

- **Idempotência em quatro camadas:** o lock curto na reserva, o `OneToOne` entre
  `Payment` e `Appointment` no banco, o lease da tentativa e o `externalReference` enviado
  ao Asaas, que permite reconciliar depois de um timeout.
- **Por que lease e não fila (outbox + SQS/Celery)?** A cobrança precisa devolver a URL da
  fatura na mesma requisição, e o volume não justifica uma fila. A máquina de estados já
  tem o que um outbox daria: a intenção gravada antes do efeito externo, a retomada e a
  reconciliação. Se a cobrança passar a ser assíncrona, o worker reaproveita
  `_register_at_gateway` sem mudanças.
- **Limite do lease:** `PAYMENT_GATEWAY_LEASE_SECONDS` (padrão 90) precisa ser maior que a
  duração máxima das chamadas ao provedor. Se uma tentativa passar do lease, outra pode
  começar em paralelo. Nesse caso há duas cobranças no Asaas, e o sistema mantém a
  primeira e alerta com o log `payment_duplicate_at_gateway`.
- **Cliente duplicado no Asaas.** Duas cobranças simultâneas de consultas diferentes do
  mesmo paciente podem criar dois clientes no Asaas. O banco fica com um só (UPDATE
  condicional) e registra o log `asaas_customer_race`. A correção completa é buscar o
  cliente por `externalReference` antes de criar.
- **CPF:** só é enviado ao Asaas (TLS, corpo do POST). Nunca vai para log, query string
  nem resposta da API.
