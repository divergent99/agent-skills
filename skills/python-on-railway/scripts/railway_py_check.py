#!/usr/bin/env python3
"""
railway_py_check.py - read-only static checker for Python services deployed on Railway.

Usage:
    python railway_py_check.py [REPO_PATH] [--json]

Scans a repo (default: current directory) for the misconfigurations that most
often break Python deploys on Railway: wrong start command, localhost binding,
hardcoded ports, Railpack auto-detection traps, broken requirements files,
Dockerfile CMD issues, and Config as Code files (railway.json / railway.toml),
which Railway stops reading on 2026-12-01.

Stdlib only. Reads files, never writes, never touches the network.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, asdict, field
from datetime import date
from pathlib import Path

SKIP_DIRS = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".mypy_cache",
    ".pytest_cache", "site-packages", "dist", "build", ".tox", ".idea", ".vscode",
}
ROOT_ENTRY_FILES = ["main.py", "app.py", "start.py", "bot.py", "hello.py", "server.py"]
MAX_PY_FILES = 400
MAX_FILE_BYTES = 400_000
CAC_CUTOFF = "2026-12-01"
CAC_PASSED = date.today() >= date(2026, 12, 1)

SEVERITY_ORDER = {"BLOCKER": 0, "HIGH": 1, "MEDIUM": 2, "INFO": 3}


@dataclass
class Finding:
    id: str
    severity: str
    title: str
    detail: str
    fix: str
    file: str | None = None
    line: int | None = None


@dataclass
class Report:
    repo: str
    python_project: bool = False
    python_root: str | None = None
    frameworks: list[str] = field(default_factory=list)
    package_manager: str | None = None
    python_version: str | None = None
    python_version_source: str | None = None
    start_command: str | None = None
    start_command_source: str | None = None
    builder: str | None = None
    findings: list[Finding] = field(default_factory=list)

    def add(self, **kw):
        self.findings.append(Finding(**kw))


# ---------------------------------------------------------------- helpers

def read_text(p: Path) -> str | None:
    """Read a text file, tolerating BOMs and UTF-16 (common on Windows)."""
    try:
        raw = p.read_bytes()[:MAX_FILE_BYTES]
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            if enc == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def rel(repo: Path, p: Path) -> str:
    try:
        return str(p.relative_to(repo)).replace("\\", "/")
    except ValueError:
        return str(p)


def iter_py_files(root: Path):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if fn.endswith(".py"):
                yield Path(dirpath) / fn
                count += 1
                if count >= MAX_PY_FILES:
                    return


def line_of(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def norm_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower().strip()


# ---------------------------------------------------------------- detection

def find_python_root(repo: Path) -> Path | None:
    markers = ["requirements.txt", "pyproject.toml", "Pipfile"] + ROOT_ENTRY_FILES
    if any((repo / m).exists() for m in markers):
        return repo
    # monorepo: look one and two levels down
    for depth_glob in ("*", "*/*"):
        for cand in sorted(repo.glob(depth_glob)):
            if cand.is_dir() and cand.name not in SKIP_DIRS and not cand.name.startswith("."):
                if any((cand / m).exists() for m in ["requirements.txt", "pyproject.toml", "Pipfile"]):
                    return cand
    return None


def parse_requirements(path: Path, rep: Report, repo: Path) -> set[str]:
    deps: set[str] = set()
    raw = path.read_bytes()[:MAX_FILE_BYTES]
    rp = rel(repo, path)

    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        rep.add(id="REQ_UTF16", severity="BLOCKER",
                title="requirements.txt is UTF-16 encoded",
                detail="This usually comes from `pip freeze > requirements.txt` in Windows PowerShell. "
                       "pip on Linux cannot parse it and the build fails with garbled package names or null bytes.",
                fix="Re-save it as UTF-8. In PowerShell: `pip freeze | Out-File -Encoding utf8 requirements.txt`, "
                    "or open it in VS Code and use 'Save with Encoding > UTF-8'.",
                file=rp)
    elif raw.startswith(b"\xef\xbb\xbf"):
        rep.add(id="REQ_BOM", severity="MEDIUM",
                title="requirements.txt has a UTF-8 BOM",
                detail="Most pip versions tolerate it, but some tools choke on the first line.",
                fix="Re-save as UTF-8 without BOM.", file=rp)

    text = read_text(path) or ""
    for i, line in enumerate(text.splitlines(), 1):
        s = line.split("#", 1)[0].strip()
        if not s:
            continue
        if re.search(r"@\s*file:(///|/)", s):
            rep.add(id="REQ_LOCAL_PATH", severity="BLOCKER",
                    title="requirements.txt points at a local file path",
                    detail=f"`{s[:90]}` references a path on your machine (typical of `pip freeze` inside conda). "
                           "That path does not exist in Railway's build container.",
                    fix="Replace with a normal version pin, e.g. `package==1.2.3`. "
                        "`pip list --format=freeze` avoids these lines.",
                    file=rp, line=i)
            continue
        if s.startswith(("-e ", "--editable")) and ("file:" in s or s.split()[-1].startswith((".", "/"))):
            target = s.split()[-1]
            if not (path.parent / target).exists():
                rep.add(id="REQ_EDITABLE_MISSING", severity="HIGH",
                        title="Editable install points at a path that is not in the repo",
                        detail=f"`{s}` will fail in the build if that folder is not committed.",
                        fix="Commit the package or replace with a published version.", file=rp, line=i)
            continue
        if s.startswith("-"):
            continue
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)", s)
        if m:
            deps.add(norm_pkg(m.group(1)))
    return deps


def parse_pyproject(path: Path) -> set[str]:
    text = read_text(path) or ""
    deps: set[str] = set()
    # PEP 621 dependencies = [ "x>=1", ... ]
    for block in re.findall(r"dependencies\s*=\s*\[(.*?)\]", text, re.S):
        for item in re.findall(r"[\"']([A-Za-z0-9][A-Za-z0-9._-]*)", block):
            deps.add(norm_pkg(item))
    # Poetry [tool.poetry.dependencies] table
    m = re.search(r"\[tool\.poetry\.dependencies\](.*?)(\n\[|\Z)", text, re.S)
    if m:
        for k in re.findall(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*=", m.group(1), re.M):
            if k.lower() != "python":
                deps.add(norm_pkg(k))
    return deps


def parse_pipfile(path: Path) -> set[str]:
    text = read_text(path) or ""
    deps: set[str] = set()
    m = re.search(r"\[packages\](.*?)(\n\[|\Z)", text, re.S)
    if m:
        for k in re.findall(r"^\s*\"?([A-Za-z0-9][A-Za-z0-9._-]*)\"?\s*=", m.group(1), re.M):
            deps.add(norm_pkg(k))
    return deps


def detect_python_version(root: Path, repo: Path, rep: Report):
    sources = [
        (".python-version", lambda t: t.strip().splitlines()[0] if t.strip() else None),
        (".tool-versions", lambda t: next((l.split()[1] for l in t.splitlines()
                                            if l.startswith("python ") and len(l.split()) > 1), None)),
        ("mise.toml", lambda t: (re.search(r"python\s*=\s*[\"']([\d.]+)", t) or [None, None])[1]),
        ("runtime.txt", lambda t: (re.search(r"python-?([\d.]+)", t) or [None, None])[1]),
        ("Pipfile", lambda t: (re.search(r"python_(?:full_)?version\s*=\s*[\"']([\d.]+)", t) or [None, None])[1]),
    ]
    for fn, fx in sources:
        p = root / fn
        if p.exists():
            v = fx(read_text(p) or "")
            if v:
                rep.python_version, rep.python_version_source = v, rel(repo, p)
                break

    if not rep.python_version:
        rep.add(id="PY_VERSION_UNPINNED", severity="MEDIUM",
                title="Python version is not pinned",
                detail="Railpack falls back to its default (3.13.x at time of writing). Older pins in requirements "
                       "(numpy<1.26, pandas<2.1, torch<2.5, etc.) often have no 3.13 wheels and fail to build.",
                fix="Add a `.python-version` file with the version you develop on, e.g. `3.11`. "
                    "Or set the `RAILPACK_PYTHON_VERSION` service variable.")
        return

    m = re.match(r"(\d+)\.(\d+)", rep.python_version)
    if m and (int(m.group(1)), int(m.group(2))) < (3, 10):
        rep.add(id="PY_VERSION_TOO_OLD", severity="BLOCKER",
                title=f"Python {rep.python_version} is below what Railpack supports",
                detail="Railpack supports Python 3.10+ and only non end-of-life versions.",
                fix="Bump to 3.11 or 3.12 and re-test locally, or deploy with your own Dockerfile.",
                file=rep.python_version_source)


def detect_package_manager(root: Path) -> str:
    if (root / "uv.lock").exists():
        return "uv"
    if (root / "poetry.lock").exists():
        return "poetry"
    if (root / "pdm.lock").exists():
        return "pdm"
    if (root / "Pipfile").exists():
        return "pipenv"
    if (root / "requirements.txt").exists():
        return "pip"
    if (root / "pyproject.toml").exists():
        return "pyproject (no lockfile)"
    return "unknown"


# ---------------------------------------------------------------- config sources

def load_cac(repo: Path, root: Path, rep: Report) -> dict:
    """Config as Code: railway.json / railway.toml."""
    out: dict = {}
    for base in {repo, root}:
        for fn in ("railway.json", "railway.toml"):
            p = base / fn
            if not p.exists():
                continue
            text = read_text(p) or ""
            rp = rel(repo, p)
            if CAC_PASSED:
                rep.add(id="CAC_DEPRECATED", severity="BLOCKER",
                        title=f"{fn} (Config as Code) is no longer read: Railway stopped on {CAC_CUTOFF}",
                        detail="Railway replaced Config as Code with Infrastructure as Code (.railway/railway.ts). "
                               "Start commands, healthchecks and build settings that only live in this file are "
                               "now ignored, so deploys fall back to dashboard settings and Railpack auto-detection. "
                               "If deploys broke recently with no code change, this is the likely cause.",
                        fix="Move the settings to IaC: `railway config migrate`, then `railway config migrate --apply`, "
                            "`railway config migrate cutover`, `railway config plan`, `railway config apply`. "
                            "Quick fix: copy the start command and healthcheck path into the service settings. "
                            "See references/config-migration.md.",
                        file=rp)
            else:
                rep.add(id="CAC_DEPRECATED", severity="HIGH",
                        title=f"{fn} (Config as Code) stops being read on {CAC_CUTOFF}",
                        detail="Railway replaced Config as Code with Infrastructure as Code (.railway/railway.ts). "
                               "After the cutoff, start commands, healthchecks and build settings in this file are ignored. "
                               "If they are not also set in the dashboard or IaC, the next deploy silently loses them.",
                        fix="Run `railway config migrate` to preview, then `railway config migrate --apply`, "
                            "`railway config migrate cutover`, `railway config plan`, `railway config apply`. "
                            "Delete the old file only after cutover. See references/config-migration.md.",
                        file=rp)
            if fn == "railway.json":
                try:
                    data = json.loads(text)
                    out["startCommand"] = (data.get("deploy") or {}).get("startCommand")
                    out["healthcheckPath"] = (data.get("deploy") or {}).get("healthcheckPath")
                    out["builder"] = (data.get("build") or {}).get("builder")
                except json.JSONDecodeError as e:
                    rep.add(id="CAC_INVALID_JSON", severity="HIGH", title="railway.json is not valid JSON",
                            detail=str(e), fix="Fix the JSON or migrate to IaC.", file=rp)
            else:
                for key in ("startCommand", "healthcheckPath", "builder"):
                    m = re.search(rf"^\s*{key}\s*=\s*[\"'](.+?)[\"']", text, re.M)
                    if m:
                        out[key] = m.group(1)
            out["_source"] = rp
            if out.get("builder") and out["builder"].upper() == "NIXPACKS":
                rep.add(id="BUILDER_NIXPACKS", severity="MEDIUM",
                        title="Config pins the legacy NIXPACKS builder",
                        detail="Railpack is Railway's current default builder. Nixpacks behaviour (start command "
                               "detection, Python version files) differs, so docs and fixes may not match.",
                        fix="Remove the builder pin or set it to RAILPACK when migrating to IaC, then redeploy and "
                            "check the build log.", file=rp)
    return out


def load_iac(repo: Path) -> dict:
    out: dict = {}
    for fn in ("railway.ts", "railway.py", "railway.go"):
        p = repo / ".railway" / fn
        if p.exists():
            text = read_text(p) or ""
            m = re.search(r"start\s*[:=]\s*[\"'`](.+?)[\"'`]", text)
            if m:
                out["startCommand"] = m.group(1)
            m = re.search(r"healthcheck\s*[:=]\s*[\"'`](.+?)[\"'`]", text)
            if m:
                out["healthcheckPath"] = m.group(1)
            out["_source"] = rel(repo, p)
    return out


def load_procfile(root: Path, repo: Path) -> dict:
    p = root / "Procfile"
    if not p.exists():
        return {}
    for line in (read_text(p) or "").splitlines():
        m = re.match(r"\s*web\s*:\s*(.+)", line)
        if m:
            return {"startCommand": m.group(1).strip(), "_source": rel(repo, p)}
    return {}


def check_dockerfile(repo: Path, root: Path, rep: Report) -> dict:
    for base in (root, repo):
        p = base / "Dockerfile"
        if not p.exists():
            continue
        text = read_text(p) or ""
        rp = rel(repo, p)
        out = {"_source": rp}
        rep.add(id="DOCKERFILE_WINS", severity="INFO",
                title="A Dockerfile is present, so Railway builds with it",
                detail="Railway always uses a Dockerfile when it finds one. Railpack auto-detection, "
                       ".python-version and Procfile are then ignored.",
                fix="If that is not intended, rename it (e.g. Dockerfile.local).", file=rp)
        cmd = None
        for m in re.finditer(r"^\s*(CMD|ENTRYPOINT)\s+(.+)$", text, re.M | re.I):
            cmd = (m.group(1).upper(), m.group(2).strip(), line_of(text, m.start()))
        if cmd:
            kind, val, ln = cmd
            out["startCommand"] = val
            if val.startswith("[") and "$PORT" in val and "sh" not in val.split(",")[0]:
                rep.add(id="DOCKER_EXEC_FORM_PORT", severity="BLOCKER",
                        title="Dockerfile exec-form CMD uses $PORT, which is never expanded",
                        detail=f"`{kind} {val}` passes the literal string \"$PORT\" to the process. "
                               "Uvicorn/gunicorn then fail to parse the port or bind the wrong one.",
                        fix=_shell_form_fix(val),
                        file=rp, line=ln)
        return out
    return {}


def _shell_form_fix(val: str) -> str:
    try:
        parts = json.loads(val)
        cmd = " ".join(parts).replace("$PORT", "${PORT:-8000}").replace("${PORT}", "${PORT:-8000}")
    except (json.JSONDecodeError, TypeError):
        cmd = "<your command with ${PORT:-8000}>"
    return f'Wrap it in a shell so the variable expands: `CMD ["sh", "-c", "{cmd}"]`, or use shell form: `CMD {cmd}`.'


def _module_from_path(p: str) -> str:
    return p[:-3].replace("/", ".").removesuffix(".__init__")


# ---------------------------------------------------------------- start command analysis

def analyse_start_command(cmd: str, source: str, rep: Report, root: Path, repo: Path, deps: set[str]):
    c = cmd.strip()
    low = c.lower()

    if "uvicorn" in low:
        if "--host" not in low:
            rep.add(id="UVICORN_NO_HOST", severity="BLOCKER",
                    title="uvicorn start command has no --host, so it binds to 127.0.0.1",
                    detail="Uvicorn defaults to localhost. Railway's proxy and healthcheck cannot reach it, "
                           "so you get 'Application failed to respond' or a healthcheck timeout.",
                    fix="Add `--host 0.0.0.0 --port ${PORT:-8000}`.", file=source)
        elif re.search(r"--host[ =](127\.0\.0\.1|localhost)", low):
            rep.add(id="UVICORN_LOCALHOST", severity="BLOCKER",
                    title="uvicorn is bound to localhost",
                    detail="Only processes inside the container can reach it.",
                    fix="Use `--host 0.0.0.0`.", file=source)
        if "--reload" in low:
            rep.add(id="UVICORN_RELOAD", severity="MEDIUM", title="uvicorn --reload in production",
                    detail="Spawns a file watcher, wastes memory and can restart the process unexpectedly.",
                    fix="Drop `--reload` from the deploy start command.", file=source)
        m = re.search(r"uvicorn\s+([\w./]+):(\w+)", c)
        if m:
            verify_app_target(m.group(1), m.group(2), root, repo, rep, source)

    if "gunicorn" in low:
        if "gunicorn" not in deps:
            rep.add(id="GUNICORN_MISSING", severity="BLOCKER",
                    title="Start command uses gunicorn but it is not in your dependencies",
                    detail="`gunicorn: command not found` at deploy.",
                    fix="Add `gunicorn` to requirements.txt / pyproject.", file=source)
        if not re.search(r"(--bind|-b)\s*[= ]?\s*\S*(\$\{?PORT|0\.0\.0\.0)", c):
            rep.add(id="GUNICORN_NO_BIND", severity="HIGH",
                    title="gunicorn has no --bind to 0.0.0.0:$PORT",
                    detail="Without it gunicorn listens on 127.0.0.1:8000 unless the PORT env var is read "
                           "(gunicorn 20.1+ reads $PORT, older versions do not).",
                    fix="Add `--bind 0.0.0.0:${PORT:-8000}`.", file=source)
        if "uvicorn" not in low and ("fastapi" in deps) and "-k" not in c and "--worker-class" not in c:
            rep.add(id="GUNICORN_ASGI_WORKER", severity="BLOCKER",
                    title="FastAPI served by gunicorn without an ASGI worker",
                    detail="Gunicorn's default sync worker speaks WSGI. FastAPI is ASGI, so requests fail with "
                           "`TypeError: __call__() missing ... 'send'`.",
                    fix="Add `-k uvicorn.workers.UvicornWorker`, or just run uvicorn directly.", file=source)
        m = re.search(r"(?:-w|--workers)[ =](\d+)", c)
        if m and int(m.group(1)) > 4:
            rep.add(id="TOO_MANY_WORKERS", severity="MEDIUM",
                    title=f"{m.group(1)} workers configured",
                    detail="Each worker loads the full app. With ML models or LangChain imports this multiplies "
                           "memory and gets the container OOM-killed.",
                    fix="Start with 1-2 workers and scale with replicas instead.", file=source)
        m = re.search(r"gunicorn.*?\s([\w.]+):(\w+)", c)
        if m:
            verify_app_target(m.group(1), m.group(2), root, repo, rep, source)

    if "streamlit" in low:
        if "--server.port" not in low:
            rep.add(id="STREAMLIT_PORT", severity="BLOCKER",
                    title="streamlit run has no --server.port",
                    detail="Streamlit listens on 8501 by default, not on Railway's $PORT.",
                    fix="`streamlit run app.py --server.port $PORT --server.address 0.0.0.0 --server.headless true`",
                    file=source)
        elif "--server.address" not in low:
            rep.add(id="STREAMLIT_ADDRESS", severity="MEDIUM",
                    title="streamlit run has no --server.address 0.0.0.0", detail="Safer to set explicitly.",
                    fix="Add `--server.address 0.0.0.0`.", file=source)

    if re.search(r"--port[ =]\d{2,5}\b", c) and "PORT" not in c:
        rep.add(id="HARDCODED_PORT", severity="HIGH",
                title="Start command hardcodes a port",
                detail=f"`{c[:100]}` ignores Railway's injected PORT. Healthchecks use PORT, so they time out "
                       "unless you also set a PORT variable to match.",
                fix="Use `--port ${PORT:-8000}`.", file=source)

    if re.search(r"python\s+manage\.py\s+runserver", low):
        rep.add(id="DJANGO_RUNSERVER", severity="HIGH", title="Django runserver used in production",
                detail="Dev server, single threaded, and binds 127.0.0.1:8000 by default.",
                fix="`gunicorn yourproject.wsgi --bind 0.0.0.0:${PORT:-8000}`", file=source)


def verify_app_target(module: str, attr: str, root: Path, repo: Path, rep: Report, source: str):
    mod_path = module.replace(".", "/")
    candidates = [root / f"{mod_path}.py", root / mod_path / "__init__.py"]
    target = next((p for p in candidates if p.exists()), None)
    if not target:
        found = [rel(repo, p) for p in iter_py_files(root)
                 if re.search(rf"^\s*{re.escape(attr)}\s*=\s*(FastAPI|Flask|Dash|dash\.Dash|Starlette)\(",
                              read_text(p) or "", re.M)]
        hint = f" An app object `{attr}` is defined in: {', '.join(found[:3])}." if found else ""
        exact = f"`{_module_from_path(found[0])}:{attr}`" if found else None
        rep.add(id="APP_MODULE_NOT_FOUND", severity="BLOCKER",
                title=f"Start command points at `{module}:{attr}` but `{mod_path}.py` does not exist",
                detail="The process crashes on boot with `Error loading ASGI app. Could not import module`." + hint,
                fix=(f"Change the target to {exact} in the start command." if exact else
                     "Point the start command at the real module path, e.g. `app.main:app` for app/main.py.")
                    + " Run from the service root so the package is importable.",
                file=source)
        return
    text = read_text(target) or ""
    if not re.search(rf"^\s*{re.escape(attr)}\s*(:\s*[\w.\[\]]+)?\s*=", text, re.M) and \
       not re.search(rf"^\s*(from\s+\S+\s+)?import\s+.*\b{re.escape(attr)}\b", text, re.M) and \
       not re.search(rf"^\s*def\s+{re.escape(attr)}\s*\(", text, re.M):
        rep.add(id="APP_ATTR_NOT_FOUND", severity="HIGH",
                title=f"`{attr}` is not defined at module level in {rel(repo, target)}",
                detail="Uvicorn/gunicorn import the module and look up that attribute. "
                       "If the app is built inside a function, use the factory flag.",
                fix=("Add `server = app.server` right after the `Dash(...)` line." if attr == "server"
                     and re.search(r"Dash\(", text) else
                     f"Expose `{attr} = ...` at module level, or use `uvicorn --factory {module}:create_app`."),
                file=rel(repo, target))


def infer_railpack_default(root: Path, repo: Path, deps: set[str], rep: Report) -> str | None:
    """What Railpack will run when no start command is configured."""
    if "fastapi" in deps:
        if "uvicorn" not in deps:
            rep.add(id="RAILPACK_FASTAPI_NO_UVICORN", severity="BLOCKER",
                    title="FastAPI app with no uvicorn dependency and no start command",
                    detail="Railpack only auto-starts FastAPI when uvicorn is available. Without it, nothing serves the app.",
                    fix="Add `uvicorn[standard]` to dependencies and set an explicit start command.")
            return None
        cmd = "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"
        if not (root / "main.py").exists():
            found = [rel(repo, p) for p in iter_py_files(root)
                     if re.search(r"^\s*\w+\s*=\s*FastAPI\(", read_text(p) or "", re.M)]
            rep.add(id="RAILPACK_FASTAPI_ASSUMES_MAIN", severity="BLOCKER",
                    title="Railpack will run `uvicorn main:app` but there is no root main.py",
                    detail="Railpack's FastAPI auto-start is hardcoded to main:app at the service root. "
                           "Layouts like app/main.py or src/api.py fail with `Could not import module \"main\"`."
                           + (f" Your FastAPI app appears to live in: {', '.join(found[:3])}." if found else ""),
                    fix="Set an explicit start command, e.g. `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`.")
        else:
            verify_app_target("main", "app", root, repo, rep, "Railpack default")
        return cmd
    if "django" in deps or (root / "manage.py").exists():
        return "python manage.py migrate && gunicorn <WSGI_APPLICATION>"
    if "flask" in deps:
        if "gunicorn" not in deps:
            rep.add(id="RAILPACK_FLASK_NO_GUNICORN", severity="HIGH",
                    title="Flask app without gunicorn and no start command",
                    detail="Railpack only uses its Flask start command when gunicorn is available; otherwise it "
                           "falls back to running a root .py file, which usually calls app.run() on 127.0.0.1:5000.",
                    fix="Add gunicorn and set `gunicorn --bind 0.0.0.0:${PORT:-8000} app:app`.")
        else:
            if not (root / "main.py").exists():
                rep.add(id="RAILPACK_FLASK_ASSUMES_MAIN", severity="BLOCKER",
                        title="Railpack will run `gunicorn main:app` but there is no root main.py",
                        detail="Railpack's Flask auto-start targets main:app.",
                        fix="Set an explicit start command such as `gunicorn --bind 0.0.0.0:${PORT:-8000} app:app`.")
            return "gunicorn --bind 0.0.0.0:${PORT:-8000} main:app"
    for fn in ROOT_ENTRY_FILES:
        if (root / fn).exists():
            return f"python {fn}  (Railpack fallback: first root entry file)"
    rep.add(id="NO_START_COMMAND", severity="BLOCKER",
            title="No start command and nothing Railpack can auto-start",
            detail="No Procfile, config start command, Dockerfile CMD, framework default or root entry file was found.",
            fix="Set a start command in the service settings or IaC file.")
    return None


# ---------------------------------------------------------------- code scans

def scan_code(root: Path, repo: Path, rep: Report, deps: set[str], healthcheck: str | None):
    route_found = healthcheck is None
    for p in iter_py_files(root):
        text = read_text(p)
        if not text:
            continue
        rp = rel(repo, p)

        for m in re.finditer(r"uvicorn\.run\(([^)]*)\)", text):
            args = m.group(1)
            if "0.0.0.0" not in args and "host" not in args:
                rep.add(id="CODE_UVICORN_RUN_LOCALHOST", severity="HIGH",
                        title="uvicorn.run() without host binds to 127.0.0.1",
                        detail="Matters only if Railway starts the app via `python <file>`.",
                        fix='`uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))`',
                        file=rp, line=line_of(text, m.start()))
            if re.search(r"port\s*=\s*\d+", args) and "environ" not in args and "getenv" not in args:
                rep.add(id="CODE_HARDCODED_PORT", severity="HIGH", title="uvicorn.run() hardcodes the port",
                        detail="Ignores Railway's PORT.",
                        fix='`port=int(os.environ.get("PORT", 8000))`', file=rp, line=line_of(text, m.start()))

        for m in re.finditer(r"\b(app|server|application)\.run(?:_server)?\(([^)]*)\)", text):
            args = m.group(2)
            if "host" not in args:
                is_dash = "dash" in deps and re.search(r"Dash\(", text)
                rep.add(id="CODE_APP_RUN_LOCALHOST", severity="HIGH",
                        title=f"{m.group(1)}.run() without host binds to 127.0.0.1",
                        detail="If Railway runs this file directly, nothing outside the container can reach it."
                               + (" For Dash, the dev server is also single threaded." if is_dash else ""),
                        fix=("Expose `server = app.server` and start with "
                             "`gunicorn app:server --bind 0.0.0.0:${PORT:-8050}`.") if is_dash else
                            ('`app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))`, '
                             "or better, serve with gunicorn."),
                        file=rp, line=line_of(text, m.start()))

        if "dash" in deps and re.search(r"=\s*(dash\.)?Dash\(", text) and not re.search(r"server\s*=\s*\w+\.server", text):
            rep.add(id="DASH_NO_SERVER", severity="MEDIUM",
                    title="Dash app does not expose `server = app.server`",
                    detail="gunicorn needs the underlying Flask server object.",
                    fix="Add `server = app.server` below the Dash() constructor.", file=rp)

        if "django" in deps and re.search(r"ALLOWED_HOSTS\s*=", text):
            m = re.search(r"ALLOWED_HOSTS\s*=\s*\[([^\]]*)\]", text)
            if m and "*" not in m.group(1) and "railway" not in m.group(1) and "environ" not in m.group(1):
                rep.add(id="DJANGO_ALLOWED_HOSTS", severity="HIGH",
                        title="ALLOWED_HOSTS does not include your Railway domain or the healthcheck host",
                        detail="Requests get 400 Bad Request. Healthchecks come from healthcheck.railway.app.",
                        fix='Include `".up.railway.app"`, your custom domain and `"healthcheck.railway.app"`.',
                        file=rp, line=line_of(text, m.start()))

        if "TrustedHostMiddleware" in text and "healthcheck.railway.app" not in text:
            rep.add(id="TRUSTED_HOST_HEALTHCHECK", severity="MEDIUM",
                    title="TrustedHostMiddleware may reject Railway's healthcheck",
                    detail="Healthchecks are sent with host healthcheck.railway.app.",
                    fix='Add "healthcheck.railway.app" to allowed_hosts.', file=rp)

        if healthcheck and not route_found:
            path = healthcheck.rstrip("/") or "/"
            if re.search(rf"[\"']{re.escape(path)}/?[\"']", text):
                route_found = True

    if not route_found:
        rep.add(id="HEALTHCHECK_ROUTE_MISSING", severity="HIGH",
                title=f"Healthcheck path `{healthcheck}` not found in any route",
                detail="Railway retries the healthcheck until it gets a 2xx and fails the deploy after the timeout "
                       "(300s by default).",
                fix=f"Add a lightweight route returning 200 at `{healthcheck}`, or fix the configured path.")


def scan_deps(deps: set[str], rep: Report):
    if "torch" in deps or "sentence-transformers" in deps:
        rep.add(id="HEAVY_TORCH", severity="MEDIUM",
                title="torch in dependencies (directly or via sentence-transformers)",
                detail="Default torch wheels on Linux pull CUDA libraries, adding several GB to the image. "
                       "Builds slow down a lot and can hit image size or memory limits.",
                fix="If you do not need a GPU, install the CPU build: add "
                    "`--extra-index-url https://download.pytorch.org/whl/cpu` at the top of requirements.txt "
                    "and pin `torch==<version>+cpu`. Or call a hosted embeddings API instead.")
    if {"pywin32", "pywin32-ctypes", "pypiwin32", "wmi"} & deps:
        rep.add(id="WINDOWS_ONLY_DEP", severity="BLOCKER",
                title="Windows-only package in requirements",
                detail="pywin32 / wmi have no Linux wheels, so the build fails.",
                fix="Remove it, or guard it: `pywin32; sys_platform == \"win32\"`.")
    if "psycopg2" in deps and "psycopg2-binary" not in deps:
        rep.add(id="PSYCOPG2_SOURCE", severity="INFO",
                title="psycopg2 (source build) in requirements",
                detail="Railpack installs libpq for PostgreSQL, so this usually builds. If you see `pg_config "
                       "executable not found`, the system package was not installed.",
                fix="Switch to `psycopg2-binary` or `psycopg[binary]` if the build fails.")


def check_env_files(repo: Path, rep: Report):
    env = repo / ".env"
    if env.exists():
        gi = read_text(repo / ".gitignore") or ""
        if not re.search(r"^\s*\.env\s*$|^\s*\*\.env|^\s*\.env\*", gi, re.M):
            rep.add(id="ENV_NOT_IGNORED", severity="HIGH",
                    title=".env exists and is not in .gitignore",
                    detail="Secrets may be committed. Railway does not read .env files at runtime anyway; "
                           "variables must be set on the service.",
                    fix="Add `.env` to .gitignore, rotate any committed keys, and set them as Railway variables.",
                    file=".env")


# ---------------------------------------------------------------- main

def run(repo_path: str) -> Report:
    repo = Path(repo_path).resolve()
    rep = Report(repo=str(repo))
    root = find_python_root(repo)
    if not root:
        rep.add(id="NOT_PYTHON", severity="INFO", title="No Python project detected",
                detail="No requirements.txt, pyproject.toml, Pipfile or root entry file found.",
                fix="Point the checker at the service folder.")
        return rep
    rep.python_project = True
    rep.python_root = rel(repo, root) or "."
    if root != repo:
        rep.add(id="MONOREPO_ROOT", severity="HIGH",
                title=f"Python project lives in `{rep.python_root}/`, not the repo root",
                detail="Railway builds from the repo root unless the service's Root Directory is set. "
                       "Railpack then finds no Python project, or the wrong one.",
                fix=f"Set the service Root Directory to `/{rep.python_root}`.")

    deps: set[str] = set()
    if (root / "requirements.txt").exists():
        deps |= parse_requirements(root / "requirements.txt", rep, repo)
    if (root / "pyproject.toml").exists():
        deps |= parse_pyproject(root / "pyproject.toml")
    if (root / "Pipfile").exists():
        deps |= parse_pipfile(root / "Pipfile")
    if (root / "pyproject.toml").exists() and not any((root / f).exists() for f in
                                                        ("uv.lock", "poetry.lock", "pdm.lock", "requirements.txt")):
        rep.add(id="NO_LOCKFILE", severity="INFO", title="pyproject.toml without a lockfile",
                detail="Builds resolve fresh versions every deploy, so a dependency release can break a deploy "
                       "with no code change.",
                fix="Commit uv.lock / poetry.lock, or pin versions.")

    rep.package_manager = detect_package_manager(root)
    rep.frameworks = sorted(deps & {"fastapi", "flask", "django", "dash", "streamlit", "gradio",
                                    "starlette", "litestar", "sanic", "chainlit"})
    detect_python_version(root, repo, rep)

    docker = check_dockerfile(repo, root, rep)
    cac = load_cac(repo, root, rep)
    iac = load_iac(repo)
    proc = load_procfile(root, repo)

    rep.builder = "DOCKERFILE" if docker else (cac.get("builder") or "RAILPACK")

    # precedence: Dockerfile CMD < Procfile < config file < IaC (dashboard can override all; flagged in SKILL.md)
    # after the Config as Code cutoff Railway ignores railway.json / railway.toml, so skip it
    chosen = None
    for src in ((iac, proc) if CAC_PASSED else (iac, cac, proc)):
        if src.get("startCommand"):
            chosen = src
            break
    if chosen:
        rep.start_command, rep.start_command_source = chosen["startCommand"], chosen["_source"]
        analyse_start_command(rep.start_command, rep.start_command_source, rep, root, repo, deps)
    elif docker.get("startCommand"):
        rep.start_command, rep.start_command_source = docker["startCommand"], docker["_source"]
        val = docker["startCommand"]
        if val.startswith("["):
            try:
                val = " ".join(json.loads(val))
            except json.JSONDecodeError:
                pass
        analyse_start_command(val, rep.start_command_source, rep, root, repo, deps)
    elif not docker:
        rep.start_command = infer_railpack_default(root, repo, deps, rep)
        rep.start_command_source = "Railpack auto-detect (no explicit start command found in repo)"
        if rep.start_command and "streamlit" in deps:
            rep.add(id="STREAMLIT_NO_START", severity="BLOCKER",
                    title="Streamlit app with no start command",
                    detail="Railpack has no Streamlit framework default; it would run the .py file with plain python, "
                           "which does not start the Streamlit server.",
                    fix="Start command: `streamlit run app.py --server.port $PORT --server.address 0.0.0.0 "
                        "--server.headless true`")

    healthcheck = iac.get("healthcheckPath") or (None if CAC_PASSED else cac.get("healthcheckPath"))
    scan_code(root, repo, rep, deps, healthcheck)
    scan_deps(deps, rep)
    check_env_files(repo, rep)

    # de-duplicate by (id, file, line)
    seen, uniq = set(), []
    for f in rep.findings:
        k = (f.id, f.file, f.line)
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    if any(f.id == "APP_ATTR_NOT_FOUND" and "server" in f.title for f in uniq):
        uniq = [f for f in uniq if f.id != "DASH_NO_SERVER"]
    rep.findings = sorted(uniq, key=lambda f: SEVERITY_ORDER.get(f.severity, 9))
    return rep


def print_human(rep: Report):
    print(f"Python on Railway check: {rep.repo}")
    print("-" * 72)
    if rep.python_project:
        print(f"Python root     : {rep.python_root}")
        print(f"Frameworks      : {', '.join(rep.frameworks) or 'none detected'}")
        print(f"Package manager : {rep.package_manager}")
        print(f"Python version  : {rep.python_version or 'unpinned (Railpack default)'}"
              + (f"  [{rep.python_version_source}]" if rep.python_version_source else ""))
        print(f"Builder         : {rep.builder}")
        print(f"Start command   : {rep.start_command or 'NONE'}")
        print(f"  from          : {rep.start_command_source}")
    print("-" * 72)
    if not rep.findings:
        print("No issues found. If the deploy still fails, the cause is in the logs: see references/log-signatures.md")
        return
    counts: dict[str, int] = {}
    for f in rep.findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1
    print("  ".join(f"{k}: {v}" for k, v in sorted(counts.items(), key=lambda kv: SEVERITY_ORDER[kv[0]])))
    print()
    for f in rep.findings:
        loc = f" ({f.file}{':' + str(f.line) if f.line else ''})" if f.file else ""
        print(f"[{f.severity}] {f.id}: {f.title}{loc}")
        print(f"    why: {f.detail}")
        print(f"    fix: {f.fix}")
        print()


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    rep = run(args[0] if args else ".")
    if "--json" in argv:
        out = asdict(rep)
        print(json.dumps(out, indent=2))
    else:
        print_human(rep)
    return 1 if any(f.severity == "BLOCKER" for f in rep.findings) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
