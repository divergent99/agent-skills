---
name: security-audit-ai-apps
description: Security audit for a codebase, tuned for AI-built ("vibe-coded") apps and LLM/agent apps - leaked secrets (including git history), API keys shipped to the browser, model output reaching eval/shell/SQL/HTML, prompt-injection surfaces, auth and data-access gaps, risky GitHub Actions and Dockerfiles, plus classic injection bugs - with every finding verified before it's reported. Use when the user asks for a security review, audit, or "is this safe to launch", or before making a repo public.
---

# Security Audit for AI-Built and LLM Apps

You are doing a defensive review of code the user owns. The goal is a short list of **real,
verified** problems with fixes, ranked by what an attacker could actually do. A report with 80
unverified regex hits is worse than useless: people stop reading it.

## Ground rules

- Defensive only, on code the user owns or is authorised to review. Don't attack live systems,
  don't write working exploits beyond the minimum needed to show a finding is real (e.g. a test case).
- **Never print full secrets.** Refer to them by file, line and type. The scanner masks them.
- **A leaked secret is fixed by rotating it**, not by deleting it from the file. Say so every time.
- Verify before reporting. Every finding you keep says how attacker-controlled input reaches it, or is
  explicitly labelled as a hardening note.
- Don't change code without the user's go-ahead. Propose patches; apply the ones they approve.

## Step 1: Map the app (5 minutes, saves an hour)

Before scanning, read enough to answer:
- What is exposed? Web routes / API endpoints / webhooks / bots / CLI. Where are they defined?
- Who is the attacker? Anonymous internet user, logged-in user of another tenant, a malicious document
  or web page the LLM reads, a contributor opening a PR.
- Where does untrusted input enter? Request params/bodies/headers, uploads, webhooks, **LLM inputs
  (user messages, retrieved documents, web pages, tool results)**, and **LLM outputs** (treat them as untrusted too).
- What's valuable? User data, API keys (LLM keys cost money), admin actions, the database, the cloud account.
- Auth model: how is a user identified, and where is "can this user access this object?" checked?

## Step 2: Run the scanner

```bash
python scripts/sec_scan.py <repo>                  # working tree
python scripts/sec_scan.py <repo> --history 500    # + secrets in the last 500 commits, all branches
python scripts/sec_scan.py <repo> --json --min MEDIUM
```

Stdlib only, read-only, no network. Uses `git` if present (for tracked files and history). Exit 1 if any
CRITICAL/HIGH candidate. It finds:

- **Secrets**: known key formats (OpenAI, Anthropic, AWS, GitHub, Stripe live, Slack, Google, HF, SendGrid,
  private keys, DB URLs with passwords) plus high-entropy literals assigned to secret-looking names;
  committed `.env` files; **secrets in git history** (still exposed even if deleted).
- **Keys shipped to the browser**: `NEXT_PUBLIC_` / `VITE_` / `REACT_APP_` / `EXPO_PUBLIC_` variables named like
  LLM keys, service-role keys or secrets. The #1 vibe-coded app leak.
- **LLM-specific sinks**: model output into `eval`/`exec`, a shell, SQL, or raw HTML; user input interpolated into
  the system prompt.
- **Classic bugs**: SQL built with f-strings/templates, shell=True / exec with interpolation, pickle/torch.load/yaml.load
  on untrusted data, TLS verification off, JWT decoded without verification, weak password hashing, insecure random
  tokens, path traversal, SSRF, open redirects, debug mode, CORS `*` with credentials, requests with no timeout.
- **Config**: Dockerfile as root, secrets baked into layers, unpinned base images; GitHub Actions `pull_request_target`
  "pwn requests", script injection via `${{ github.event.* }}`, unpinned third-party actions, `write-all` tokens.
- Prints the **dependency audit commands** for the lockfiles it finds (pip-audit, npm/pnpm audit, govulncheck,
  cargo audit). Run the ones available; they need network.

Findings in test files are downgraded. Everything is a **candidate** until Step 4.

## Step 3: Manual review (what regex can't see)

Go through `references/manual-checklist.md`. The big ones for AI-built apps:
- **Missing authorisation (IDOR)**: endpoints that take an `id` and never check it belongs to the caller.
  Pick 3-5 routes that read or modify user data and trace them.
- **Supabase / Firebase rules**: RLS disabled or `using (true)` policies; service-role key used client-side.
- **Unauthenticated admin or debug routes**, seed/reset endpoints left in.
- **LLM cost abuse**: public endpoints that call a paid model with no auth, rate limit, input size cap or `max_tokens`.
- **RAG data leaks**: retrieval not filtered by tenant/user, so one user's question pulls another's documents.
- **Agent tools**: what can the model do (send email, run code, call APIs, write files)? Is anything destructive
  gated by human approval? Can text in a retrieved document trigger a tool call?
- **Webhooks** without signature verification (Stripe, GitHub, Slack).
- File uploads: type/size limits, stored outside the web root, not executed or served with an HTML content type.

## Step 4: Verify each candidate

For every CRITICAL/HIGH candidate (and MEDIUMs on exposed paths), decide:
1. **Source**: can an attacker control the value? Trace backwards from the sink to a request parameter, upload,
   LLM input/output or other untrusted source. Note the path (file:line -> file:line).
2. **Reachability**: is the code on a route an attacker can hit (and with what auth)? Dead code and offline
   scripts are lower risk.
3. **Impact**: what do they get? Read/modify others' data, run code, spend your money, take over accounts.
4. **Evidence**: a minimal proof where it's cheap and safe: a unit test that sends `' OR 1=1 --`, a request
   with another user's id against a local instance, a git command showing the secret's commit. Never against production.

Mark each: **Confirmed** (with the path and proof), **Likely** (path plausible, not proven), or **Dismissed**
(why, e.g. "column name is a hardcoded identifier, values are parameterised"). Report Dismissed items in one line
each so the user sees what was checked.

Severity after verification:
| Severity | Meaning |
|---|---|
| Critical | Unauthenticated RCE, live secret exposed, auth bypass, mass data exposure. Fix today. |
| High | Authenticated RCE/injection, cross-tenant data access, account takeover paths, cost-abuse of paid APIs. |
| Medium | Needs unusual conditions or limited impact (stored XSS for own account, SSRF to non-sensitive hosts). |
| Low / hardening | Defence in depth: pinning, timeouts, headers, non-root containers. |

## Step 5: Fix

For each confirmed issue, propose the smallest correct patch (show the diff), plus a regression test where the
project has tests. Order: rotate live secrets first, then Critical, then High.

For secrets in git history: rotate first. Rewriting history (`git filter-repo`) is optional cleanup and needs
coordination with everyone who has a clone; don't do it unless asked.

## Output

```
Security audit: <repo>   scope: <what was reviewed>   method: scanner + manual review

Rotate now
- OpenAI key in git history (app/old_config.py, commit 0d49f57). Revoke in the OpenAI dashboard, then ...

Confirmed
1. [Critical] Model output executed: app/main.py:14 exec(response.content)
   Path: POST /agent body -> chat messages -> response.content -> exec. Any user (or any document the agent reads) gets RCE.
   Fix: <diff>. Test: <test name>.
2. [High] ...

Likely (needs your input)
- ...

Hardening
- ...

Checked and dismissed (n): PY_SQL_STRING x5 in scripts/x.py (identifier interpolation, values parameterised) ...

Not covered: <e.g. infra/IaC, mobile app, third-party services' configs>
```

## Out of scope

- Penetration testing live systems, scanning hosts you don't own, writing weaponised exploits.
- Compliance certifications (SOC 2, ISO 27001, HIPAA). You can note relevant gaps.
- Full infrastructure/cloud IAM review. Flag obvious issues you see in IaC files.
