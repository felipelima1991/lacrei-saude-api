# Proteção do CPF em repouso

O CPF do paciente é o único documento que a API coleta. Ela precisa dele de volta (o Asaas
exige o CPF para criar o cliente e cobrar), então hash puro não basta. Ela também precisa
de unicidade e de busca exata, e isso um texto cifrado com IV aleatório não oferece. Por
isso são dois mecanismos, com chaves separadas e guardadas fora do banco.

| Coluna | Conteúdo | Para quê |
|---|---|---|
| `cpf_encrypted` (`text`, NOT NULL) | Token Fernet (AES-128-CBC + HMAC-SHA256, IV aleatório) | Ler o CPF de volta: envio ao Asaas e exibição mascarada |
| `cpf_hash` (`varchar(64)`, NOT NULL, **UNIQUE**) | HMAC-SHA256 de `"patient.cpf:<11 dígitos>"` | Unicidade no banco e busca exata, sem o CPF |

A coluna `cpf` em texto puro deixou de existir (migration `0005`).

Código: [`apps/core/crypto.py`](../apps/core/crypto.py) e
[`apps/patients/models.py`](../apps/patients/models.py). No model, `cpf` é uma property: o
setter cifra e indexa, o getter decifra. O resto do código (serializer, serviço de
pagamento, admin) não sabe que o dado está cifrado.

## Por que Fernet e não AES-GCM direto

Os dois são criptografia autenticada: um texto cifrado adulterado é recusado, não
decifrado em lixo. Fernet vem pronto na biblioteca `cryptography`, com formato,
versionamento e IV definidos, e `MultiFernet` resolve a rotação de chaves. Com AES-GCM
direto, a aplicação teria de gerenciar o nonce, cujo reúso com a mesma chave quebra a
confidencialidade. Para um campo de 11 dígitos, a diferença de desempenho é irrelevante.

## Modelo de ameaça: o que isso protege e o que não protege

| Cenário | Protegido? |
|---|---|
| Dump ou backup do banco vaza, snapshot do RDS compartilhado por engano, réplica de leitura exposta | **Sim.** Sem as chaves, `cpf_encrypted` não é legível e `cpf_hash` não pode ser recalculado. |
| Alguém com acesso só ao banco tenta descobrir se um CPF conhecido está cadastrado | **Sim.** O HMAC tem chave: sem ela, não dá para calcular o índice de um CPF candidato. |
| Vazamento do banco **e** da `BLIND_INDEX_KEY` | **Não.** O CPF tem só ~10⁹ valores válidos: com a chave, a força bruta do índice leva minutos. Por isso a chave do HMAC é tão sensível quanto a do Fernet, e as duas ficam separadas. |
| Aplicação comprometida (RCE, credencial do container) | **Não.** A aplicação tem as chaves por desenho. Aqui a defesa é outra: autorização por objeto, menor privilégio na IAM e logs. |
| CPF em respostas, listagens, logs e URLs | Tratado à parte: write-only na API, mascarado no detalhe, busca só por `POST` (nunca `?cpf=`), logs sem corpo e sem query string. |

A criptografia em repouso do RDS (KMS) continua ligada. Ela cobre o disco e os snapshots,
mas não protege contra quem tem uma conexão SQL válida. A criptografia por campo cobre esse
caso.

## Configuração das chaves

| Variável | Formato | Gerar com |
|---|---|---|
| `FIELD_ENCRYPTION_KEYS` | Uma ou mais chaves Fernet, separadas por vírgula. A primeira cifra; todas decifram. | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `BLIND_INDEX_KEY` | Texto aleatório com 32 caracteres ou mais | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |

- **Produção** (`config.settings.prod`) se recusa a iniciar sem as duas chaves, com uma
  chave de dev/teste (elas estão no repositório) ou com `BLIND_INDEX_KEY` curta. Isso é
  testado em `apps/core/tests/test_crypto.py` e no smoke test da CI.
- **Na AWS**, as duas chaves ficam no Secrets Manager e entram na task definition como
  `secrets` (nunca em `environment`). Veja `docs/DEPLOY_AWS.md`.
- **Dev e testes** usam chaves fixas e públicas, para que `docker compose up` funcione sem
  configuração.
- **Perder a chave Fernet é perder os CPFs.** O backup das chaves precisa de uma política
  própria, separada do backup do banco. Um backup do banco acompanhado das chaves anula a
  proteção.

## Rotação de chaves

Comando: `python manage.py rotate_patient_crypto [--batch-size 500] [--dry-run]`. Ele
processa em lotes, cada lote numa transação curta com `SELECT ... FOR UPDATE`. É idempotente.

**Chave Fernet (sem indisponibilidade):**

1. Coloque a chave nova na frente: `FIELD_ENCRYPTION_KEYS=nova,antiga`. Faça o deploy. A
   partir daqui, gravações novas usam a nova e as antigas continuam legíveis.
2. Rode `rotate_patient_crypto`. Isso recifra tudo com a chave nova.
3. Rode `rotate_patient_crypto --dry-run`. Ele precisa terminar sem erro, o que confirma
   que tudo decifra.
4. Remova a chave antiga: `FIELD_ENCRYPTION_KEYS=nova`. Faça o deploy.

**Chave do blind index (exige janela):** o HMAC não é reversível, então o índice novo só
pode ser calculado a partir do CPF decifrado. Entre trocar a chave e terminar o comando, a
busca e a checagem de unicidade comparam a chave nova contra índices antigos. Por isso:
coloque os endpoints de pacientes em manutenção, troque `BLIND_INDEX_KEY`, rode
`rotate_patient_crypto` e libere o tráfego. Só troque essa chave se houver suspeita de
vazamento.

## Migration: expand → backfill → contract

| Fase | Migration | O que faz | Compatível com o código anterior? |
|---|---|---|---|
| Expand | `0003_cpf_protection_expand` | Cria `cpf_encrypted` e `cpf_hash` (nuláveis) e torna `cpf` nulável | Sim: o código antigo só lê e grava `cpf` |
| Backfill | `0004_cpf_protection_backfill` | Cifra e indexa em lotes de 500 as linhas ainda sem `cpf_hash` (idempotente) | Sim |
| Contract | `0005_cpf_protection_contract` | Remove `cpf` e torna as colunas novas NOT NULL | **Não:** o código antigo faz SELECT em `cpf` |

As três são reversíveis. O teste `apps/patients/tests/test_cpf_migration.py` aplica as três
no PostgreSQL com dados reais e confere três coisas: os CPFs ficam cifrados, a coluna em
texto some, e o caminho de volta restaura cada CPF exatamente.

**Limitação, sem rodeio:** as três fases estão no mesmo release. Entre a task de migração
aplicar a `0005` e o ECS terminar de trocar as tasks antigas, as tasks com o código antigo
erram nas rotas de pacientes. Como o projeto ainda não tem dados de produção, é aceitável
aqui. Com tráfego real, o caminho é separar em releases:

1. **Release N:** `0003` + `0004`, mais código que grava nas duas representações
   (dual-write) e ainda lê de `cpf`.
2. **Release N+1:** código que lê só das colunas novas. Rodar a `0004` de novo pega as
   linhas gravadas entre o backfill e o deploy.
3. **Release N+2:** `0005` (contract), quando nenhuma task antiga estiver rodando.

Os rollbacks de código e de banco, e em que ordem fazê-los, estão em
[`ROLLBACK_STRATEGY.md`](ROLLBACK_STRATEGY.md). O ponto principal: para voltar a uma imagem
anterior à `0005`, reverta as migrations primeiro
(`python manage.py migrate patients 0002`, com as chaves ainda configuradas) e só depois
troque a imagem.

## Busca por CPF

`POST /api/v1/patients/search-by-cpf/` com o corpo `{"cpf": "529.982.247-25"}`.

- Só para admin (403 para os demais perfis, inclusive para o próprio paciente).
- O CPF vai no corpo, nunca na URL. Um `GET` com `?cpf=` responde 405.
- A busca é exata, pelo blind index. Busca parcial (prefixo, "contém") é impossível por
  desenho, e isso é intencional.
- Limite de taxa próprio, `cpf_search`: 10 por minuto por usuário em produção. Isso
  dificulta usar o endpoint para enumerar CPFs.
- A resposta é o cadastro com `cpf_masked`; o CPF completo nunca sai.

## Como validar

```bash
# Testes da proteção (cripto, guarda de produção, busca, rotação e migrations)
DJANGO_SETTINGS_MODULE=config.settings.test poetry run python manage.py test \
  apps.core.tests.test_crypto apps.patients.tests.test_cpf_protection \
  apps.patients.tests.test_cpf_migration

# No banco (local ou RDS): nenhuma coluna com o CPF em texto
psql "$DATABASE_URL" -c "\d patients_patient"     # cpf_encrypted, cpf_hash e índice UNIQUE
psql "$DATABASE_URL" -c "SELECT left(cpf_encrypted, 12), left(cpf_hash, 12) FROM patients_patient LIMIT 3"
```
