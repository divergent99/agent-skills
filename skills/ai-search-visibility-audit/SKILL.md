---
name: ai-search-visibility-audit
description: Audit whether ChatGPT, Claude, Perplexity, Gemini/AI Overviews and Copilot can find, read and cite a website (GEO / AEO / LLM SEO), then fix it - AI crawler access in robots.txt and CDN bot rules, JavaScript-only content, structure, schema and freshness - and test real queries. Use when someone asks why AI assistants don't mention or cite their site, wants a GEO or AI search audit, or is preparing pages to be cited by AI.
---

# AI Search Visibility Audit (GEO)

You are auditing a site for AI answer engines. Be honest about what's knowable: nobody can guarantee
citations, and engines change constantly. What you *can* do with confidence is make sure nothing
technical is stopping assistants from reading the site, and that pages are easy to extract and quote.
Fix access first, then content. Most sites that are "invisible to ChatGPT" are blocked or render
empty without JavaScript, not under-optimised.

## Ground rules

- Evidence over vibes. Every finding cites the check, file or query result behind it.
- Don't promise rankings or citation counts. Give a readiness score and say it's a heuristic.
- Never recommend manipulation: fake reviews, hidden text, keyword-stuffed "AI prompts" in pages,
  cloaking (showing bots different content), or spammy self-citations. These get sites penalised.
- Respect the owner's choices: blocking *training* bots is legitimate. Explain the trade-off; don't override it.
- Don't edit the live site, robots.txt or CDN settings without the user's go-ahead. Draft changes; they apply.

## Step 1: Scope

Ask for (or pick, if they say "just do it"):
1. The site and **3-6 key pages**: home, pricing, the main product/service page, top 1-2 articles, and
   any page they specifically want cited.
2. **5-10 real questions** their customers would ask an assistant ("best X for Y", "X vs Z", "how much does X cost",
   "how to do <task> with X"). These drive the query test in Step 4.
3. 2-3 competitors they lose to, if they know.

## Step 2: Technical check per page

```bash
python scripts/geo_check.py https://site.com/pricing
python scripts/geo_check.py https://site.com/pricing --json
python scripts/geo_check.py --html saved.html --robots robots.txt    # offline / staging
```

Stdlib only. Live mode makes a handful of GET requests to that site only (the page, robots.txt,
llms.txt, sitemap.xml, plus one request with an AI-crawler user-agent); add `--no-probe` to skip that one.
It writes nothing.

It reports, for the page's exact path:
- **AI crawler access**: allow/block per bot (OpenAI, Anthropic, Perplexity, Google, Microsoft, Apple,
  Meta, Common Crawl and others) using proper robots.txt matching (per-bot groups override `*`, longest rule wins,
  `*`/`$` wildcards), split into **search** (answers and citations), **user** (fetches when a user shares the link)
  and **training** bots. Also noindex/nosnippet in meta tags or headers, and whether an AI user-agent gets a
  403/challenge from a WAF when a browser doesn't.
- **Renderability**: how much text exists in raw HTML. Most AI crawlers don't run JavaScript, so a client-only SPA looks empty.
- **Structure**: title, meta description, single H1, subheadings, question-style headings, answer-first opening, lists/tables.
- **Structured data**: JSON-LD types, parse errors, missing Article fields.
- **Trust/freshness**: dates, author, concrete figures, outbound sources. llms.txt presence (low priority, see below).

Score: 0-100 weighted (access 35, render 20, structure 20, schema 15, trust 10), capped at 35 if any BLOCKER.

If you can't run scripts, check the same things by fetching robots.txt and viewing page source manually.
If live fetching is blocked in your environment, ask the user to save the page HTML (view-source) and robots.txt.

## Step 3: Read the pages like an assistant would

The script can't judge content. For each key page, read the raw text and ask:
- Does the first paragraph answer the page's main question in 1-3 sentences?
- Are the facts an assistant would quote (price, limits, specs, who it's for, comparisons) stated plainly in text,
  not only in images, tabs, or behind "contact sales"?
- Does each section stand alone if lifted out of context (assistants quote passages, not pages)?
- Is it clear who wrote it and when it was last updated?
- Is there anything here a competitor's page doesn't say? Unique data, original numbers, clear opinions win citations.

## Step 4: Test real queries

Run the user's questions where you can and record who gets mentioned and cited:
- With web search: search each question and note whether the site ranks, and which domains do. Classic search
  rankings still feed several AI engines (Bing for Copilot and parts of ChatGPT search, Google for AI Overviews).
- With a browser: ask the questions in Perplexity / ChatGPT search / Google AI Overviews and record citations.
  Use a fresh session; results vary by run, location and account, so treat one run as a sample.
- Without either: say so, and give the user the query list to run themselves with a simple results table.

Record in a table: query, engine, site mentioned (y/n), site cited (y/n), which competitors were cited.
The pattern matters more than any single answer: which pages of which competitors keep getting cited, and why.

## Step 5: Prioritise and fix

Order of impact:
1. **Access blockers**: search/user bots blocked in robots.txt or the CDN, noindex, 4xx/5xx. Fix these before anything else.
2. **Rendering**: JS-only content. Server-render or pre-render key pages.
3. **Extractable answers**: answer-first openings, question headings, facts in plain text, comparison tables.
4. **Structured data** that matches visible content.
5. **Trust and freshness**: author, updated date, sources, original data.
6. **Off-site**: being mentioned on sites that engines already cite for these queries (reviews, comparisons,
   docs, communities). Advice only; this is earned, not hacked.

Use `references/fixes.md` for robots.txt templates, CDN notes, schema snippets and content patterns.
Draft concrete changes: the exact robots.txt, the JSON-LD block, the rewritten opening paragraph.

**About llms.txt**: it's a proposed convention, cheap to add, but there's little public evidence that major
assistants rely on it. Mention it as optional, after real blockers.

## Output

```
AI search readiness: <site>    (heuristic, not a citation forecast)

Page                     Score  Blockers
/                        72     -
/pricing                 35     JS_ONLY_CONTENT

Top fixes (in order)
1. <fix> - why - effort (S/M/L) - draft below
2. ...

Query test: <n> queries x <engines>: cited in <k>. Competitors most cited: <domains> (<what their pages do that yours don't>)

Drafts: robots.txt / JSON-LD / rewritten openings
Re-check: run geo_check.py again after deploy; re-run the query table in 2-4 weeks.
```

## Out of scope

- Guaranteed rankings or citations, buying links, review generation, or any manipulation.
- Full classic SEO audits (backlinks, Core Web Vitals, keyword research). Mention big issues you notice; don't run that audit.
- Paid AI-visibility tracking tools. You can say they exist; this skill works without them.
