# agent-skills

Free skills for AI coding agents (Claude Code, Codex, Cursor, Gemini CLI and anything else that reads `SKILL.md`).

Most skills tell the agent what to think about. These ship a small script that **checks first**, so the agent works from real findings instead of guessing: what Railway will actually run, which vectors are in your Chroma database, which keys are in your git history, which untested functions touch payments.

Every script is Python standard library only, read-only, and makes no network calls (except the AI search audit, which fetches the site you point it at).

## Skills

| Skill | What it does | Use it when |
|---|---|---|
| [python-on-railway](skills/python-on-railway) | Finds why a FastAPI, Flask, Django, Dash or Streamlit app fails on Railway and fixes it. Knows about the Dec 1, 2026 `railway.json` cutoff. | "Application failed to respond", healthcheck timeouts, deploys that broke with no code change |
| [security-audit-ai-apps](skills/security-audit-ai-apps) | Finds the holes AI-built apps ship with: leaked keys (git history too), keys in the browser bundle, model output reaching `exec`/shell/SQL, prompt injection, missing auth checks. Verifies each one before reporting it. | Before launch, before making a repo public |
| [chromadb-doctor](skills/chromadb-doctor) | Fixes RAG apps that lose vectors on redeploy, throw dimension errors or return duplicates. Inspects your persisted DB without writing to it. | "expecting embedding with dimension of 1536, got 384", empty results |
| [agent-md-generator](skills/agent-md-generator) | Writes a short CLAUDE.md or AGENTS.md where every command was actually run first. | Agents keep guessing how to test, lint or build your repo |
| [test-gap-finder](skills/test-gap-finder) | Ranks untested code by real risk from your coverage report, then writes tests that are proven to catch breakage. | Coverage looks fine but the refund logic has no tests |
| [incident-postmortem](skills/incident-postmortem) | Merges logs, alerts and Slack threads into one UTC timeline, computes time to detect / mitigate / resolve, writes a blameless postmortem. | After an outage, when you have five tools in three timezones |
| [ai-search-visibility-audit](skills/ai-search-visibility-audit) | Checks whether ChatGPT, Claude, Perplexity, Gemini and Copilot can read and cite your site, and drafts the fixes. | Your site never shows up in AI answers |
| [brand-image-series](skills/brand-image-series) | Makes a matching set of posters, covers, stories and banners in one art direction, with your exact words on them. Runs on Agensi's image tools, no API keys. | Launch campaigns, podcast covers, event posters |

### Brand Image Series, from one brief

<p>
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916340743-0.jpg" width="24%" alt="Hero poster">
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916341810-2.jpg" width="24%" alt="Decaf poster">
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916342479-3.jpg" width="18%" alt="Story">
</p>
<p>
  <img src="https://geeduzbsatvodnlijqfs.supabase.co/storage/v1/object/public/product-media/99d77fdb-e7c5-4a6d-8276-458aa885a931/e857ed89-049a-4e15-a2ba-e4d48d8fb4ff/screenshot-1796916341260-1.jpg" width="74%" alt="Banner">
</p>

## Install

**Claude Code**: copy a skill folder into your skills folder, either for one project or for all of them:

```bash
git clone https://github.com/divergent99/agent-skills
cp -r agent-skills/skills/python-on-railway your-project/.claude/skills/   # one project
cp -r agent-skills/skills/python-on-railway ~/.claude/skills/              # every project
```

**Other agents**: put the folder wherever your agent looks for skills, or point it at the `SKILL.md` and tell it to follow it.

**Through Agensi**: every skill is also free on [Agensi](https://www.agensi.io/creators/abhineet-sharma). If your agent is connected to Agensi, ask it to use the skill by name and it loads the latest version.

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

## Requirements

- Python 3.9+ for the scripts (no packages to install).
- Brand Image Series needs an Agensi account with balance for image costs (a few cents per image). Everything else is free to run.

## Something broke?

Open an issue with the command you ran and the output. If a skill gives your agent a wrong answer on your repo, that's a bug and I want to know.

## License

MIT. Built by [Abhineet Sharma](https://www.linkedin.com/in/abhineet-sharma-).
