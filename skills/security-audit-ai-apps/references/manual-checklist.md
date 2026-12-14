# Manual review checklist

Regex finds dangerous calls. These are the bugs that need reading the code. Work through the
sections that apply; note "N/A" for the rest.

## Authentication
- [ ] Every non-public route requires auth. List public routes explicitly and check each is meant to be public.
- [ ] Session/JWT: signature verified, expiry enforced, algorithm pinned, secret not hardcoded or default.
- [ ] Password reset / magic links: single-use, expire, token not guessable, no user enumeration in responses.
- [ ] OAuth: `state` parameter checked; redirect URIs allow-listed.
- [ ] No debug, seed, reset or admin routes reachable in production without admin auth.

## Authorisation (the most common real bug)
- [ ] For each route that reads or changes an object by id: the code checks the object belongs to the caller
      (or the caller's org). Look for `get(id)` without a `user_id`/`org_id` filter.
- [ ] Role checks happen on the server, not just by hiding buttons in the UI.
- [ ] Mass assignment: request bodies can't set `role`, `is_admin`, `org_id`, `price`, `user_id`.
- [ ] Supabase: RLS enabled on every table with user data; no `using (true)` on sensitive tables;
      `service_role` key only on the server. Firebase: rules aren't `allow read, write: if true`.

## LLM and agent apps
- [ ] Treat model output as untrusted input: never executed, never raw HTML, never concatenated into SQL or shell.
- [ ] Prompt injection: retrieved documents, web pages, emails and tool results can contain instructions.
      What's the worst thing the model can do if it follows them? That's your real exposure.
- [ ] Tools are least-privilege: read-only where possible, scoped to the current user, destructive or external
      actions (send, pay, delete, post) require explicit human confirmation.
- [ ] Data exfiltration paths: can the model render markdown images/links to arbitrary URLs (leaks data in the URL)?
      Restrict allowed domains or strip external images.
- [ ] RAG isolation: retrieval filtered by tenant/user in the query itself, not by asking the model to ignore other docs.
- [ ] System prompt contains no secrets (assume it will be extracted).
- [ ] Cost/abuse: auth or rate limits on endpoints that call paid models; caps on input size, `max_tokens`,
      tool-call loops, and per-user daily spend.
- [ ] Logs/traces: don't store full prompts with personal data or secrets longer than needed.

## Input handling
- [ ] File uploads: size limit, type check by content not just extension, random stored names, stored outside
      the web root / in object storage, served with `Content-Disposition: attachment` or a safe content type.
- [ ] Server-side fetches of user URLs (link previews, webhooks, "import from URL", agent browsing tools): block
      private, loopback and link-local ranges after DNS resolution (SSRF to 169.254.169.254 etc.).
- [ ] Redirects use allow-listed targets.
- [ ] Deserialisation (pickle, yaml.load, torch.load) only on data you created.

## Webhooks and integrations
- [ ] Signatures verified (Stripe `constructEvent`, GitHub `X-Hub-Signature-256`, Slack signing secret) with
      constant-time comparison, and timestamps checked to stop replays.
- [ ] Third-party API keys scoped to minimum permissions.

## Web app basics
- [ ] CORS: explicit origins; never `*` or reflected origin with credentials.
- [ ] Cookies: `HttpOnly`, `Secure`, `SameSite=Lax` or `Strict`; CSRF protection for cookie-auth state-changing routes.
- [ ] Security headers on HTML responses (CSP, `X-Content-Type-Options`, frame-ancestors).
- [ ] Error responses don't leak stack traces or SQL in production.
- [ ] Rate limits on login, signup, password reset, OTP, and anything that sends email/SMS.

## Secrets and supply chain
- [ ] `.env*` ignored (except `.env.example`), no secrets in client bundles, CI logs, Docker layers or the system prompt.
- [ ] Dependencies audited (pip-audit / npm audit / osv-scanner); lockfile committed.
- [ ] CI: no `pull_request_target` running PR code with secrets; untrusted event text passed via `env:`;
      third-party actions pinned to SHAs; least-privilege `permissions:`.
- [ ] Containers run as non-root; base images pinned.
