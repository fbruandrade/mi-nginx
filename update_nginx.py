#!/usr/bin/env python3
"""
Atualiza a imagem nginx nos Dockerfiles de uma lista de projetos GitLab.

- Branch principal (default: master): commit normal  -> dispara a esteira CI/CD.
- Demais branches ativas:             commit com [skip ci] -> NÃO dispara esteira.
- Usa só a API REST (sem git clone). TLS não verificado (GitLab self-signed).
- Dry-run por padrão: nada é commitado sem --apply.

Env:  GITLAB_URL (ex: https://gitlab.minhaempresa.local)   GITLAB_TOKEN (PAT com scope api)
CSV:  coluna "project" (path com namespace, ex: grupo/sub/app, ou ID numérico)
"""
import argparse, csv, os, re, sys, time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

FROM_RE = re.compile(r"^(?P<pre>[ \t]*FROM[ \t]+(?:--\S+[ \t]+)*)(?P<img>\S+)(?P<post>.*)$",
                     re.IGNORECASE | re.MULTILINE)
DOCKERFILE_RE = re.compile(r"(^|/)(Dockerfile[^/]*|[^/]+\.[Dd]ockerfile)$")


def rewrite(content, new_image, name_re):
    """Retorna (novo_conteudo, [(antes, depois)], [avisos])."""
    changes, warns = [], []

    def sub(m):
        img = m.group("img")
        if img.lower() == "scratch":
            return m.group(0)
        base = img.split("@")[0]
        last = base.rsplit("/", 1)[-1]
        path = base[: len(base) - len(last) + len(last.split(":")[0])]  # sem tag
        if not name_re.search(path):
            return m.group(0)
        if "$" in img:
            warns.append(f"FROM com variável não alterado: {img}")
            return m.group(0)
        if img == new_image:
            return m.group(0)
        changes.append((img, new_image))
        return f"{m.group('pre')}{new_image}{m.group('post')}"

    return FROM_RE.sub(sub, content), changes, warns


class GL:
    def __init__(self, url, token, retries=3):
        self.api = url.rstrip("/") + "/api/v4"
        self.s = requests.Session()
        self.s.verify = False                      # certificado self-signed
        self.s.headers["PRIVATE-TOKEN"] = token
        self.retries = retries

    def req(self, method, path, **kw):
        for i in range(self.retries):
            r = self.s.request(method, self.api + path, timeout=60, **kw)
            if r.status_code == 429:
                time.sleep(int(r.headers.get("Retry-After", 5)))
                continue
            return r
        return r

    def pages(self, path, **params):
        params.setdefault("per_page", 100)
        page = 1
        while page:
            r = self.req("GET", path, params={**params, "page": page})
            r.raise_for_status()
            yield from r.json()
            page = r.headers.get("X-Next-Page") or None


def process_project(gl, proj, args, name_re, new_image, since):
    pid = quote(proj, safe="") if not proj.isdigit() else proj
    r = gl.req("GET", f"/projects/{pid}")
    if r.status_code != 200:
        return [(proj, "-", "-", "ERRO", f"projeto: HTTP {r.status_code}")]
    info = r.json()
    if info.get("archived"):
        return [(proj, "-", "-", "SKIP", "projeto arquivado")]
    pid = info["id"]
    rows = []

    for b in gl.pages(f"/projects/{pid}/repository/branches"):
        branch = b["name"]
        is_main = branch == args.main_branch
        if not is_main:
            if args.main_only:
                continue
            if args.exclude_branch and re.search(args.exclude_branch, branch):
                continue
            cdate = datetime.fromisoformat(b["commit"]["committed_date"].replace("Z", "+00:00"))
            if since and cdate < since:
                rows.append((proj, branch, "-", "SKIP", "branch inativa"))
                continue

        tree = gl.pages(f"/projects/{pid}/repository/tree", ref=branch, recursive="true")
        files = [t["path"] for t in tree if t["type"] == "blob" and DOCKERFILE_RE.search(t["path"])]
        actions = []
        for path in files:
            fr = gl.req("GET", f"/projects/{pid}/repository/files/{quote(path, safe='')}/raw",
                        params={"ref": branch})
            if fr.status_code != 200:
                rows.append((proj, branch, path, "ERRO", f"leitura HTTP {fr.status_code}"))
                continue
            old = fr.content.decode("utf-8", errors="surrogateescape")
            new, changes, warns = rewrite(old, new_image, name_re)
            for w in warns:
                rows.append((proj, branch, path, "AVISO", w))
            if changes:
                actions.append({"action": "update", "file_path": path,
                                "content": new.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")})
                rows.append((proj, branch, path, "ALTERAR", "; ".join(f"{a} -> {c}" for a, c in changes)))

        if not actions:
            continue
        msg = args.message.format(image=new_image)
        if not is_main:
            msg += " [skip ci]"
        if not args.apply:
            rows.append((proj, branch, "-", "DRY-RUN",
                         "commit " + ("DISPARA esteira" if is_main else "com [skip ci]")))
            continue
        cr = gl.req("POST", f"/projects/{pid}/repository/commits",
                    json={"branch": branch, "commit_message": msg, "actions": actions})
        if cr.status_code == 201:
            rows.append((proj, branch, "-", "COMMIT", cr.json()["short_id"]))
        else:
            rows.append((proj, branch, "-", "ERRO", f"commit HTTP {cr.status_code}: {cr.text[:200]}"))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", required=True)
    ap.add_argument("--new-image", required=True, help="ex: registry.local/base/nginx:1.27.3-alpine")
    ap.add_argument("--match", default=r"(^|/)nginx(-unprivileged)?$",
                    help="regex aplicada ao nome da imagem (sem tag) para decidir o que substituir")
    ap.add_argument("--main-branch", default="master")
    ap.add_argument("--main-only", action="store_true", help="só a branch principal")
    ap.add_argument("--exclude-branch", default=None, help="regex de branches a ignorar")
    ap.add_argument("--active-days", type=int, default=0,
                    help="só branches com commit nos últimos N dias (0 = todas)")
    ap.add_argument("--message", default="fix: atualiza imagem nginx para {image}")
    ap.add_argument("--report", default="relatorio.csv")
    ap.add_argument("--apply", action="store_true", help="efetiva os commits (default: dry-run)")
    args = ap.parse_args()

    url, token = os.environ.get("GITLAB_URL"), os.environ.get("GITLAB_TOKEN")
    if not url or not token:
        sys.exit("Defina GITLAB_URL e GITLAB_TOKEN")

    name_re = re.compile(args.match)
    since = (datetime.now(timezone.utc) - timedelta(days=args.active_days)) if args.active_days else None
    gl = GL(url, token)

    with open(args.csv, newline="", encoding="utf-8-sig") as f:
        projects = [r["project"].strip() for r in csv.DictReader(f) if r.get("project", "").strip()]

    out = []
    for p in projects:
        try:
            rows = process_project(gl, p, args, name_re, args.new_image, since)
        except Exception as e:  # um projeto com erro não derruba o lote
            rows = [(p, "-", "-", "ERRO", repr(e))]
        for r in rows:
            print(" | ".join(r))
        out.extend(rows)

    with open(args.report, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["projeto", "branch", "arquivo", "status", "detalhe"])
        w.writerows(out)
    print(f"\nRelatório: {args.report}  ({'APLICADO' if args.apply else 'DRY-RUN'})")


if __name__ == "__main__":
    main()
