# mi-nginx — atualização em lote da imagem nginx nos Dockerfiles (GitLab)

Script que atualiza a imagem `nginx` nos Dockerfiles de uma lista de projetos GitLab, usando apenas a API REST (sem `git clone`).

| Branch | Tipo de commit | Esteira CI/CD |
|---|---|---|
| `master` (configurável) | commit normal | **dispara** |
| demais branches ativas | mensagem com `[skip ci]` | **não dispara** |

- Funciona com GitLab auto-gerenciado e certificado auto-assinado (verificação TLS desativada e warnings suprimidos).
- **Dry-run por padrão**: nada é commitado sem `--apply`.
- Idempotente: branches/arquivos que já estão com a imagem nova são ignorados.

## Requisitos

- Python 3.9+
- Token de acesso pessoal (PAT) do GitLab com scope `api`
- O usuário do token precisa de permissão de **push** nas branches (inclusive na `master`, se protegida: Maintainer ou liberado em *Allowed to push*)

## Instalação

```bash
cd /Users/fandrade/mi-nginx
python3 -m venv .venv
.venv/bin/pip install requests
```

## Configuração

### Variáveis de ambiente

```bash
export GITLAB_URL=https://gitlab.suaempresa.local
export GITLAB_TOKEN=glpat-xxxxxxxxxxxxxxxx
```

### CSV de projetos

Arquivo com uma coluna `project`, contendo o path completo (com namespace) ou o ID numérico:

```csv
project
grupo/subgrupo/app-a
grupo/app-b
12345
```

## Uso

### 1. Dry-run (recomendado primeiro)

```bash
.venv/bin/python update_nginx.py \
  --csv repos.csv \
  --new-image registry.local/base/nginx:1.27.3-alpine
```

Mostra o que seria alterado e gera `relatorio.csv`. Nada é commitado.

### 2. Aplicar

```bash
.venv/bin/python update_nginx.py \
  --csv repos.csv \
  --new-image registry.local/base/nginx:1.27.3-alpine \
  --apply
```

## Opções

| Opção | Descrição | Padrão |
|---|---|---|
| `--csv` | CSV com a lista de projetos (obrigatório) | — |
| `--new-image` | Imagem nova completa, com tag (obrigatório) | — |
| `--apply` | Efetiva os commits | dry-run |
| `--main-branch` | Branch cujo commit dispara a esteira | `master` |
| `--main-only` | Atualiza só a branch principal | desligado |
| `--active-days N` | Só branches com commit nos últimos N dias (0 = todas) | `0` |
| `--exclude-branch REGEX` | Ignora branches que casem com a regex | — |
| `--match REGEX` | Regex do nome da imagem (sem tag) a ser substituída | `(^\|/)nginx(-unprivileged)?$` |
| `--prod-env REGEX` | Regex complementar ao `tier=production` do GitLab, para nomes tratados como produção | `prod`, `production`, `prd`, `producao` (e variações como `production-x`) |
| `--stale-days N` | Ignora environment de produção com deploy mais de N dias mais antigo que o mais recente (0 = desliga) | `30` |
| `--ignore-env REGEX` | Ignora environments por nome | — |
| `--on-drift skip\|warn` | Master ≠ produção: `skip` não commita na master, `warn` só avisa | `skip` |
| `--skip-prod-check` | Desliga a validação com produção | desligado |
| `--message` | Mensagem do commit (`{image}` é substituído) | `fix: atualiza imagem nginx para {image}` |
| `--report` | Arquivo do relatório | `relatorio.csv` |

Exemplo típico — só branches com atividade nos últimos 90 dias, ignorando `release/*`:

```bash
.venv/bin/python update_nginx.py --csv repos.csv \
  --new-image registry.local/base/nginx:1.27.3-alpine \
  --active-days 90 --exclude-branch '^release/' --apply
```

## Validação contra produção

Antes de commitar na `master`, o script confere se ela é a mesma versão que está em produção, já que o commit dispara a esteira e implantaria tudo que ainda não foi entregue.

1. **Environments de produção:** os que têm `tier = production` no GitLab (definido por `deployment_tier:` no `.gitlab-ci.yml` ou deduzido do nome) **ou** cujo nome case com `--prod-env`.
2. **Legados:** environment cujo último deploy é mais de `--stale-days` (padrão 30) dias mais antigo que o deploy mais recente entre os de produção é ignorado (referência anterior a uma atualização). O mais recente nunca é ignorado. Também dá para ignorar por nome com `--ignore-env`.
3. **Ativo-ativo:** todos os environments ativos precisam estar no **mesmo SHA** entre si e igual ao HEAD da `master`.
4. Qualquer divergência, ou ausência de environment/deploy de produção, gera `PROD-DIVERGENTE` e **nada é commitado na master** do projeto (com `--on-drift warn` só avisa). O detalhe informa quantos commits a master tem a mais e quantos a produção tem fora dela.

O log mostra uma linha por environment avaliado:

```
PROD-ENV      | env=prod-dc1 tier=production detectado-por=tier | deploy 2026-11-20 10:00 sha=aaaaaaaa ref=master
PROD-ENV      | env=prod-dc2 tier=production detectado-por=tier | deploy 2026-11-20 10:05 sha=aaaaaaaa ref=master
PROD-IGNORADO | env=prod-antigo ... | legado: 679 dias mais antigo que o deploy mais recente (--stale-days 30)
PROD-OK       | master aaaaaaaa == produção em 2 environment(s): prod-dc1, prod-dc2
```

As demais branches não passam pela validação (o commit delas leva `[skip ci]`). Pré-requisito: o pipeline precisa registrar deploys no GitLab (`environment:` no `.gitlab-ci.yml`). Sem isso o projeto tem a master pulada; use `--skip-prod-check` para ignorar a validação.

## O que é alterado

Em cada branch, o script procura `Dockerfile*` e `*.dockerfile` em qualquer pasta e troca a imagem das linhas `FROM` cujo nome seja `nginx` ou `nginx-unprivileged`, com ou sem registry, tag ou digest:

```dockerfile
FROM nginx:1.19-alpine AS web                  ->  FROM registry.local/base/nginx:1.27.3-alpine AS web
FROM --platform=linux/amd64 nginx:1.19         ->  FROM --platform=linux/amd64 registry.local/base/nginx:1.27.3-alpine
FROM registry.x:5000/lib/nginx@sha256:abc...   ->  FROM registry.local/base/nginx:1.27.3-alpine
FROM nginxinc/nginx-unprivileged:1.25          ->  FROM registry.local/base/nginx:1.27.3-alpine
```

**Não é alterado:** `FROM scratch`, imagens com outro nome (ex.: `nginx-exporter`), `FROM` com variável (`FROM ${BASE}/nginx:1`, registrado como `AVISO`), `COPY --from=nginx:...`, `docker-compose` e `.gitlab-ci.yml`.

## Relatório

`relatorio.csv` (e saída no terminal) com as colunas `projeto, branch, arquivo, status, detalhe`:

| Status | Significado |
|---|---|
| `ALTERAR` | Linha(s) que serão/foram trocadas, com antes → depois |
| `DRY-RUN` | Commit que seria feito (indica se dispara esteira ou usa `[skip ci]`) |
| `COMMIT` | Commit realizado (detalhe = SHA curto) |
| `AVISO` | `FROM` com variável, precisa de tratamento manual |
| `SKIP` | Projeto arquivado ou branch inativa |
| `PROD-ENV` | Environment de produção avaliado (nome, tier, motivo da detecção, data, SHA) |
| `PROD-IGNORADO` | Environment descartado (legado, `--ignore-env` ou sem deploy), com o motivo |
| `PROD-OK` / `PROD-DIVERGENTE` | Resultado final da validação da master contra produção |
| `ERRO` | Falha de leitura/commit (ex.: HTTP 403 em branch protegida) |

Um erro em um projeto não interrompe o lote.

## Pontos de atenção

- **`[skip ci]` e merge requests:** também suprime pipelines de MR nas branches atualizadas. Quando a branch for mergeada na `master`, a esteira roda normalmente.
- **Branch protegida:** HTTP 403 no relatório indica falta de permissão de push do token.
- **Segurança TLS:** a verificação do certificado está sempre desativada. Rode de dentro da rede interna, pois o token trafega sem validação do servidor.
- **Aviso `NotOpenSSLWarning`:** vem do Python do macOS (LibreSSL), é inofensivo. Pode ser silenciado com `PYTHONWARNINGS=ignore`.
- **Revisão:** sempre confira o dry-run e o `relatorio.csv` antes de rodar com `--apply`.
