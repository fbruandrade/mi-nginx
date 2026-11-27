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
| `--message` | Mensagem do commit (`{image}` é substituído) | `chore: atualiza imagem nginx para {image}` |
| `--report` | Arquivo do relatório | `relatorio.csv` |

Exemplo típico — só branches com atividade nos últimos 90 dias, ignorando `release/*`:

```bash
.venv/bin/python update_nginx.py --csv repos.csv \
  --new-image registry.local/base/nginx:1.27.3-alpine \
  --active-days 90 --exclude-branch '^release/' --apply
```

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
| `ERRO` | Falha de leitura/commit (ex.: HTTP 403 em branch protegida) |

Um erro em um projeto não interrompe o lote.

## Pontos de atenção

- **`[skip ci]` e merge requests:** também suprime pipelines de MR nas branches atualizadas. Quando a branch for mergeada na `master`, a esteira roda normalmente.
- **Branch protegida:** HTTP 403 no relatório indica falta de permissão de push do token.
- **Segurança TLS:** a verificação do certificado está sempre desativada. Rode de dentro da rede interna, pois o token trafega sem validação do servidor.
- **Aviso `NotOpenSSLWarning`:** vem do Python do macOS (LibreSSL), é inofensivo. Pode ser silenciado com `PYTHONWARNINGS=ignore`.
- **Revisão:** sempre confira o dry-run e o `relatorio.csv` antes de rodar com `--apply`.
