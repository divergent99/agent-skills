#!/usr/bin/env python3
"""sec_scan.py - read-only security triage for a repo, tuned for AI-built and LLM apps.

  python sec_scan.py <repo>                 # scan working tree
  python sec_scan.py <repo> --history 300   # also scan the last 300 commits for secrets
  python sec_scan.py <repo> --json

Finds candidates, not verdicts: every finding needs a human/agent check for reachability.
Stdlib only. No network. Never prints full secret values. Exit 1 if CRITICAL or HIGH found.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from dataclasses import dataclass, asdict, field
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", ".nuxt",
             "target", "vendor", ".tox", "coverage", ".cache", ".turbo", "site-packages", ".mypy_cache", ".pytest_cache"}
TEXT_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rb", ".php", ".java", ".kt", ".cs",
            ".rs", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf", ".env", ".sh", ".bash", ".tf",
            ".vue", ".svelte", ".html", ".sql", ".properties", ".xml", ".txt", ".md", ".ipynb", ""}
SEV_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]


@dataclass
class Finding:
    severity: str
    rule: str
    file: str
    line: int
    snippet: str
    why: str
    fix: str
    confidence: str = "medium"
    extra: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- secrets

SECRET_PATTERNS = [
    ("AWS_ACCESS_KEY", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b", "CRITICAL"),
    ("GITHUB_TOKEN", r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{50,}\b", "CRITICAL"),
    ("SLACK_TOKEN", r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b", "HIGH"),
    ("SLACK_WEBHOOK", r"https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]+", "HIGH"),
    ("STRIPE_LIVE_KEY", r"\b(sk|rk)_live_[A-Za-z0-9]{20,}\b", "CRITICAL"),
    ("ANTHROPIC_KEY", r"\bsk-ant-[A-Za-z0-9_-]{20,}\b", "CRITICAL"),
    ("OPENAI_KEY", r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}\b", "CRITICAL"),
    ("GOOGLE_API_KEY", r"\bAIza[0-9A-Za-z_-]{35}\b", "HIGH"),
    ("PRIVATE_KEY", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY( BLOCK)?-----", "CRITICAL"),
    ("JWT", r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\b", "MEDIUM"),
    ("DB_URL_WITH_PASSWORD", r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^:\s/@]+:[^@\s/]{4,}@[^\s\"']+", "HIGH"),
    ("HF_TOKEN", r"\bhf_[A-Za-z0-9]{30,}\b", "HIGH"),
    ("SENDGRID_KEY", r"\bSG\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b", "HIGH"),
    ("TWILIO_KEY", r"\bSK[0-9a-fA-F]{32}\b", "MEDIUM"),
]
SECRET_RX = [(n, re.compile(p), s) for n, p, s in SECRET_PATTERNS]
GENERIC_ASSIGN = re.compile(
    r"""(?i)\b([A-Z0-9_]*(?:secret|passwd|password|api[_-]?key|access[_-]?key|auth[_-]?token|private[_-]?key|client[_-]?secret|token)[A-Z0-9_]*)"""
    r"""\s*[:=]\s*['"]([^'"\s]{8,})['"]""")
PLACEHOLDER = re.compile(r"(?i)(x{4,}|your[_-]|example|changeme|placeholder|dummy|sample|<[^>]+>|\$\{|\{\{|%\(|redacted|"
                         r"test|fake|todo|replace|insert|here|\*{3,}|^env\.|process\.env|os\.environ|getenv|settings\.)")


def entropy(s: str) -> float:
    if not s:
        return 0.0
    counts = {c: s.count(c) for c in set(s)}
    return -sum(n / len(s) * math.log2(n / len(s)) for n in counts.values())


def mask(v: str) -> str:
    v = v.strip()
    return (v[:4] + "..." + f"[{len(v)} chars]") if len(v) > 8 else "[hidden]"


def scan_secrets_line(line: str, path: str, ln: int, out: list, where="working tree"):
    hits = False
    for name, rx, sev in SECRET_RX:
        for m in rx.finditer(line):
            val = m.group(0)
            if name == "DB_URL_WITH_PASSWORD" and PLACEHOLDER.search(val.split("@")[0]):
                continue
            hits = True
            out.append(Finding(sev, f"SECRET_{name}", path, ln, line.replace(val, mask(val)).strip()[:160],
                               f"Looks like a real {name.replace('_', ' ').lower()} ({where}).",
                               "Rotate/revoke it at the provider NOW (deleting it from git is not enough: it's in history and may be "
                               "scraped already). Then load it from an env var / secret manager.",
                               "high" if name not in ("JWT", "TWILIO_KEY") else "medium"))
    if hits:
        return
    for m in GENERIC_ASSIGN.finditer(line):
        key, val = m.group(1), m.group(2)
        if PLACEHOLDER.search(val) or PLACEHOLDER.search(line) and "os.environ" in line:
            continue
        if entropy(val) < 3.3 or len(set(val)) < 6:
            continue
        if re.fullmatch(r"[A-Z][A-Z0-9_]{3,}", val) or re.fullmatch(r"[A-Za-z]+(-[A-Za-z0-9]+)+", val) \
                or re.search(r"(?i)(env_?var|_name|header|_url|_path|_field|_param|_prefix|_type)$", key) \
                or line.lstrip().startswith((">>>", "...")):
            continue  # env var / header names, docstring examples
        out.append(Finding("LOW" if is_test(path) else "HIGH", "SECRET_HARDCODED", path, ln, line.replace(val, mask(val)).strip()[:160],
                           f"'{key}' is assigned a high-entropy literal ({where}).",
                           "If real: rotate it and read it from the environment. If it's a test fixture, rename it so it's obviously fake.",
                           "medium"))


# --------------------------------------------------------------------------- code rules
# (rule, severity, regex, file-kinds, why, fix, confidence)
PY, JS, ANY = {"py"}, {"js"}, {"py", "js"}
RULES = [
    # --- LLM / agent specific
    ("LLM_OUTPUT_TO_EXEC", "CRITICAL",
     r"\b(eval|exec)\s*\(\s*[^)]*\b(response|completion|choices|content|output|llm|generated|answer|result)\b", ANY,
     "Model output is executed as code. A prompt injection (from a user, a web page or a document) becomes remote code execution.",
     "Never eval model output. Parse it as data (json.loads + schema validation) and map to an allow-list of actions.", "high"),
    ("LLM_OUTPUT_TO_SHELL", "CRITICAL",
     r"(subprocess\.\w+|os\.system|os\.popen|child_process|execSync|spawn)\s*\([^)]*\b(response|completion|content|output|llm|generated|tool_input|args)\b", ANY,
     "Model or tool-call output reaches a shell. Prompt injection becomes command execution.",
     "Allow-list commands and arguments, pass argv lists (no shell), run in a sandbox, and require human approval for destructive actions.", "medium"),
    ("LLM_OUTPUT_TO_SQL", "HIGH",
     r"\.(execute|query|raw)\s*\(\s*(f[\"']|[\"'][^\"']*[\"']\s*[%+]|`[^`]*\$\{)[^)]*\b(response|completion|content|llm|generated|sql)\b", ANY,
     "SQL built from model output. Text-to-SQL without guardrails lets injected prompts read or destroy data.",
     "Use a read-only DB role, parameterised queries, a statement allow-list (SELECT only), row limits, and a timeout.", "medium"),
    ("PROMPT_INJECTION_SURFACE", "MEDIUM",
     r"""["']role["']\s*:\s*["']system["']\s*,\s*["']content["']\s*:\s*f["'][^"']*\{[^}]*(request|user|query|input|body|message|params)""", ANY,
     "User-controlled text is interpolated into the system prompt, where it carries system-level authority.",
     "Keep the system prompt static. Put user text in the user message, delimit untrusted content, and never rely on the prompt alone for authorisation.", "medium"),
    ("LLM_HTML_UNSANITIZED", "HIGH",
     r"(dangerouslySetInnerHTML\s*=\s*\{\{\s*__html\s*:\s*[^}]*(message|content|response|completion|answer|markdown))|"
     r"(\.innerHTML\s*=\s*[^;]*(message|content|response|completion|answer))", JS,
     "Model output rendered as raw HTML. Injected content can run script in your users' browsers (XSS) or exfiltrate data via images/links.",
     "Render as text or Markdown through a sanitiser (DOMPurify / rehype-sanitize) and disallow raw HTML.", "medium"),
    # --- Python
    ("PY_EVAL", "HIGH", r"(?<![\w.])(eval|exec)\s*\((?!\s*['\"])", PY,
     "eval/exec on a non-literal.", "Replace with ast.literal_eval, json.loads, or explicit dispatch.", "medium"),
    ("PY_SHELL_TRUE", "HIGH", r"subprocess\.\w+\([^)]*shell\s*=\s*True", PY,
     "shell=True: any interpolated value can inject commands.", "Pass a list of args and shell=False; use shlex.quote only as a last resort.", "medium"),
    ("PY_OS_SYSTEM", "MEDIUM", r"\bos\.(system|popen)\s*\((?!\s*['\"][^'\"]*['\"]\s*\))", PY,
     "os.system/popen with a constructed string.", "Use subprocess.run([...], check=True) with an argument list.", "medium"),
    ("PY_SQL_STRING", "HIGH",
     r"\.(execute|executemany|raw|text)\s*\(\s*(f[\"']|[\"'][^\"']*[\"']\s*(%|\.format\(|\+))", PY,
     "SQL built with f-strings / % / + / .format. Classic SQL injection.", "Use parameters: cur.execute('... WHERE id = %s', (id,)) or SQLAlchemy bound params.", "high"),
    ("PY_PICKLE", "HIGH", r"\b(pickle|cPickle|dill|joblib)\.loads?\s*\(", PY,
     "Unpickling runs arbitrary code if the data isn't fully trusted (uploads, caches, model files from the internet).",
     "Use JSON/msgpack for data; for models prefer safetensors and only load files you produced.", "medium"),
    ("PY_TORCH_LOAD", "MEDIUM", r"\btorch\.load\s*\((?![^)]*weights_only\s*=\s*True)", PY,
     "torch.load without weights_only=True unpickles arbitrary objects.", "torch.load(path, weights_only=True) or safetensors.", "medium"),
    ("PY_YAML_LOAD", "HIGH", r"\byaml\.load\s*\((?![^)]*(SafeLoader|CSafeLoader))", PY,
     "yaml.load without SafeLoader can construct arbitrary objects.", "yaml.safe_load(...)", "high"),
    ("PY_TLS_VERIFY_OFF", "HIGH", r"verify\s*=\s*False|ssl\._create_unverified_context|CERT_NONE", PY,
     "TLS certificate verification disabled: traffic can be intercepted.", "Remove it; if you need a private CA, pass verify='/path/ca.pem'.", "high"),
    ("PY_WEAK_HASH_PASSWORD", "HIGH", r"hashlib\.(md5|sha1|sha256)\s*\([^)]*(pass|pwd)", PY,
     "Passwords hashed with a fast hash.", "Use argon2-cffi, bcrypt or passlib with argon2/bcrypt.", "high"),
    ("PY_INSECURE_RANDOM", "MEDIUM", r"\brandom\.(random|randint|choice|choices|getrandbits)\s*\([^)]*\)[^\n]*(token|secret|otp|password|key|nonce|code)|"
     r"(token|secret|otp|password|nonce)\w*\s*=\s*[^\n]*\brandom\.(random|randint|choice|choices)", PY,
     "random is predictable; don't use it for tokens, OTPs or keys.", "Use secrets.token_urlsafe() / secrets.randbelow().", "medium"),
    ("PY_JWT_NO_VERIFY", "CRITICAL", r"jwt\.decode\([^)]*(verify_signature['\"]?\s*:\s*False|verify\s*=\s*False|algorithms\s*=\s*\[\s*['\"]none)", PY,
     "JWT decoded without verifying the signature: anyone can forge tokens.", "Verify with the expected key and an explicit algorithms=['HS256'] / ['RS256'].", "high"),
    ("PY_DEBUG_ON", "MEDIUM", r"^\s*DEBUG\s*=\s*True\b|\.run\([^)]*debug\s*=\s*True", PY,
     "Debug mode on. Flask/Werkzeug debug exposes an interactive console; Django leaks settings in error pages.",
     "Drive it from an env var and keep it False in production.", "medium"),
    ("PY_DJANGO_HOSTS_STAR", "LOW", r"ALLOWED_HOSTS\s*=\s*\[\s*['\"]\*['\"]\s*\]", PY,
     "ALLOWED_HOSTS = ['*'] enables Host-header attacks.", "List your real domains.", "high"),
    ("PY_PATH_TRAVERSAL", "HIGH", r"\b(open|send_file|FileResponse|send_from_directory)\s*\([^)]*\b(request\.|params|query|filename|path_param)", PY,
     "File path from request input: ../../ can read arbitrary files.", "Resolve the path and check it stays inside an allowed base dir (Path.resolve().is_relative_to(base)).", "medium"),
    ("PY_REQUESTS_NO_TIMEOUT", "LOW", r"\brequests\.(get|post|put|delete|patch)\((?![^)]*timeout)[^)]*\)", PY,
     "HTTP call without timeout can hang workers (easy DoS).", "Always pass timeout=(connect, read).", "high"),
    ("PY_SSRF", "MEDIUM", r"(requests|httpx|urllib\.request)\.\w+\(\s*(request\.|url_from|user_url|body\.|params\[)", PY,
     "Server fetches a user-supplied URL (SSRF): can reach internal services or cloud metadata (169.254.169.254).",
     "Allow-list hosts, block private/link-local IPs after DNS resolution, disable redirects to new hosts.", "medium"),
    # --- JS / TS
    ("JS_EVAL", "HIGH", r"(?<![\w.])(eval\s*\(|new\s+Function\s*\()(?!\s*['\"`])", JS,
     "eval / new Function on a non-literal.", "Use JSON.parse or explicit dispatch.", "medium"),
    ("JS_CHILD_PROCESS", "HIGH", r"\b(exec|execSync)\s*\(\s*(`[^`]*\$\{|[^)]*\+)", JS,
     "child_process exec with an interpolated string: command injection.", "Use execFile/spawn with an args array.", "high"),
    ("JS_SQL_TEMPLATE", "HIGH", r"\.(query|execute|raw|\$queryRawUnsafe|\$executeRawUnsafe)\s*\(\s*(`[^`]*\$\{|['\"][^'\"]*['\"]\s*\+)", JS,
     "SQL built with template literals / concatenation.", "Use placeholders ($1 / ?) or the ORM's tagged template ($queryRaw``).", "high"),
    ("JS_DANGEROUS_HTML", "MEDIUM", r"dangerouslySetInnerHTML|\.innerHTML\s*=|document\.write\s*\(|v-html=", JS,
     "Raw HTML injection point (XSS if any part is user/model controlled).", "Render text, or sanitise with DOMPurify.", "low"),
    ("JS_TLS_OFF", "HIGH", r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0", JS,
     "TLS verification disabled.", "Remove it; use a proper CA bundle for private endpoints.", "high"),
    ("JS_JWT_WEAK", "CRITICAL", r"jwt\.(decode)\s*\([^)]*\)\s*(;|$)|algorithms\s*:\s*\[\s*['\"]none|ignoreExpiration\s*:\s*true", JS,
     "JWT used without verification, 'none' algorithm, or expiry ignored.", "jwt.verify(token, key, { algorithms: ['HS256'] }).", "medium"),
    ("JS_INSECURE_RANDOM", "MEDIUM", r"Math\.random\(\)[^\n]*(token|secret|otp|password|key|id|nonce)|(token|secret|otp|nonce)\w*\s*=\s*[^\n]*Math\.random", JS,
     "Math.random is predictable.", "crypto.randomUUID() / crypto.getRandomValues().", "medium"),
    ("JS_OPEN_REDIRECT", "MEDIUM", r"res\.redirect\(\s*req\.(query|body|params)", JS,
     "Redirect target from user input (open redirect / phishing).", "Allow-list paths or hosts.", "high"),
    # --- both
    ("CORS_WILDCARD_CREDENTIALS", "HIGH", r"allow_origins\s*=\s*\[\s*['\"]\*['\"]\s*\][^\n]*|origin\s*:\s*(['\"]\*['\"]|true)", ANY,
     "CORS allows any origin. With credentials enabled, any website can make authenticated requests as your users.",
     "List exact origins; never combine '*' or reflected origins with allow_credentials.", "low"),
]
RULE_RX = [(r[0], r[1], re.compile(r[2], re.M), r[3], r[4], r[5], r[6]) for r in RULES]

PUBLIC_PREFIX = re.compile(r"\b(NEXT_PUBLIC_|VITE_|REACT_APP_|EXPO_PUBLIC_|PUBLIC_|NUXT_PUBLIC_|GATSBY_)"
                           r"([A-Z0-9_]*(SECRET|PRIVATE|SERVICE_ROLE|OPENAI|ANTHROPIC|GROQ|GEMINI|MISTRAL|COHERE|STRIPE_SK|"
                           r"STRIPE_SECRET|API_KEY|DB_|DATABASE|PASSWORD|ADMIN|TOKEN)[A-Z0-9_]*)")


def call_args(text: str, open_idx: int, limit: int = 1500) -> str:
    """Return the text of a call from its '(' to the matching ')', skipping string contents."""
    depth, i, quote = 0, open_idx, None
    end = min(len(text), open_idx + limit)
    while i < end:
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx: i + 1]
        i += 1
    return text[open_idx:end]


def kind_of(p: Path) -> str | None:
    s = p.suffix.lower()
    if s == ".py":
        return "py"
    if s in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"):
        return "js"
    return None


def is_test(path: str) -> bool:
    return bool(re.search(r"(^|/)(tests?|__tests__|spec|fixtures|mocks?)(/|$)|(_test|\.test|\.spec|test_)[^/]*$", path))


# --------------------------------------------------------------------------- config files

def scan_config(root: Path, rel, out: list, tracked: set | None):
    # .env tracked / gitignore
    gi = (root / ".gitignore").read_text(errors="replace") if (root / ".gitignore").exists() else ""
    envs = [p for p in root.rglob(".env*") if p.is_file() and not any(x in SKIP_DIRS for x in p.parts)
            and not re.search(r"(example|sample|template|dist)$", p.name)]
    for p in envs:
        r = rel(p)
        if tracked is not None and r in tracked:
            out.append(Finding("CRITICAL", "ENV_FILE_COMMITTED", r, 0, p.name,
                               "A real .env file is committed to git; every secret in it is in the repo history.",
                               "Rotate every secret in it, `git rm --cached` it, add `.env*` (with `!.env.example`) to .gitignore.", "high"))
        elif tracked is None and not re.search(r"(?m)^\s*\.env", gi):
            out.append(Finding("MEDIUM", "ENV_NOT_IGNORED", r, 0, p.name, ".env file present and .gitignore doesn't ignore .env files.",
                               "Add `.env*` and `!.env.example` to .gitignore before the next commit.", "medium"))
    # Dockerfiles
    for p in root.rglob("Dockerfile*"):
        if any(x in SKIP_DIRS for x in p.parts) or not p.is_file():
            continue
        t = p.read_text(errors="replace")
        r = rel(p)
        if not re.search(r"(?mi)^\s*USER\s+(?!root\b)\S+", t):
            out.append(Finding("MEDIUM", "DOCKER_RUNS_AS_ROOT", r, 0, "no USER directive",
                               "Container runs as root; any RCE gets root in the container.", "Add a non-root user: `RUN useradd -m app` + `USER app`.", "high"))
        for i, line in enumerate(t.splitlines(), 1):
            if re.match(r"(?i)\s*FROM\s+\S+:latest\b|\s*FROM\s+[^:@\s]+\s*($|\s+AS)", line):
                out.append(Finding("LOW", "DOCKER_UNPINNED_BASE", r, i, line.strip(), "Base image not pinned; builds change under you.",
                                   "Pin a version tag (and ideally a digest).", "high"))
            if re.match(r"(?i)\s*(ENV|ARG)\s+\w*(SECRET|PASSWORD|TOKEN|API_KEY|PRIVATE)\w*[ =]\S+", line):
                out.append(Finding("HIGH", "DOCKER_SECRET_IN_LAYER", r, i, re.sub(r"([ =])\S+$", r"\1[hidden]", line.strip()),
                                   "Secret baked into an image layer; anyone who can pull the image can read it.",
                                   "Pass at runtime (env/secret manager) or use BuildKit `--mount=type=secret`.", "high"))
    # GitHub Actions
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        for p in list(wf.glob("*.yml")) + list(wf.glob("*.yaml")):
            t = p.read_text(errors="replace")
            r = rel(p)
            if "pull_request_target" in t and re.search(r"ref:\s*\$\{\{\s*github\.event\.pull_request\.head", t):
                out.append(Finding("CRITICAL", "GHA_PWN_REQUEST", r, 0, "pull_request_target + checkout of PR head",
                                   "Runs untrusted fork code with repo secrets and a write token ('pwn request').",
                                   "Use pull_request for untrusted code, or don't check out the PR head in pull_request_target jobs.", "high"))
            for i, line in enumerate(t.splitlines(), 1):
                if re.search(r"\$\{\{\s*github\.event\.(issue|pull_request|comment|review|head_commit|discussion)\.[\w.]*(title|body|name|message|label|ref)", line) \
                        and not line.strip().startswith(("if:", "#")):
                    out.append(Finding("HIGH", "GHA_SCRIPT_INJECTION", r, i, line.strip()[:160],
                                       "Attacker-controlled text (issue/PR title, body, branch name) expanded directly into a step: script injection.",
                                       "Pass it through `env:` and reference \"$VAR\" in the script instead of ${{ }} inline.", "high"))
                m = re.search(r"uses:\s*([\w.-]+/[\w./-]+)@(main|master|v?\d+)\s*$", line)
                if m and not m.group(1).startswith(("actions/", "github/")):
                    out.append(Finding("LOW", "GHA_UNPINNED_ACTION", r, i, line.strip(),
                                       "Third-party action pinned to a moving tag/branch; a compromised release runs in your CI with your secrets.",
                                       "Pin to a full commit SHA (with a comment noting the version).", "high"))
            if re.search(r"(?m)^\s*permissions:\s*write-all", t):
                out.append(Finding("MEDIUM", "GHA_WRITE_ALL", r, 0, "permissions: write-all", "Workflow token has write access to everything.",
                                   "Set least-privilege `permissions:` per job (e.g. contents: read).", "high"))


# --------------------------------------------------------------------------- main scans

def git(root: Path, *args) -> str | None:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120,
                              check=True).stdout
    except Exception:
        return None


def scan_tree(root: Path, out: list, max_bytes: int):
    rel = lambda p: str(p.relative_to(root))
    files = 0
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            p = Path(dp) / fn
            if p.suffix.lower() not in TEXT_EXT and not fn.startswith(".env"):
                continue
            try:
                if p.stat().st_size > max_bytes:
                    continue
                text = p.read_text(encoding="utf-8", errors="strict")
            except (OSError, UnicodeDecodeError):
                continue
            files += 1
            r = rel(p)
            k = kind_of(p)
            test = is_test(r)
            lines = text.splitlines()
            for i, line in enumerate(lines, 1):
                if len(line) > 2000:
                    continue
                scan_secrets_line(line, r, i, out)
                m = PUBLIC_PREFIX.search(line)
                if m:
                    out.append(Finding("HIGH", "SECRET_IN_CLIENT_BUNDLE", r, i, line.strip()[:160],
                                       f"{m.group(0)} uses a public prefix, so its value is shipped to every browser. "
                                       "Names like this usually hold server-only secrets (LLM keys, service-role keys).",
                                       "Move the call to a server route/edge function and drop the public prefix. Rotate the key if it was deployed.",
                                       "medium"))
            if k:
                for rule, sev, rx, kinds, why, fix, conf in RULE_RX:
                    if k not in kinds:
                        continue
                    for m in rx.finditer(text):
                        ln = text.count("\n", 0, m.start()) + 1
                        src = lines[ln - 1].strip() if ln - 1 < len(lines) else ""
                        if src.startswith(("#", "//", "*")):
                            continue
                        if rule == "CORS_WILDCARD_CREDENTIALS":
                            window = text[max(0, m.start() - 300): m.end() + 300]
                            if not re.search(r"(allow_credentials\s*=\s*True|credentials\s*:\s*true)", window):
                                continue
                        s, c = sev, conf
                        if test and s in ("HIGH", "MEDIUM", "CRITICAL"):
                            s = "LOW"
                        if rule in ("PY_SQL_STRING", "JS_SQL_TEMPLATE"):
                            stmt = call_args(text, text.index("(", m.start()))
                            if re.search(r"(\?|%s|\$\d|:\w+)[^\n]*['\"`][^)]*,\s*[\(\[]", stmt) or re.search(r"\{[^}]*\b(cols?|columns?|table|tables|field|order_by|order|\w+_col|seg_\w+|placeholders)\b[^}]*\}", stmt):
                                s, c = "MEDIUM", "low"  # values look parameterised; interpolation may be identifiers only
                        out.append(Finding(s, rule, r, ln, src[:160], why, fix, c, {"in_test": test}))
    return files


def scan_history(root: Path, n: int, out: list):
    log = git(root, "log", "--all", f"-n{n}", "-p", "--no-color", "--unified=0", "--format=COMMIT %h %ad", "--date=short")
    if log is None:
        return False
    commit, path, seen = "", "", set()
    for line in log.splitlines():
        if line.startswith("COMMIT "):
            commit = line[7:]
        elif line.startswith("+++ b/"):
            path = line[6:]
        elif line.startswith("+") and not line.startswith("+++"):
            tmp: list[Finding] = []
            scan_secrets_line(line[1:], path, 0, tmp, where=f"git history, commit {commit}")
            for f in tmp:
                key = (f.rule, f.snippet)
                if key not in seen:
                    seen.add(key)
                    f.rule = f.rule.replace("SECRET_", "HISTORY_SECRET_")
                    f.extra = {"commit": commit}
                    out.append(f)
    return True


def dep_tools(root: Path) -> list[str]:
    hints = []
    if any(root.rglob("requirements*.txt")) or (root / "pyproject.toml").exists() or (root / "uv.lock").exists():
        hints.append("pip-audit  (or: uvx pip-audit / osv-scanner -r .)")
    if (root / "package-lock.json").exists():
        hints.append("npm audit --omit=dev")
    if (root / "pnpm-lock.yaml").exists():
        hints.append("pnpm audit --prod")
    if (root / "yarn.lock").exists():
        hints.append("yarn npm audit  (yarn berry) / yarn audit")
    if (root / "go.sum").exists():
        hints.append("govulncheck ./...")
    if (root / "Cargo.lock").exists():
        hints.append("cargo audit")
    return hints


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only security triage for a repo")
    ap.add_argument("root", nargs="?", default=".", type=Path)
    ap.add_argument("--history", type=int, default=0, help="also scan the last N commits (all branches) for secrets")
    ap.add_argument("--min", default="LOW", choices=SEV_ORDER, help="minimum severity to show")
    ap.add_argument("--max-bytes", type=int, default=1_000_000)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = a.root.resolve()
    out: list[Finding] = []

    ls = git(root, "ls-files")
    tracked = set(ls.splitlines()) if ls is not None else None
    files = scan_tree(root, out, a.max_bytes)
    scan_config(root, lambda p: str(p.relative_to(root)), out, tracked)
    hist = scan_history(root, a.history, out) if a.history else None

    # de-dup same rule+file+line; LLM-specific findings supersede generic ones on the same line
    llm_lines = {(f.file, f.line) for f in out if f.rule.startswith("LLM_")}
    generic = {"PY_EVAL", "JS_EVAL", "PY_SHELL_TRUE", "PY_OS_SYSTEM", "JS_CHILD_PROCESS", "PY_SQL_STRING",
               "JS_SQL_TEMPLATE", "JS_DANGEROUS_HTML"}
    out = [f for f in out if not (f.rule in generic and (f.file, f.line) in llm_lines)]
    uniq, seen = [], set()
    for f in out:
        k = (f.rule, f.file, f.line)
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    cutoff = SEV_ORDER.index(a.min)
    shown = sorted([f for f in uniq if SEV_ORDER.index(f.severity) <= cutoff],
                   key=lambda f: (SEV_ORDER.index(f.severity), f.file, f.line))
    counts = {s: sum(1 for f in shown if f.severity == s) for s in SEV_ORDER}
    deps = dep_tools(root)

    if a.json:
        print(json.dumps({"root": str(root), "files_scanned": files, "git": tracked is not None,
                          "history_scanned": hist, "counts": counts, "dependency_audit_commands": deps,
                          "findings": [asdict(f) for f in shown]}, indent=2))
    else:
        print(f"== Security triage: {root} ==")
        print(f"Files scanned: {files}   git: {'yes' if tracked is not None else 'no'}   "
              f"history: {('last ' + str(a.history) + ' commits') if hist else ('not scanned' if not a.history else 'git unavailable')}")
        print("Counts: " + "  ".join(f"{s}={n}" for s, n in counts.items()))
        print("These are CANDIDATES. Verify each one (is it reachable with attacker input?) before reporting it.\n")
        for f in shown:
            loc = f"{f.file}:{f.line}" if f.line else f.file
            extra = f"  [{', '.join(f'{k}={v}' for k, v in f.extra.items() if v)}]" if any(f.extra.values()) else ""
            print(f"[{f.severity}] {f.rule}  {loc}  (confidence: {f.confidence}){extra}\n  > {f.snippet}\n  Why: {f.why}\n  Fix: {f.fix}\n")
        if deps:
            print("Dependency audit (run these; this script makes no network calls):")
            for d in deps:
                print(f"  {d}")
    return 1 if counts["CRITICAL"] or counts["HIGH"] else 0


if __name__ == "__main__":
    sys.exit(main())
