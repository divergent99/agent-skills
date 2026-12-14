#!/usr/bin/env python3
"""repo_facts.py - collect verifiable facts about a repo for writing CLAUDE.md / AGENTS.md.

Read-only, stdlib only, no network. Prints Markdown (default) or JSON (--json).
It reports only what files prove: manifests, scripts, CI steps, config files,
env var NAMES (never values), layout, and existing agent instruction files.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

try:
    import tomllib  # 3.11+
except ImportError:  # pragma: no cover
    tomllib = None

SKIP = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next",
        "target", ".tox", ".mypy_cache", ".pytest_cache", "coverage", ".turbo", ".cache", "vendor"}
AGENT_FILES = ["CLAUDE.md", "AGENTS.md", ".cursorrules", ".cursor/rules", ".github/copilot-instructions.md",
               "GEMINI.md", ".windsurfrules", "CONVENTIONS.md", "CONTRIBUTING.md"]
LANG_EXT = {".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript",
            ".jsx": "JavaScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
            ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".swift": "Swift", ".dart": "Dart",
            ".c": "C", ".cpp": "C++", ".scala": "Scala", ".ex": "Elixir", ".vue": "Vue", ".svelte": "Svelte"}
TOOL_CONFIGS = {
    "ruff.toml": "Ruff", ".ruff.toml": "Ruff", ".flake8": "Flake8", "mypy.ini": "mypy", ".mypy.ini": "mypy",
    "pyrightconfig.json": "Pyright", ".pre-commit-config.yaml": "pre-commit", "pytest.ini": "pytest",
    "tox.ini": "tox", "noxfile.py": "nox", ".eslintrc": "ESLint", ".eslintrc.js": "ESLint",
    ".eslintrc.json": "ESLint", ".eslintrc.cjs": "ESLint", "eslint.config.js": "ESLint",
    "eslint.config.mjs": "ESLint", ".prettierrc": "Prettier", ".prettierrc.json": "Prettier",
    "prettier.config.js": "Prettier", "biome.json": "Biome", "tsconfig.json": "TypeScript",
    "vitest.config.ts": "Vitest", "vitest.config.js": "Vitest", "jest.config.js": "Jest",
    "jest.config.ts": "Jest", "playwright.config.ts": "Playwright", "cypress.config.ts": "Cypress",
    ".editorconfig": "EditorConfig", "Dockerfile": "Docker", "docker-compose.yml": "Docker Compose",
    "docker-compose.yaml": "Docker Compose", "compose.yaml": "Docker Compose", ".golangci.yml": "golangci-lint",
    "rustfmt.toml": "rustfmt", "clippy.toml": "Clippy", "turbo.json": "Turborepo", "nx.json": "Nx",
    "pnpm-workspace.yaml": "pnpm workspaces", "lerna.json": "Lerna", "alembic.ini": "Alembic",
    "prisma/schema.prisma": "Prisma", "drizzle.config.ts": "Drizzle", "vercel.json": "Vercel",
    "railway.json": "Railway", "fly.toml": "Fly.io", "render.yaml": "Render", "netlify.toml": "Netlify",
}
LOCKFILES = {"pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "package-lock.json": "npm", "bun.lockb": "bun",
             "bun.lock": "bun", "uv.lock": "uv", "poetry.lock": "poetry", "Pipfile.lock": "pipenv",
             "pdm.lock": "pdm", "Cargo.lock": "cargo", "go.sum": "go modules", "Gemfile.lock": "bundler",
             "composer.lock": "composer"}


def read(p: Path, limit: int = 400_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def walk(root: Path, max_files: int = 20_000):
    n = 0
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP and not (d.startswith(".") and d not in {".github", ".cursor"})]
        for f in fns:
            n += 1
            if n > max_files:
                return
            yield Path(dp) / f


def git_info(root: Path) -> dict:
    g = root / ".git"
    if not g.exists():
        return {}
    info = {}
    head = read(g / "HEAD").strip() if g.is_dir() else ""
    if head.startswith("ref:"):
        info["current_branch"] = head.split("/")[-1]
    cfg = read(g / "config") if g.is_dir() else ""
    m = re.search(r'\[remote "origin"\][^\[]*url\s*=\s*(\S+)', cfg)
    if m:
        info["origin"] = re.sub(r"//[^@/]+@", "//", m.group(1))  # strip credentials
    for b in ("main", "master", "develop"):
        if (g / "refs" / "heads" / b).exists() or re.search(rf"refs/heads/{b}\b", read(g / "packed-refs")):
            info.setdefault("branches_seen", []).append(b)
    return info


def node_facts(root: Path, rel) -> list[dict]:
    out = []
    for p in sorted(root.rglob("package.json")):
        if any(part in SKIP for part in p.parts):
            continue
        try:
            d = json.loads(read(p))
        except ValueError:
            continue
        deps = {**d.get("dependencies", {}), **d.get("devDependencies", {})}
        notable = [k for k in ("next", "react", "vue", "svelte", "@sveltejs/kit", "nuxt", "astro", "vite",
                               "express", "fastify", "@nestjs/core", "hono", "electron", "react-native", "expo",
                               "typescript", "vitest", "jest", "@playwright/test", "cypress", "eslint",
                               "prettier", "@biomejs/biome", "tailwindcss", "prisma", "drizzle-orm", "zod",
                               "@tanstack/react-query", "turbo") if k in deps]
        out.append({"file": rel(p), "name": d.get("name"), "packageManager": d.get("packageManager"),
                    "engines": d.get("engines"), "type": d.get("type"), "workspaces": d.get("workspaces"),
                    "scripts": d.get("scripts", {}), "notable_deps": {k: deps[k] for k in notable}})
    return out


def python_facts(root: Path, rel) -> dict:
    out = {}
    dirs = {p.parent for p in root.rglob("pyproject.toml") if not any(x in SKIP for x in p.parts)}
    dirs |= {p.parent for p in root.rglob("requirements*.txt") if not any(x in SKIP for x in p.parts)}
    for d in sorted(dirs) or [root]:
        f = python_dir_facts(d, rel)
        if f:
            out[rel(d) if d != root else "."] = f
    return out


def python_dir_facts(root: Path, rel) -> dict:
    f: dict = {}
    pp = root / "pyproject.toml"
    if pp.exists() and tomllib:
        try:
            d = tomllib.loads(read(pp))
        except Exception:
            d = {}
        proj = d.get("project", {})
        f["pyproject"] = {
            "name": proj.get("name"), "requires-python": proj.get("requires-python"),
            "dependencies": proj.get("dependencies", [])[:40],
            "optional-dependencies": list(proj.get("optional-dependencies", {}).keys()),
            "scripts": proj.get("scripts", {}),
            "tool_sections": sorted(d.get("tool", {}).keys()),
            "build-backend": d.get("build-system", {}).get("build-backend"),
        }
        poe = d.get("tool", {}).get("poe", {}).get("tasks")
        if poe:
            f["poe_tasks"] = {k: (v if isinstance(v, str) else v.get("cmd", v)) for k, v in poe.items()}
        pdm = d.get("tool", {}).get("pdm", {}).get("scripts")
        if pdm:
            f["pdm_scripts"] = pdm
        hatch = d.get("tool", {}).get("hatch", {}).get("envs", {})
        hs = {f"{e}:{k}": v for e, c in hatch.items() for k, v in (c.get("scripts") or {}).items()}
        if hs:
            f["hatch_scripts"] = hs
    reqs = [rel(p) for p in root.glob("requirements*.txt")] + [rel(p) for p in root.glob("requirements/*.txt")]
    if reqs:
        f["requirements_files"] = reqs
    for name in (".python-version", "runtime.txt"):
        if (root / name).exists():
            f[name] = read(root / name).strip()[:40]
    entry = []
    for cand in ("manage.py", "main.py", "app.py", "app/main.py", "src/main.py", "wsgi.py", "asgi.py"):
        if (root / cand).exists():
            entry.append(cand)
    if entry:
        f["likely_entrypoints"] = entry
    return f


def make_targets(root: Path) -> dict:
    out = {}
    for name in ("Makefile", "makefile", "GNUmakefile"):
        t = read(root / name)
        if not t:
            continue
        for m in re.finditer(r"^([A-Za-z0-9_.-]+)\s*:(?!=)([^\n]*)\n((?:\t[^\n]*\n?)*)", t, re.M):
            tgt = m.group(1)
            if tgt.startswith(".") or tgt in out:
                continue
            body = [l.strip() for l in m.group(3).splitlines() if l.strip()][:3]
            out[tgt] = body
    jf = next((root / n for n in ("justfile", "Justfile", ".justfile") if (root / n).exists()), None)
    if jf:
        for m in re.finditer(r"^([A-Za-z0-9_-]+)[^:\n]*:\s*\n((?:[ \t]+[^\n]*\n?)*)", read(jf), re.M):
            out[f"just {m.group(1)}"] = [l.strip() for l in m.group(2).splitlines() if l.strip()][:3]
    tf = root / "Taskfile.yml"
    if tf.exists():
        for m in re.finditer(r"^  ([A-Za-z0-9_:-]+):\s*$", read(tf), re.M):
            out[f"task {m.group(1)}"] = []
    return out


def ci_steps(root: Path, rel) -> dict:
    out = {}
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        for p in sorted(list(wf.glob("*.yml")) + list(wf.glob("*.yaml"))):
            t = read(p)
            runs = []
            for m in re.finditer(r"^[ \t]*(?:-[ \t]*)?run:[ \t]*(\|[-+]?|>[-+]?)?[ \t]*(.*)$", t, re.M):
                if m.group(1):  # block scalar: take following indented lines
                    start = m.end()
                    indent, block = None, []
                    for line in t[start:].splitlines()[1:]:
                        if not line.strip():
                            continue
                        ind = len(line) - len(line.lstrip())
                        if indent is None:
                            indent = ind
                        if ind < indent:
                            break
                        block.append(line.strip())
                    if block:
                        runs.append(" && ".join(block))
                elif m.group(2).strip():
                    runs.append(m.group(2).strip())
            uses = sorted(set(re.findall(r"uses:\s*([\w./-]+)@", t)))
            out[rel(p)] = {"run": runs[:25], "uses": uses[:15]}
    for name in (".gitlab-ci.yml", ".circleci/config.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml"):
        p = root / name
        if p.exists():
            out[name] = {"script_lines": re.findall(r"^\s*-\s+(.+)$", read(p), re.M)[:25]}
    return out


def env_names(root: Path, rel) -> dict:
    out = {}
    for name in (".env.example", ".env.sample", ".env.template", "example.env", ".env.local.example",
                 ".env.development.example"):
        for p in root.rglob(name):
            if any(part in SKIP for part in p.parts):
                continue
            keys = re.findall(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=", read(p), re.M)
            if keys:
                out[rel(p)] = keys[:60]
    return out


def layout(root: Path) -> list[str]:
    items = []
    for p in sorted(root.iterdir()):
        if p.name in SKIP or (p.name.startswith(".") and p.name not in {".github"}):
            continue
        if p.is_dir():
            kids = [c.name for c in sorted(p.iterdir()) if c.name not in SKIP and not c.name.startswith(".")][:8]
            items.append(f"{p.name}/  ({', '.join(kids)}{', ...' if len(kids) == 8 else ''})")
        else:
            items.append(p.name)
    return items[:40]


def collect(root: Path) -> dict:
    rel = lambda p: str(Path(p).relative_to(root)) if Path(p) != root else "."
    langs: dict[str, int] = {}
    tools, locks, tests = set(), {}, set()
    for p in walk(root):
        lang = LANG_EXT.get(p.suffix)
        if lang:
            langs[lang] = langs.get(lang, 0) + 1
        r = rel(p)
        if p.name in LOCKFILES:
            locks[r] = LOCKFILES[p.name]
        if r in TOOL_CONFIGS:
            tools.add(TOOL_CONFIGS[r])
        elif p.name in TOOL_CONFIGS and r.count("/") <= 2:
            tools.add(TOOL_CONFIGS[p.name])
        parts = set(Path(r).parts[:-1])
        if parts & {"tests", "test", "__tests__", "spec", "e2e"} or re.match(r"(test_.*\.py|.*_test\.(py|go)|.*\.(test|spec)\.[jt]sx?)$", p.name):
            tests.add(str(Path(r).parts[0]) if len(Path(r).parts) > 1 else r)
    facts = {
        "root": str(root),
        "git": git_info(root),
        "languages_by_file_count": dict(sorted(langs.items(), key=lambda kv: -kv[1])),
        "lockfiles": locks,
        "tool_configs": sorted(tools),
        "node_packages": node_facts(root, rel),
        "python": python_facts(root, rel),
        "go_module": (re.search(r"^module\s+(\S+)", read(root / "go.mod"), re.M) or [None, None])[1]
        if (root / "go.mod").exists() else None,
        "rust_crate": (re.search(r'^name\s*=\s*"([^"]+)"', read(root / "Cargo.toml"), re.M) or [None, None])[1]
        if (root / "Cargo.toml").exists() else None,
        "task_runners": make_targets(root),
        "ci": ci_steps(root, rel),
        "env_var_names": env_names(root, rel),
        "test_locations": sorted(tests)[:20],
        "layout": layout(root),
        "existing_agent_files": {f: len(read(root / f).splitlines()) for f in AGENT_FILES if (root / f).exists()},
        "readme_head": "\n".join(read(root / "README.md").splitlines()[:25]) if (root / "README.md").exists() else None,
    }
    # Candidate commands: what an agent would need, with where each came from
    cands = []
    for pkg in facts["node_packages"]:
        pm = "npm"
        lock_pm = [v for k, v in locks.items() if v in {"pnpm", "yarn", "bun", "npm"}]
        if pkg.get("packageManager"):
            pm = pkg["packageManager"].split("@")[0]
        elif lock_pm:
            pm = lock_pm[0]
        prefix = "" if pkg["file"] == "package.json" else f"(cd {str(Path(pkg['file']).parent)} && "
        suffix = "" if not prefix else ")"
        for s in pkg["scripts"]:
            if re.search(r"^(dev|start|build|test|lint|format|typecheck|type-check|check|e2e|preview)", s):
                run = f"{pm} run {s}" if pm != "npm" or s not in {"test", "start"} else f"npm {s}"
                cands.append({"cmd": f"{prefix}{run}{suffix}", "source": f"{pkg['file']} scripts.{s}",
                              "runs": pkg["scripts"][s]})
    for k, v in facts["task_runners"].items():
        if re.search(r"(test|lint|fmt|format|check|build|run|dev|install|setup|migrate|type)", k):
            cmd = k if k.startswith(("just ", "task ")) else f"make {k}"
            cands.append({"cmd": cmd, "source": "Makefile/justfile/Taskfile", "runs": "; ".join(v)})
    for pdir, py in facts["python"].items():
        pre, suf = ("", "") if pdir == "." else (f"(cd {pdir} && ", ")")
        for key in ("poe_tasks", "pdm_scripts", "hatch_scripts"):
            for k, v in (py.get(key) or {}).items():
                tool = {"poe_tasks": "poe", "pdm_scripts": "pdm run", "hatch_scripts": "hatch run"}[key]
                cands.append({"cmd": f"{pre}{tool} {k}{suf}", "source": f"{pdir}/pyproject {key}", "runs": str(v)})
        for t in (py.get("pyproject") or {}).get("tool_sections", []):
            if t in {"ruff", "mypy", "pytest", "black", "isort", "pyright", "coverage"}:
                tools.add(t if t != "pytest" else "pytest")
    for wf, d in facts["ci"].items():
        for r in d.get("run", d.get("script_lines", [])):
            if re.search(r"\b(pytest|ruff|mypy|pyright|black|flake8|npm|pnpm|yarn|bun|go (test|vet|build)|cargo|"
                         r"make|tox|nox|uv run|poetry run|eslint|tsc|vitest|jest|playwright)\b", r):
                cands.append({"cmd": r, "source": f"CI {wf}", "runs": ""})
    seen, uniq = set(), []
    for c in cands:
        if c["cmd"] not in seen:
            seen.add(c["cmd"])
            uniq.append(c)
    facts["candidate_commands"] = uniq[:60]
    facts["tool_configs"] = sorted(tools)
    return facts


def to_md(f: dict) -> str:
    L = [f"# Repo facts: {f['root']}", ""]
    def sec(t):
        L.extend(["", f"## {t}"])
    if f["git"]:
        sec("Git")
        L += [f"- {k}: {v}" for k, v in f["git"].items()]
    sec("Languages (file count)")
    L += [f"- {k}: {v}" for k, v in f["languages_by_file_count"].items()] or ["- none detected"]
    if f["lockfiles"]:
        sec("Package managers (from lockfiles)")
        L += [f"- {v} ({k})" for k, v in f["lockfiles"].items()]
    if f["tool_configs"]:
        sec("Tool configs present")
        L.append("- " + ", ".join(f["tool_configs"]))
    for pkg in f["node_packages"]:
        sec(f"Node package: {pkg['file']}")
        for k in ("name", "packageManager", "engines", "type", "workspaces"):
            if pkg.get(k):
                L.append(f"- {k}: {pkg[k]}")
        if pkg["notable_deps"]:
            L.append("- notable deps: " + ", ".join(f"{k}@{v}" for k, v in pkg["notable_deps"].items()))
        for s, c in pkg["scripts"].items():
            L.append(f"- script `{s}`: `{c}`")
    if f["python"]:
        sec("Python")
        L.append("```json\n" + json.dumps(f["python"], indent=2) + "\n```")
    for k in ("go_module", "rust_crate"):
        if f[k]:
            L.append(f"- {k}: {f[k]}")
    if f["task_runners"]:
        sec("Task runner targets")
        L += [f"- `{k}`: {' ; '.join(v)}" for k, v in f["task_runners"].items()]
    if f["ci"]:
        sec("CI")
        for wf, d in f["ci"].items():
            L.append(f"- {wf}")
            for r in d.get("run", d.get("script_lines", [])):
                L.append(f"  - `{r}`")
    if f["env_var_names"]:
        sec("Env var names (values never read)")
        L += [f"- {k}: {', '.join(v)}" for k, v in f["env_var_names"].items()]
    if f["test_locations"]:
        sec("Test locations")
        L.append("- " + ", ".join(f["test_locations"]))
    sec("Top-level layout")
    L += [f"- {x}" for x in f["layout"]]
    if f["existing_agent_files"]:
        sec("Existing agent/contributor files (line counts)")
        L += [f"- {k}: {v} lines" for k, v in f["existing_agent_files"].items()]
    sec("Candidate commands (VERIFY before writing them down)")
    L += [f"- `{c['cmd']}`  <- {c['source']}" + (f"  (runs: `{c['runs']}`)" if c["runs"] else "")
          for c in f["candidate_commands"]] or ["- none found"]
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Collect repo facts for CLAUDE.md / AGENTS.md")
    ap.add_argument("root", nargs="?", default=".", type=Path)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = a.root.resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    f = collect(root)
    print(json.dumps(f, indent=2, default=str) if a.json else to_md(f))
    return 0


if __name__ == "__main__":
    sys.exit(main())
