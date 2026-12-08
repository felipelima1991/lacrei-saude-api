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

## Fluxo de cobrança

```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente da API
    participant API as Lacrei API
    participant DB as PostgreSQL
    participant A as Asaas

    C->>API: POST /api/v1/appointments/{id}/charge/ {billing_type, due_date}
    API->>DB: SELECT ... FOR UPDATE (consulta)
    Note over API,DB: Lock: requisições simultâneas<br/>esperam e não cobram em dobro
    alt Consulta já tem cobrança
        API-->>C: 200 OK (cobrança existente)
    else Não pode ser cobrada
        API-->>C: 422 (gratuita, não agendada,<br/>profissional sem carteira)
    else Primeira cobrança
        opt Paciente sem asaas_customer_id
            API->>A: POST /customers {name, cpfCnpj, email}
            A-->>API: {id: cus_...}
            API->>DB: salva asaas_customer_id no paciente
        end
        API->>A: POST /payments {customer, value, dueDate,<br/>externalReference=id da consulta,<br/>split: [{walletId, percentualValue: 90}]}
        A-->>API: {id: pay_..., status: PENDING, invoiceUrl}
        API->>DB: INSERT Payment (snapshot do split)
        API-->>C: 201 Created {invoice_url, split estimado}
    end
```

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

- **Idempotência em três camadas:** o lock na linha da consulta, o `OneToOne` entre
  `Payment` e `Appointment` no banco e o `externalReference` enviado ao Asaas (permite
  reconciliar após um timeout).
- **Chamada externa dentro da transação.** O lock é mantido durante a chamada ao Asaas
  (timeout de 10 s). Isso é aceitável no volume atual e evita cobrança em dobro. Em escala,
  o próximo passo seria um *outbox*: gravar a intenção de cobrança e processá-la de forma
  assíncrona (Celery/SQS) com retry.
- **Timeout é ambíguo.** Se o Asaas não responder, a cobrança pode ter sido criada do lado
  dele. A API devolve 502 e não grava nada. Antes de tentar de novo, a reconciliação deve
  buscar pelo `externalReference` (id da consulta). Isso ainda não está implementado.
- **Falha após criar o cliente.** Se a criação da cobrança falhar, a transação desfaz o
  `asaas_customer_id` salvo, e a próxima tentativa cria outro cliente no Asaas. O efeito é
  só um cliente duplicado do lado do Asaas. A correção é buscar o cliente por
  `cpfCnpj` antes de criar.
- **CPF:** só é enviado ao Asaas (TLS, corpo do POST). Nunca vai para log, query string
  nem resposta da API.
