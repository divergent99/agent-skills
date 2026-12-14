# Log signatures: what the error means on Railway

Search this file for a distinctive fragment of the log line. Each entry: **cause**, then **fix**.

## Build phase

### `ERROR: Could not find a version that satisfies the requirement X==N` / `No matching distribution found`
**Cause:** The pinned version has no wheel for the Python version Railpack chose (often a newer
default than the one used locally), or the package does not exist on Linux.
**Fix:** Pin Python in `.python-version` to the version used locally. Otherwise relax the pin.

### Garbled package names, `\x00`, `Invalid requirement: '\ufeff...'` or `ÿþ`
**Cause:** requirements.txt saved as UTF-16 or with a BOM. Usually from `pip freeze > requirements.txt`
in Windows PowerShell.
**Fix:** Re-save as UTF-8. PowerShell: `pip freeze | Out-File -Encoding utf8 requirements.txt`.

### `No such file or directory: '/C:/b/abs_...'` or `file:///` paths in pip output
**Cause:** `pip freeze` inside a conda env writes local build paths.
**Fix:** Replace those lines with normal pins. `pip list --format=freeze` avoids them.

### `Could not find a version that satisfies the requirement pywin32`
**Cause:** Windows-only package.
**Fix:** Remove it or add a marker: `pywin32; sys_platform == "win32"`.

### `pg_config executable not found`
**Cause:** `psycopg2` building from source without libpq headers.
**Fix:** Use `psycopg2-binary` or `psycopg[binary]`.

### Build runs very long, then `no space left on device` or the image is several GB
**Cause:** CUDA torch wheels, often pulled in by `sentence-transformers`.
**Fix:** Install CPU torch from the PyTorch CPU index, or use a hosted embeddings API.

### Build log shows no Python provider / Railpack cannot work out how to build the app
**Cause:** The Python project is in a subfolder (monorepo) and the Root Directory is not set, or there is
no requirements.txt / pyproject.toml / Pipfile / root entry file.
**Fix:** Set the service Root Directory to the folder that holds the dependency file.

### `config file not found` (railway.json / railway.toml)
**Cause:** The service still has a Config File path set, but the file was deleted.
**Fix:** Clear the path (`railway config migrate cutover`) or restore the file until migration is done.

## Deploy phase (crash on start)

### Deploys started failing on or after 2026-12-01 with no code change
**Cause:** Railway stopped reading `railway.json` / `railway.toml` (Config as Code cutoff). A start command,
healthcheck path or builder that only lived there no longer applies, so Railpack auto-detects instead.
Typical result for FastAPI: `Could not import module "main"`. For Flask: `gunicorn main:app` failing.
**Fix:** Copy the start command and healthcheck into the service settings to get running, then migrate
to IaC (references/config-migration.md). The checker reports this as `CAC_DEPRECATED` (BLOCKER).

### `Error loading ASGI app. Could not import module "main"`
**Cause:** Start command (or Railpack's FastAPI default `uvicorn main:app`) points at a module that does
not exist at the service root. Also the usual symptom when a railway.json start command stopped applying.
**Fix:** Use the dotted path to the real file, e.g. `app.main:app`, `src.api:app`, set as an explicit start command.

### `Error loading ASGI app. Attribute "app" not found in module`
**Cause:** The app object has a different name, or is created inside a function.
**Fix:** Use the right name, or `uvicorn --factory module:create_app`.

### `ModuleNotFoundError: No module named 'app'` (with a package layout)
**Cause:** The working directory is not the folder containing the package, or imports assume a different root.
**Fix:** Set the Root Directory correctly. Make imports absolute from that root.

### `Error: '$PORT' is not a valid port number` / `invalid int value: '$PORT'`
**Cause:** Dockerfile exec-form `CMD ["...", "$PORT"]`. The variable is never expanded.
**Fix:** `CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]`.

### `gunicorn: command not found` / `uvicorn: not found`
**Cause:** The server package is not in the dependencies.
**Fix:** Add `gunicorn` or `uvicorn[standard]`.

### `TypeError: __call__() missing 1 required positional argument: 'send'`
**Cause:** An ASGI app (FastAPI/Starlette) served by gunicorn's default WSGI worker.
**Fix:** `gunicorn -k uvicorn.workers.UvicornWorker ...`, or run uvicorn directly.

### `Worker (pid:N) was sent SIGKILL! Perhaps out of memory?` / container restarts with no traceback
**Cause:** OOM. Usually too many workers, each loading models or large imports.
**Fix:** Cut workers to 1-2. Load models lazily or once per process. Scale with replicas.

### `KeyError: 'OPENAI_API_KEY'` or similar, right at import
**Cause:** The variable is set in a local .env but not on the Railway service. Railway does not read .env.
**Fix:** Add the variable to the service, then redeploy.

## Healthcheck / routing

### `Application failed to respond` (public URL) with a running process
**Cause:** The app listens on 127.0.0.1 or on a port other than `$PORT`.
**Fix:** `--host 0.0.0.0 --port ${PORT:-8000}`. If the port is fixed on purpose, set a `PORT` service variable to match.

### `Healthcheck failed!` after `Attempt #N failed with service unavailable`
**Cause:** Same as above, the healthcheck path returns non-2xx, or startup takes longer than the timeout
(300s by default).
**Fix:** Bind correctly. Make the healthcheck route cheap (no DB or model calls). Raise
`RAILWAY_HEALTHCHECK_TIMEOUT_SEC` only if startup is legitimately slow.

### `Attempt #N failed with status 400`
**Cause:** Host validation rejects `healthcheck.railway.app` (Django `ALLOWED_HOSTS`, `TrustedHostMiddleware`).
**Fix:** Allow that host plus your `*.up.railway.app` / custom domain.

### Deploy succeeds, but static files 404 (Django)
**Cause:** `collectstatic` not run, or no static file serving in production.
**Fix:** Add WhiteNoise and run `collectstatic` in the build or a pre-deploy step.
