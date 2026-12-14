# GEO fix recipes

## robots.txt

Allow AI search and user-fetch bots, optionally block training. A specific `User-agent` group
**replaces** the `*` group for that bot, so restate any Disallows you still want.

```
# Search engines and AI answer engines: allowed
User-agent: Googlebot
User-agent: Bingbot
User-agent: OAI-SearchBot
User-agent: ChatGPT-User
User-agent: Claude-SearchBot
User-agent: Claude-User
User-agent: PerplexityBot
User-agent: Perplexity-User
User-agent: Applebot
User-agent: DuckAssistBot
Allow: /
Disallow: /admin/
Disallow: /cart/

# Model training: your choice. Delete this block to allow training.
User-agent: GPTBot
User-agent: ClaudeBot
User-agent: Google-Extended
User-agent: Applebot-Extended
User-agent: CCBot
User-agent: Meta-ExternalAgent
User-agent: Bytespider
Disallow: /

User-agent: *
Allow: /
Disallow: /admin/
Disallow: /cart/

Sitemap: https://example.com/sitemap.xml
```

Notes:
- `Google-Extended` controls use of your content for Gemini training and grounding. It does **not**
  affect Google Search or whether you can appear in AI Overviews (that's Googlebot).
- Blocking `GPTBot`/`ClaudeBot` (training) doesn't remove you from ChatGPT/Claude search answers;
  those use `OAI-SearchBot`/`ChatGPT-User` and `Claude-SearchBot`/`Claude-User`.
- Bot names change. If the user needs certainty, check each vendor's current crawler documentation.

## CDN / WAF bot blocking

robots.txt is a request; a WAF is a wall. If `BOT_UA_BLOCKED` fired:
- **Cloudflare**: Security > Bots. "Block AI bots" / AI Crawl Control can block AI crawlers site-wide.
  Allow the search/user bots you want; Cloudflare's verified-bot list identifies them by IP, not just UA.
- **Vercel, Netlify, Akamai, Fastly, AWS WAF**: look for bot-protection / managed rules returning 403/429
  to non-browser user-agents, and add allow rules for verified AI search bots.
- Rate limits: AI fetchers can be bursty. A strict per-IP limit can 429 them.
- Confirm with real logs: filter CDN logs by user-agent for the bots above and check status codes.

## Rendering

If the raw HTML is empty (client-side React/Vue/Angular SPA):
- Next.js: use Server Components / SSG / ISR for content pages, not `"use client"` data fetching.
- Nuxt: SSR or `nuxt generate`. SvelteKit: default SSR, `prerender = true` for static pages.
- Vite/CRA SPA: pre-render marketing routes (vite-plugin-ssr/Vike, react-snap, or move them to Astro).
- Check: `curl -s https://site.com/page | grep -c "<p"` should show real paragraphs.
- Don't serve bots a different page than users (cloaking). Pre-rendering the same content is fine.

## Content patterns that get quoted

- **Answer first**: open with a 40-60 word direct answer, then detail.
  "Acme costs $9 per user per month on Starter and $29 on Pro. Annual billing saves 20%. Both plans include..."
- **Question headings** that match how people ask: "How much does Acme cost for a team of 10?"
- **Facts in text**: prices, limits, integrations, supported platforms, dates. Not only in images or pricing widgets.
- **Comparison tables** with honest rows (including where a competitor is better: trust signal).
- **Self-contained sections**: each H2 section makes sense if quoted alone. Repeat the subject name instead of "it".
- **Original data**: your own benchmarks, survey numbers, customer stats. Things only you can say.
- **Freshness**: visible "Updated <Month YYYY>", and actually update.
- **Who's behind it**: named author with relevant credentials, link to an about/author page.

## Structured data snippets

Only mark up what's visible on the page. Validate at validator.schema.org.

Organization (home page):
```html
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"Organization","name":"Acme","url":"https://acme.io",
 "logo":"https://acme.io/logo.png","sameAs":["https://www.linkedin.com/company/acme","https://github.com/acme"]}
</script>
```

Article:
```html
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"Article","headline":"How to ...",
 "author":{"@type":"Person","name":"Priya Shah","url":"https://acme.io/team/priya"},
 "datePublished":"2026-10-02","dateModified":"2026-11-20","image":"https://acme.io/og/how-to.png"}
</script>
```

Product / SoftwareApplication with offer:
```html
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"SoftwareApplication","name":"Acme","applicationCategory":"BusinessApplication",
 "operatingSystem":"Web","offers":{"@type":"Offer","price":"9","priceCurrency":"USD"}}
</script>
```

FAQPage (only for a real, visible FAQ):
```html
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[
 {"@type":"Question","name":"Is there a free plan?","acceptedAnswer":{"@type":"Answer","text":"Yes, up to 3 users."}}]}
</script>
```

## llms.txt (optional)

A Markdown file at `/llms.txt` listing your key pages with one-line descriptions. Cheap to add; adoption by
major assistants is unconfirmed, so do it after real fixes.

```markdown
# Acme
> Acme is a team scheduling tool for clinics. Plans from $9/user/month.

## Key pages
- [Pricing](https://acme.io/pricing): plans, limits, billing
- [Docs](https://acme.io/docs): setup and API
- [Acme vs Calendly](https://acme.io/compare/calendly): feature comparison
```

## Query test table

| Query | Engine | Mentioned | Cited | Cited competitors / domains | Notes |
|---|---|---|---|---|---|
| best scheduling tool for clinics | Perplexity | n | n | g2.com, capterra.com, competitor.com/clinics | competitor has a clinics landing page |
