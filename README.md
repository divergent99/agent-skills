<p align="center">
  <img src="assets/banner.svg" alt="agent-skills: skills that check before they answer" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/skills-8-ff2e88?style=flat-square" alt="8 skills">
  <img src="https://img.shields.io/badge/python-stdlib%20only-7ef0ff?style=flat-square&logo=python&logoColor=white" alt="Python stdlib only">
  <img src="https://img.shields.io/badge/API%20keys-none-ffd166?style=flat-square" alt="No API keys">
  <img src="https://img.shields.io/badge/license-MIT-a78bfa?style=flat-square" alt="MIT license">
  <img src="https://img.shields.io/badge/price-free-22c55e?style=flat-square" alt="Free">
</p>

<p align="center">
  <b>Claude Code</b> · <b>Codex</b> · <b>Cursor</b> · <b>Gemini CLI</b> · anything that reads <code>SKILL.md</code>
</p>

---

## Your agent guesses. These check.

Ask an agent why your deploy failed and it'll give you five plausible reasons. Ask it with one of these skills and it runs a script first, reads what's actually there, and tells you the one that's true.

Every skill ships a small **read-only** script (Python standard library, nothing to install) that does the looking. The agent does the thinking and the fixing. Then it proves the fix worked.

## See it work

A FastAPI app that deployed fine in November and broke on December 1 with no code change:

```console
$ python scripts/railway_py_check.py myapi

Start command   : uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}
  from          : Railpack auto-detect (no explicit start command found in repo)
------------------------------------------------------------------------
BLOCKER: 2  MEDIUM: 1

[BLOCKER] CAC_DEPRECATED: railway.json (Config as Code) is no longer read:
          Railway stopped on 2026-12-01
    why:  Start commands and healthchecks that only live in this file are now
          ignored. If deploys broke recently with no code change, this is it.

[BLOCKER] RAILPACK_FASTAPI_ASSUMES_MAIN: Railpack will run `uvicorn main:app`
          but there is no root main.py
    why:  Your FastAPI app appears to live in: app/main.py
    fix:  uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

Your agent wouldn't have guessed that. The script just knew.

<details>
<summary><b>And a security audit on a vibe-coded AI app</b></summary>

```console
$ python scripts/sec_scan.py .

Counts: CRITICAL=5  HIGH=15  MEDIUM=5  LOW=5
These are CANDIDATES. Verify each one before reporting it.

[CRITICAL] LLM_OUTPUT_TO_EXEC  app/main.py:14
  > exec(response.content)
  Why: A prompt injection (from a user, a web page or a document) becomes
       remote code execution.

[CRITICAL] GHA_PWN_REQUEST  .github/workflows/ci.yml
  > pull_request_target + checkout of PR head
  Why: Runs untrusted fork code with repo secrets and a write token.

[CRITICAL] PY_JWT_NO_VERIFY  app/main.py:24
  > jwt.decode(t, options={"verify_signature": False})
  Why: Anyone can forge tokens.
```

Then the agent traces each one to see if an attacker can actually reach it, writes a safe test to prove it, and throws out the false alarms. You get a short list of real problems, not 80 regex hits.

</details>

## The skills

| | Skill | Fixes the moment when... |
|:-:|---|---|
| 🚂 | **[python-on-railway](skills/python-on-railway)** | Railway says *"Application failed to respond"*, the healthcheck times out, or a deploy broke with no code change after the Dec 1 `railway.json` cutoff. FastAPI, Flask, Django, Dash, Streamlit. |
| 🔐 | **[security-audit-ai-apps](skills/security-audit-ai-apps)** | You're about to launch something AI wrote. Finds leaked keys (git history too), keys in your browser bundle, model output reaching `exec`/shell/SQL, prompt injection, missing auth checks. |
| 🧠 | **[chromadb-doctor](skills/chromadb-doctor)** | Your RAG bot forgets everything after a redeploy, says *"expecting embedding with dimension of 1536, got 384"*, or returns the same chunk five times. |
| 📜 | **[agent-md-generator](skills/agent-md-generator)** | Your agent keeps guessing how to test, lint and build. Writes a short CLAUDE.md / AGENTS.md where every command was actually run first. |
| 🎯 | **[test-gap-finder](skills/test-gap-finder)** | Coverage says 80% but the refund logic has zero tests. Ranks untested code by real risk, writes tests, then breaks the code on purpose to prove they catch it. |
| 🚨 | **[incident-postmortem](skills/incident-postmortem)** | The outage is over and the evidence is in five tools and three timezones. One UTC timeline, time to detect / mitigate / resolve, a blameless write-up where every claim cites a source. |
| 🔎 | **[ai-search-visibility-audit](skills/ai-search-visibility-audit)** | ChatGPT and Perplexity never cite your site. Checks robots.txt per AI bot, CDN rules that silently block them, JS-only pages they can't read, then drafts the fixes. |
| 🎨 | **[brand-image-series](skills/brand-image-series)** | You need a poster, a story and a banner that look like one campaign, with your exact words spelled right on all of them. |

## Brand Image Series: one brief, four formats

The one non-dev skill in here. Pick a look (VHS cover, movie one-sheet, streetwear, risograph, storybook storefront and more), write the words, get a set that matches. Runs on [Agensi](https://www.agensi.io/skills/brand-image-series-matching-posters-covers-ads)'s image tools, so no API keys.

<p align="center">
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916340743-0.jpg" width="27%" alt="Hero poster">
  &nbsp;
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916341810-2.jpg" width="27%" alt="Decaf poster">
  &nbsp;
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916342479-3.jpg" width="20.5%" alt="9:16 story">
</p>
<p align="center">
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916341260-1.jpg" width="77%" alt="16:9 banner">
</p>

The first try at that banner came back as three covers tiled side by side with fake neon signs. The skill now knows that failure and how to fix it. That's the point of all of these: the failure modes are written down, so your agent doesn't rediscover them on your dime.

## Install in 30 seconds

```bash
git clone https://github.com/divergent99/agent-skills

# Claude Code, one project
cp -r agent-skills/skills/python-on-railway your-project/.claude/skills/

# Claude Code, every project
cp -r agent-skills/skills/python-on-railway ~/.claude/skills/
```

Other agents: drop the folder wherever your agent loads skills from, or point it at the `SKILL.md` and say "follow this".

Then just describe your problem. *"My Railway deploy is failing"* is enough.

<details>
<summary><b>Prefer Agensi?</b> Every skill is there too, free.</summary>

If your agent is connected to [Agensi](https://www.agensi.io/creators/abhineet-sharma), ask for the skill by name and it loads the latest version.

| Skill | On Agensi |
|---|---|
| python-on-railway | [Python on Railway: Fix the Deploys That Fail](https://www.agensi.io/skills/python-on-railway-fix-the-deploys-that-fail) |
| security-audit-ai-apps | [Security Audit for AI-Built Apps](https://www.agensi.io/skills/security-audit-for-ai-built-apps-leaked-keys-ai-risks) |
| chromadb-doctor | [ChromaDB Doctor](https://www.agensi.io/skills/chromadb-doctor-fix-lost-vectors-embedding-errors) |
| agent-md-generator | [CLAUDE.md & AGENTS.md Generator](https://www.agensi.io/skills/claude-md-agents-md-generator-verified-commands) |
| test-gap-finder | [Test Gap Finder](https://www.agensi.io/skills/test-gap-finder-test-the-risky-code-first) |
| incident-postmortem | [Incident Postmortem Writer](https://www.agensi.io/skills/incident-postmortem-writer-blameless-sourced-with-ttd-ttr) |
| ai-search-visibility-audit | [AI Search Visibility Audit](https://www.agensi.io/skills/ai-search-visibility-audit-get-cited-by-chatgpt-perplexity) |
| brand-image-series | [Brand Image Series](https://www.agensi.io/skills/brand-image-series-matching-posters-covers-ads) |

</details>

## The rules every skill follows

- **Look before talking.** A script reads the real state first: your repo, your database, your logs, your coverage report.
- **Read-only by default.** Scripts never write to your project or call the network (except the AI search audit, which fetches the site you point it at). Changes happen only when you agree to a fix.
- **Nothing to install.** Python 3.9+ standard library. No pip, no API keys, no accounts.
- **Verify, don't vibe.** Findings get checked before they're reported. Fixes end with proof: a passing redeploy, a known-answer query, a test that fails when the code breaks.
- **Say what's not covered.** Each skill lists what it can't see, so you know when to look yourself.

## Found a bug?

If a skill gives your agent a wrong answer on your repo, that's a bug and I want it. [Open an issue](https://github.com/divergent99/agent-skills/issues) with the command you ran and what came out.

If one of these saved you an hour, a ⭐ helps other people find it.

## License

MIT. Built by [Abhineet Sharma](https://www.linkedin.com/in/abhineet-sharma-) with [Claude](https://claude.ai).
