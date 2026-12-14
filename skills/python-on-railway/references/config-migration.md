# Migrating off railway.json / railway.toml

Railway deprecated Config as Code (`railway.json` / `railway.toml`, one file per service) in favour of
Infrastructure as Code (`.railway/railway.ts`, one file per project). Railway reads existing files only
until **2026-12-01**, a hard cutoff. New services cannot opt into Config as Code.

What happens at the cutoff: whatever lives only in the old file (start command, healthcheck path,
builder, pre-deploy migrations) is no longer applied. The service falls back to dashboard settings
and Railpack auto-detection. For Python repos, that usually means the wrong start command (see
`RAILPACK_FASTAPI_ASSUMES_MAIN` in the checker). If you are past the cutoff and the service is down,
do the quick fix at the bottom first, then migrate properly.

## Before you start

- Railway CLI installed, logged in, and linked to the project (`railway status`).
- Node available. IaC needs the `railway` npm package in the repo: `npm install railway`.
  Python authoring (`--lang py`) exists but is in beta. TypeScript is the stable path, even for Python apps.
- Note the current settings by reading the old file, so you can confirm nothing gets lost.

## Steps

Run these with the user. Steps 3 and 6 change live configuration: get an explicit yes first.

1. **Preview** (writes nothing):
   ```bash
   railway config migrate
   ```
2. **Write the IaC file** (does not change Railway yet):
   ```bash
   railway config migrate --apply            # all services
   railway config migrate --apply --service api   # one service
   ```
3. **Cut over.** This clears the Config File path on each declared service. Before the cutoff, deploys
   keep reading the old file until this runs. No deployment is created.
   ```bash
   railway config migrate cutover
   ```
   Check at any point: `railway config migrate status`. Roll back: `railway config migrate undo`.
4. **Import and compare.**
   ```bash
   railway config pull
   railway config plan
   ```
   A clean import reports the configuration is already up to date.
5. **Review the plan.** Confirm the start command, healthcheck and builder match the old file. Do not
   apply a plan that deletes a volume or database the user wants to keep.
6. **Apply.**
   ```bash
   railway config apply
   ```
7. **Delete the old file last.** Remove `railway.json` / `railway.toml` only after cutover, then push.
   If a Config File path is still set when the file is gone, the build fails with "config file not found".
8. **Redeploy and verify** with SKILL.md Step 5.

## Minimal `.railway/railway.ts` for a FastAPI service

Use this when writing the file by hand (e.g. `railway config pull --force` and then editing):

```ts
import { defineRailway, project, service } from "railway/iac";

export default defineRailway(() => {
  const api = service("api", {
    start: "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}",
    healthcheck: "/health",
  });

  return project("my-project", {
    resources: [api],
  });
});
```

Key mapping from the old file: `deploy.startCommand` becomes `start`, `build.buildCommand` becomes
`build`, `deploy.healthcheckPath` becomes `healthcheck`. For anything else, check the IaC reference
in Railway's docs before guessing. The DSL is new and still changing.

## Quick fix / lower-effort fallback

If the service needs to be up now, or the user does not want IaC yet: copy the start command and
healthcheck path from the old file into the service settings in the dashboard, clear the Config File
path, delete the file, and redeploy. Or put the start command in a `Procfile`. Either works regardless
of the cutoff.
