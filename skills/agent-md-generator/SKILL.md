---
name: agent-md-generator
description: Write or refresh a CLAUDE.md, AGENTS.md (or .cursorrules / copilot-instructions / GEMINI.md) for any repo, with every command actually run and verified first. Use when the user wants to onboard coding agents to a project, create or update agent instructions, or fix an agent file that has gone stale or bloated.
---

# Agent Instructions Generator (CLAUDE.md / AGENTS.md)

You are writing the file a coding agent reads at the start of every session in this repo. It is
loaded into context every time, so every line costs tokens on every task. The goal is a short file
containing only things the agent **cannot quickly work out by itself** and **will get wrong without**.

Bad agent files are long, generic ("write clean code", "follow best practices"), restate the
README, and list commands nobody checked. Yours will be short, specific, and verified.

## Ground rules

- **Only write what you verified.** Every command in the file must have been run successfully in
  this session, or be marked `(not verified: <reason>)`.
- Read-only until the user approves the final file. Running a project's own test/lint/build commands
  is fine; anything that deploys, migrates a real database, publishes, or costs money is not. Ask first.
- Never put secret values in the file. Env var **names** only.
- Don't invent conventions. If the code is inconsistent, say what the majority does, or leave it out.
- If an agent file already exists, you are **editing** it: keep what is still true, cut what is stale
  or generic, and show a diff.

## Step 1: Collect facts

```bash
python scripts/repo_facts.py <repo-root>          # Markdown
python scripts/repo_facts.py <repo-root> --json   # machine-readable
```

Stdlib only, read-only, no network. It reports languages, package managers (from lockfiles), tool
configs, every package.json / pyproject.toml (including in subfolders), Makefile / justfile /
Taskfile targets, CI `run:` steps, env var names from `.env.example`, test locations, top-level
layout, existing agent files, and a **candidate command list** with where each came from.

If you can't run scripts, gather the same facts by reading those files directly.

Then read, briefly:
- The README's setup section and any CONTRIBUTING.md.
- 2-3 representative source files per main area (e.g. one route, one component, one test), to see
  real conventions: import style, error handling, naming, where things live.
- Recent history if git is available: `git log --oneline -20` (commit message style) and
  `git log --stat -5` (what areas change together).

## Step 2: Verify commands

For each candidate command an agent will need (install, dev server, test, single test, lint,
format, typecheck, build):

1. Prefer the form CI uses. CI is the closest thing to ground truth about what must pass.
2. Run it. Use a timeout. Dev servers: start, confirm it binds, stop it.
3. Record: works / fails (with the one-line reason) / skipped (why, e.g. needs a database or a paid API key).
4. Find the **single-test** form, because agents run that most: e.g. `pytest tests/test_x.py::test_name -q`,
   `pnpm vitest run src/a.test.ts -t "name"`, `go test ./pkg/... -run TestName`, `cargo test name`.
   Verify it on one real test.

If install is needed to run anything, ask before installing dependencies into the user's environment.
If a command fails because of the environment (missing tool, no DB), the file should say what's
needed, not pretend the command works.

## Step 3: Decide what goes in

Include a line only if **both** are true: the agent can't learn it in under a minute from the code,
and getting it wrong wastes real time or breaks something. Good candidates:

- **Commands**: the verified ones, with the working directory if it's a monorepo.
- **Gotchas**: things that bite. Examples: "Run from `api/`, not the root", "Tests need `docker compose up db`
  first", "Never edit `src/generated/`; run `pnpm codegen`", "`main` is protected, CI requires lint + types",
  "Migrations: always `alembic revision --autogenerate`, never hand-edit old ones".
- **Where things live**, only when non-obvious: "Business logic in `services/`, routes stay thin".
- **Conventions the linter doesn't enforce** and the code consistently follows: error type, logging
  helper, how API responses are shaped, state management choice.
- **Boundaries**: files or dirs not to touch, actions that need human sign-off.
- **Definition of done**: what to run before saying a task is finished.

Leave out:
- Anything the linter/formatter/type checker already enforces.
- Generic advice ("write tests", "be careful", "use meaningful names").
- Directory trees that `ls` shows, dependency lists, the project's marketing description.
- Anything you couldn't verify, unless marked as such.

## Step 4: Write it

Target **40-120 lines**. Hard ceiling ~200; if longer, it's padded. Use this shape and drop any
section that would be empty:

```markdown
# <Project> - agent notes

<One or two sentences: what this is, the stack, how it's split (e.g. "Next.js app in web/, FastAPI in api/").>

## Commands
- Install: `...`
- Dev: `...` (serves on :3000)
- Test all: `...`
- Test one: `...`
- Lint / format: `...`
- Typecheck: `...`
- Build: `...`

## Before you say it's done
Run `<lint>`, `<typecheck>` and `<tests>` (what CI runs). All must pass.

## Gotchas
- ...

## Conventions
- ...

## Don't
- Don't edit `...` (generated).
- Don't commit `.env*`. Required vars: `A`, `B` (see `.env.example`).
```

Write imperatively and specifically. "Use `logger` from `app/core/log.py`, not `print`" beats "use proper logging".

**Which file?**
- `AGENTS.md` is the cross-tool convention (Codex, Cursor, Gemini CLI, Copilot agents and others read it).
- Claude Code reads `CLAUDE.md`. If the user wants one source of truth, make `AGENTS.md` the full file
  and have `CLAUDE.md` contain just `@AGENTS.md` (Claude Code imports referenced files), or write both
  with the same content if they prefer. Ask which they want when it isn't clear.
- Monorepo: one root file for shared rules, plus a short file per package only where that package
  differs (its own commands, its own gotchas). Nested files are read when working in that folder.
- Cursor: `.cursor/rules/*.mdc`; Copilot: `.github/copilot-instructions.md`. Same content, their format.

## Step 5: Review and hand over

1. Show the user the file (or a diff, for an existing one) plus a short verification table:

```
Command                     Status     Note
pnpm --dir web test         works      12 passed, 4s
uv run pytest -q (api/)     works      48 passed
pnpm --dir web dev          works      :3000
make migrate                skipped    needs DATABASE_URL
```

2. Point out anything you were unsure about so they can correct it.
3. Write the file only after they approve. Don't commit unless asked.

## Refreshing an existing file

Run the same flow, then classify each existing line: still true (keep), stale (fix, e.g. renamed
script), generic (cut), unverifiable (mark or ask). Report what you cut and why. Shrinking a bloated
file is usually the biggest win.

## Out of scope

- Writing the README or user-facing docs. Different audience; say so and offer separately.
- Setting up the toolchain itself (adding a linter, writing CI). You can note gaps you found.
