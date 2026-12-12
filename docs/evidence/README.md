# Evidências

| Item | Evidência | Status |
|---|---|---|
| Lint, migrações, testes (309), cobertura 99%, OpenAPI | `local-validation-2026-12-12.txt` + CI verde no GitHub Actions (commit 27404d1) | Verificado |
| CPF cifrado no banco (sem texto claro, índice UNIQUE no hash) | Teste `apps/patients/tests/test_cpf_protection.py` + smoke test da imagem Docker na CI | Verificado |
| Nenhuma transação/lock aberto durante HTTP ao gateway | `apps/payments/tests/test_state_machine.py` (TransactionTestCase com sonda NOWAIT) | Verificado |
| Asaas Sandbox real | Script pronto: `scripts/validate_asaas_sandbox.py` (ver `docs/asaas-sandbox.md`) | **Não executado**: depende de chave de sandbox |
| Deploy real ECS/Fargate + RDS | Runbook `docs/DEPLOY_AWS.md` + `scripts/collect_aws_evidence.sh` | **Não executado**: sem conta AWS paga; nenhuma evidência foi simulada |
