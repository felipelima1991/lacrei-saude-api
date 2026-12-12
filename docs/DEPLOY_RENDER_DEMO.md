# Deploy de demonstração no Render (não é AWS)

> **Este deploy não substitui o deploy na AWS** descrito em [`DEPLOY_AWS.md`](DEPLOY_AWS.md).
> A conta AWS não pôde ser ativada: o cartão foi recusado na verificação de US$ 1. Para que a
> banca possa testar a API rodando de verdade, a **mesma imagem** publicada pela CI foi
> implantada no plano gratuito do Render.

**URL:** https://lacrei-saude-api-demo.onrender.com

| Recurso | URL |
|---|---|
| Health check | https://lacrei-saude-api-demo.onrender.com/api/health/ |
| Swagger UI | https://lacrei-saude-api-demo.onrender.com/api/docs/ |
| ReDoc | https://lacrei-saude-api-demo.onrender.com/api/redoc/ |
| Schema OpenAPI | https://lacrei-saude-api-demo.onrender.com/api/schema/ |

## O que roda

- **Imagem:** `ghcr.io/felipelima1991/lacrei-saude-api:sha-d6b4a32fb2e884ed881c6cde860c099632c52f2b`.
  É o mesmo artefato imutável que a CI publica no GHCR, sem rebuild.
- **Web Service:** Render, plano Free, região Ohio (US East), opção "Existing Image".
  Health check em `/api/health/`.
- **Banco:** Render PostgreSQL, plano Free, mesma região, acessado pela URL interna (rede
  privada do Render).
- **Gateway de pagamento:** `ASAAS_GATEWAY=mock`. Nenhuma chamada sai para o Asaas a partir
  desta demo. A integração real com o sandbox está evidenciada em
  [`evidence/asaas-sandbox-2026-12-11.json`](evidence/asaas-sandbox-2026-12-11.json).
- **Migrations:** aplicadas no start do container (`RUN_MIGRATIONS=True`).

## Variáveis de ambiente

Os valores dos segredos ficam só no painel do Render e não estão neste repositório.

| Variável | Origem |
|---|---|
| `DATABASE_URL` | Internal Database URL do Postgres do Render |
| `DJANGO_SECRET_KEY` | Valor aleatório gerado pelo botão *Generate* do Render |
| `FIELD_ENCRYPTION_KEYS` | Chave Fernet (32 bytes aleatórios, base64 urlsafe) gerada localmente com `RandomNumberGenerator` |
| `BLIND_INDEX_KEY` | Valor aleatório gerado pelo botão *Generate* do Render (32 caracteres) |
| `DJANGO_ALLOWED_HOSTS` | `lacrei-saude-api-demo.onrender.com` |
| `RUN_MIGRATIONS` | `True` |
| `PORT` | `8000` |
| `APP_VERSION` | `d6b4a32fb2e884ed881c6cde860c099632c52f2b` |
| `ASAAS_GATEWAY` | `mock` |

## Evidência

[`evidence/render-demo-2026-12-12.txt`](evidence/render-demo-2026-12-12.txt), coletada com
`curl`:

- `/api/health/` → **200**, com `database: ok` e `version` igual ao SHA da imagem;
- `/api/v1/patients/` sem token → **401** no formato de erro padronizado da API;
- `/api/docs/` → **200**, com HSTS, `nosniff`, `X-Frame-Options: DENY` e `Referrer-Policy`;
- login com credenciais inválidas → **401**.

## Diferenças em relação à arquitetura AWS alvo

| Aspecto | AWS (alvo, `DEPLOY_AWS.md`) | Render (esta demo) |
|---|---|---|
| Computação | ECS Fargate em subnets privadas, atrás de ALB | 1 instância Free (0,1 CPU, 512 MB), dorme quando ociosa |
| Banco | RDS privado, cifrado com KMS, snapshots | Postgres Free (256 MB), **expira em 30 dias**, sem backup |
| Segredos | Secrets Manager injetado como `secrets` | Variáveis de ambiente do painel do Render |
| Deploy | Workflow com OIDC, gate de *contract*, smoke test, rollback | Manual pelo painel |
| Logs | JSON no CloudWatch | Logs do Render |
| Jobs agendados | `reconcile_payments` no EventBridge Scheduler | Não configurado |

## Limitações do plano gratuito

- **Cold start:** depois de cerca de 15 minutos sem tráfego, o serviço hiberna. A primeira
  requisição seguinte leva aproximadamente 50 segundos.
- **Banco temporário:** o Postgres Free expira 30 dias após a criação (criado em 12/12/2026).
- **Não use dados reais.** É um ambiente de demonstração.

## Como reproduzir

1. Render → **New → Postgres**: nome `lacrei-db`, região Ohio, plano Free.
2. Render → **New → Web Service → Existing Image**: informe a imagem acima, região Ohio e
   plano Free.
3. Configure as variáveis da tabela acima e o health check path `/api/health/`.
4. Confira com `curl https://<servico>.onrender.com/api/health/`.
