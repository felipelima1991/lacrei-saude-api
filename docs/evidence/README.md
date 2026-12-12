# Evidências

| Item | Evidência | Status |
|---|---|---|
| Lint, migrações, testes (309), cobertura 99%, OpenAPI | `local-validation-2026-12-12.txt` + CI verde no GitHub Actions (commit 27404d1) | Verificado |
| CPF cifrado no banco (sem texto claro, índice UNIQUE no hash) | Teste `apps/patients/tests/test_cpf_protection.py` + smoke test da imagem Docker na CI | Verificado |
| Nenhuma transação/lock aberto durante HTTP ao gateway | `apps/payments/tests/test_state_machine.py` (TransactionTestCase com sonda NOWAIT) | Verificado |
| Asaas Sandbox real (`api-sandbox.asaas.com/v3`) | `asaas-sandbox-2026-12-11.json`, gerado por `scripts/validate_asaas_sandbox.py` em 11/12/2026 | **8 de 9 passos OK contra o sandbox real**: cria cliente, cria e consulta cobrança, busca por externalReference, 400 sem retry, resposta perdida retomada sem cobrança dupla (1 cobrança no gateway, 2 tentativas), webhook (token errado 401, aplicado, duplicata), limpeza. O passo 1 (chave inválida → 401) falhou por causa do ambiente: o proxy de rede injeta a chave real em toda requisição ao sandbox, então a chave inválida nunca chegou ao Asaas. Esse comportamento é coberto pelos testes unitários (`test_asaas_gateway.py`). Split não testado (sem segunda conta). |
| Deploy real ECS/Fargate + RDS | Runbook `docs/DEPLOY_AWS.md` + `scripts/collect_aws_evidence.sh` | **Não executado**: sem conta AWS paga; nenhuma evidência foi simulada |
| Deploy de demonstração no Render (**não é AWS**), mesma imagem `sha-d6b4a32` | `render-demo-2026-12-12.txt` + [`docs/DEPLOY_RENDER_DEMO.md`](../DEPLOY_RENDER_DEMO.md) | **Verificado em 12/12/2026**: health 200 (`database: ok`, versão = SHA da imagem), 401 sem token, Swagger 200 com headers de segurança. Plano Free: cold start de cerca de 50 s, banco expira em 30 dias, gateway `mock` |
