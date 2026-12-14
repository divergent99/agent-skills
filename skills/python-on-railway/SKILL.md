---
name: python-on-railway
description: Diagnose and fix failing Python deploys on Railway (FastAPI, Flask, Django, Dash, Streamlit). Use when a Railway build or deploy fails, the app shows "Application failed to respond", a healthcheck times out, deploys broke with no code change after Railway stopped reading railway.json / railway.toml on 2026-12-01, or the user is moving off Config as Code.
---

# Python on Railway: Fix the Deploys That Fail

You are diagnosing a Python service on Railway. Most failures come from a small set of causes: the
start command, host/port binding, Railpack's auto-detection assumptions, broken requirements files,
Dockerfile CMD quirks, and config that Railway no longer reads. Find the actual cause, apply the
smallest fix, and prove it with a redeploy. Do not guess from the symptom alone.

## Ground rules

- Read-only first. Diagnose before editing anything.
- Change one thing per redeploy when the cause is unclear, so the next log tells you what worked.
- Never print, commit or paste secret values. Refer to variables by name.
- Do not touch the Railway dashboard or run `railway config apply` / `cutover` without the user's go-ahead.
  Those change live infrastructure.

## Step 1: Collect evidence

Get these, in this order. Skip what you already have.

1. **The repo.** You need the service folder (the one Railway builds).
2. **The failing log.** Ask which phase failed: build, deploy (crash on start), or healthcheck.
   - If the Railway CLI is installed and linked (`railway status` works), pull logs yourself:
     `railway logs --build` for the build log, `railway logs` for the runtime log.
   - Otherwise ask the user to paste the last ~60 lines of the failing phase from the dashboard.
3. **Service settings the repo cannot show:** custom Start Command, Root Directory, and any `PORT`
   variable set on the service. The dashboard value overrides repo files, so ask if unsure.
4. **When it started.** "It worked last week and nothing changed" on or after 2026-12-01 strongly suggests
   settings that only lived in railway.json / railway.toml stopped applying (Step 6).

## Step 2: Run the static checker

```bash
python scripts/railway_py_check.py <path-to-service-or-repo>
```

Add `--json` for machine-readable output. Exit code 1 means at least one BLOCKER was found.
Needs Python 3.9+ and only the standard library. It reads files and never writes or makes network calls.

It reports what Railway will build and run (Python root, framework, Python version and where it came
from, builder, effective start command and its source), then findings by severity. It knows about the
Config as Code cutoff: on or after 2026-12-01 it ignores railway.json / railway.toml when working out the
effective start command, because Railway does too, so the report shows what actually runs.

| Severity | Meaning |
|---|---|
| BLOCKER | Will fail the deploy. Fix first. |
| HIGH | Very likely to fail, or will break soon (e.g. config cutoff). |
| MEDIUM | Wastes resources or breaks under specific conditions. |
| INFO | Context worth knowing. |

## Step 3: Match the log to a cause

Cross-check checker findings against the log. If the log shows an error the checker did not flag,
look it up in `references/log-signatures.md`, which maps common log lines to causes and fixes.

Where the log and the checker disagree, the log wins: it shows what actually ran. A common reason is
a Start Command set in the dashboard that overrides everything in the repo.

## Step 4: Fix

Apply the smallest change that resolves the cause. Common fixes, by framework:

**FastAPI**
```bash
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
```
The module path must match the file. `app/main.py` is `app.main:app`. Railpack's auto-start runs
`main:app` from the service root, so anything else needs an explicit start command.

**Flask**
```bash
gunicorn --bind 0.0.0.0:${PORT:-8000} app:app
```

**Django**
```bash
python manage.py migrate && gunicorn yourproject.wsgi --bind 0.0.0.0:${PORT:-8000}
```
Add your Railway domain and `healthcheck.railway.app` to `ALLOWED_HOSTS`.

**Dash**: add `server = app.server` after `app = Dash(__name__)`, then:
```bash
gunicorn app:server --bind 0.0.0.0:${PORT:-8050} --workers 2
```

**Streamlit**
```bash
streamlit run app.py --server.port $PORT --server.address 0.0.0.0 --server.headless true
```

Where to put the start command, in order of preference:
1. `.railway/railway.ts` (Infrastructure as Code), if the project already uses it.
2. The service's Start Command setting in the dashboard.
3. A `Procfile` with a `web:` line. Simple and builder-agnostic.

Do **not** add new `railway.json` / `railway.toml` files. See Step 6.

Pin the Python version with a `.python-version` file (e.g. `3.12`) unless one exists. Railpack's
default may be newer than what the project's pinned dependencies support.

## Step 5: Verify

1. Re-run the checker. Expect zero BLOCKERs.
2. Run the start command locally with `PORT=8080` set, then hit `http://localhost:8080/` and the healthcheck
   path. On Windows PowerShell: `$env:PORT=8080; <command>`.
3. Redeploy (`railway up` or push). Watch the build log, then the deploy log, until the app answers on
   its public domain or the healthcheck passes.
4. If it still fails, go back to Step 3 with the new log. Do not stack more speculative changes.

## Step 6: Config as Code cutoff (railway.json / railway.toml)

Railway stops reading `railway.json` / `railway.toml` on **2026-12-01** (hard cutoff). Settings that
only live there (start command, healthcheck, builder, pre-deploy migrations) are ignored from that date,
and deploys fall back to dashboard settings and Railpack auto-detection.

If the checker reports `CAC_DEPRECATED`, tell the user plainly which situation they are in:
- **Before the cutoff (HIGH):** the next deploy after 2026-12-01 will silently lose those settings. Migrate now.
- **On or after the cutoff (BLOCKER):** those settings are already ignored. If deploys broke recently with no
  code change, this is the likely cause. The checker shows the start command Railway now falls back to.

Either way, walk them through `references/config-migration.md`. Preview first, apply only with their
go-ahead. If they need the service running immediately, use the quick fix in that file (copy the start
command and healthcheck into the service settings), then migrate properly.

## Output to the user

End with a short report:

```
Cause:      <one line, tied to a log line or checker finding>
Fixed:      <files changed and what changed>
Verified:   <local run result / redeploy result>
Still open: <anything you could not verify, e.g. dashboard overrides>
```

## Out of scope

- Non-Python services (Node, Go, etc.). Say so and stop.
- App logic bugs that happen after a healthy deploy (500s from the user's own code). Point at the
  stack trace, but that is ordinary debugging, not a deploy fix.
- Billing, plan limits and Railway outages. Check status.railway.com if every service fails at once.
