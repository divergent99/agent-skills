#!/usr/bin/env python3
"""geo_check.py - can AI assistants (ChatGPT, Claude, Perplexity, Gemini, Copilot) read and cite this page?

  python geo_check.py https://example.com/pricing            # live: fetches page, robots.txt, llms.txt, sitemap
  python geo_check.py --html page.html --robots robots.txt   # offline: saved files
  python geo_check.py URL --json

Checks AI-crawler access (robots.txt per bot, meta/X-Robots-Tag, bot-UA blocking), whether content
exists without JavaScript, structure, structured data, and trust/freshness signals.
Stdlib only. Live mode makes a few GET requests to the target site and nothing else; writes nothing.
The score is a readiness heuristic, not a prediction of citations.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
# token, operator, purpose. purpose: search = powers answers/citations, user = fetches when a user asks,
# training = model training only (blocking it doesn't remove you from AI search results)
AI_BOTS = [
    ("OAI-SearchBot", "OpenAI", "search"), ("ChatGPT-User", "OpenAI", "user"), ("GPTBot", "OpenAI", "training"),
    ("Claude-SearchBot", "Anthropic", "search"), ("Claude-User", "Anthropic", "user"), ("ClaudeBot", "Anthropic", "training"),
    ("PerplexityBot", "Perplexity", "search"), ("Perplexity-User", "Perplexity", "user"),
    ("Googlebot", "Google (Search, AI Overviews)", "search"), ("Google-Extended", "Google (Gemini training/grounding)", "training"),
    ("Bingbot", "Microsoft (Bing, Copilot)", "search"), ("Applebot", "Apple", "search"),
    ("Applebot-Extended", "Apple (training)", "training"), ("DuckAssistBot", "DuckDuckGo", "search"),
    ("MistralAI-User", "Mistral", "user"), ("Meta-ExternalAgent", "Meta", "training"),
    ("CCBot", "Common Crawl", "training"), ("Amazonbot", "Amazon", "search"), ("Bytespider", "ByteDance", "training"),
]
BOT_UA_PROBE = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.2; +https://openai.com/gptbot)"
WEIGHTS = {"access": 35, "render": 20, "structure": 20, "schema": 15, "trust": 10}


# --------------------------------------------------------------------------- fetching

def fetch(url: str, ua: str = BROWSER_UA, timeout: int = 20, limit: int = 3_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "text/html,*/*;q=0.8",
                                               "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(limit).decode(r.headers.get_content_charset() or "utf-8", errors="replace")
            return r.status, dict(r.headers), body, r.geturl()
    except urllib.error.HTTPError as e:
        try:
            body = e.read(200_000).decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return e.code, dict(e.headers or {}), body, url
    except Exception as e:  # DNS, TLS, timeout
        return None, {}, f"{type(e).__name__}: {e}", url


# --------------------------------------------------------------------------- robots.txt

def parse_robots(text: str):
    groups, cur, last_was_agent = [], None, False
    sitemaps = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if cur is None or not last_was_agent:
                cur = {"agents": [], "rules": []}
                groups.append(cur)
            cur["agents"].append(v.lower())
            last_was_agent = True
        elif k in ("allow", "disallow") and cur is not None:
            cur["rules"].append((k, v))
            last_was_agent = False
        elif k == "sitemap":
            sitemaps.append(v)
        else:
            last_was_agent = False
    return groups, sitemaps


def rule_match(pattern: str, path: str) -> int:
    """Return match length (specificity) or -1. Supports * and $ like Google."""
    if pattern == "":
        return -1
    rx = "^" + re.escape(pattern).replace(r"\*", ".*")
    if rx.endswith(r"\$"):
        rx = rx[:-2] + "$"
    return len(pattern) if re.match(rx, path) else -1


def robots_verdict(groups, token: str, path: str):
    t = token.lower()
    specific = [g for g in groups if any(a != "*" and (a == t or t.startswith(a) or a in t) for a in g["agents"])]
    # prefer exact token match over substring
    exact = [g for g in specific if t in g["agents"]]
    chosen = exact or specific or [g for g in groups if "*" in g["agents"]]
    if not chosen:
        return True, "no matching group"
    rules = [r for g in chosen for r in g["rules"]]
    best, best_len = ("allow", ""), -1
    for kind, pat in rules:
        n = rule_match(pat, path)
        if n > best_len or (n == best_len and kind == "allow"):
            best, best_len = (kind, pat), n
    if best_len < 0:
        return True, "group " + ("'" + chosen[0]["agents"][0] + "'") + " has no rule for this path"
    return best[0] == "allow", f"{best[0].title()}: {best[1]} (group '{chosen[0]['agents'][0]}')"


# --------------------------------------------------------------------------- HTML

class Page(HTMLParser):
    VOID_SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.text, self.title, self.meta, self.links = [], "", {}, []
        self.headings, self.jsonld, self._cur_h, self._in_title, self._jsonld_buf = [], [], None, False, None
        self.lang, self.canonical, self.counts = "", "", {"p": 0, "ul": 0, "ol": 0, "table": 0, "img": 0,
                                                       "img_noalt": 0, "time": 0, "script_src": 0, "dl": 0}
        self.first_p, self._in_p, self._pbuf = None, False, []
        self.root_shell = False
        self.times = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        if tag == "script":
            if a.get("type", "").lower() == "application/ld+json":
                self._jsonld_buf = []
            if a.get("src"):
                self.counts["script_src"] += 1
        if tag in self.VOID_SKIP:
            self.skip += 1
            return
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            key = (a.get("name") or a.get("property") or a.get("http-equiv") or "").lower()
            if key:
                self.meta[key] = a.get("content", "")
        if tag == "link" and "canonical" in a.get("rel", "").lower():
            self.canonical = a.get("href", "")
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag in ("h1", "h2", "h3", "h4"):
            self._cur_h = [tag, []]
        if tag in self.counts:
            self.counts[tag] += 1
        if tag == "img" and not a.get("alt"):
            self.counts["img_noalt"] += 1
        if tag == "time" and a.get("datetime"):
            self.times.append(a["datetime"])
        if tag == "p" and self.first_p is None:
            self._in_p, self._pbuf = True, []
        if tag == "div" and a.get("id") in ("root", "app", "__next", "__nuxt", "svelte"):
            self.root_shell = True

    def handle_endtag(self, tag):
        if tag == "script" and self._jsonld_buf is not None:
            self.jsonld.append("".join(self._jsonld_buf))
            self._jsonld_buf = None
        if tag in self.VOID_SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if tag == "title":
            self._in_title = False
        if self._cur_h and tag == self._cur_h[0]:
            self.headings.append((tag, " ".join("".join(self._cur_h[1]).split())))
            self._cur_h = None
        if tag == "p" and self._in_p:
            txt = " ".join("".join(self._pbuf).split())
            if len(txt.split()) >= 8:
                self.first_p = txt
            self._in_p = False

    def handle_data(self, data):
        if self._jsonld_buf is not None:
            self._jsonld_buf.append(data)
            return
        if self.skip:
            return
        if self._in_title:
            self.title += data
        if self._cur_h:
            self._cur_h[1].append(data)
        if self._in_p:
            self._pbuf.append(data)
        self.text.append(data)


def jsonld_types(blocks):
    types, errors, items = set(), 0, []
    def walk(o):
        if isinstance(o, dict):
            t = o.get("@type")
            for x in (t if isinstance(t, list) else [t]):
                if isinstance(x, str):
                    types.add(x)
            items.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for b in blocks:
        try:
            walk(json.loads(b))
        except ValueError:
            errors += 1
    return types, errors, items


# --------------------------------------------------------------------------- audit

def audit(html: str, url: str, robots: str | None, headers: dict, llms: str | None, sitemap_ok: bool | None,
          bot_probe: tuple | None, status: int | None) -> dict:
    F, scores = [], {}

    def add(cat, sev, code, msg, fix):
        F.append({"category": cat, "severity": sev, "code": code, "message": msg, "fix": fix})

    path = (urllib.parse.urlparse(url).path or "/") if url else "/"
    p = Page()
    p.feed(html)
    text = " ".join(" ".join(p.text).split())
    words = len(text.split())
    hdr = {k.lower(): v for k, v in headers.items()}

    # ---- access
    access = 100
    bots = []
    if robots is not None:
        groups, sm = parse_robots(robots)
        for tok, op, purpose in AI_BOTS:
            ok, why = robots_verdict(groups, tok, path)
            bots.append({"bot": tok, "operator": op, "purpose": purpose, "allowed": ok, "rule": why})
        blocked_search = [b for b in bots if not b["allowed"] and b["purpose"] in ("search", "user")]
        blocked_train = [b for b in bots if not b["allowed"] and b["purpose"] == "training"]
        if any(b["bot"] in ("Googlebot", "Bingbot") for b in blocked_search):
            access -= 60
            add("access", "BLOCKER", "SEARCH_ENGINE_BLOCKED",
                "robots.txt blocks " + ", ".join(b["bot"] for b in blocked_search if b["bot"] in ("Googlebot", "Bingbot")) +
                " for this path. Google AI Overviews/Gemini and Bing/Copilot (and ChatGPT search, which leans on Bing) can't use it.",
                "Remove the Disallow for this path unless the page is meant to be private.")
        others = [b for b in blocked_search if b["bot"] not in ("Googlebot", "Bingbot")]
        if others:
            access -= min(40, 12 * len(others))
            add("access", "HIGH", "AI_SEARCH_BOT_BLOCKED",
                "Blocked AI search/user-fetch bots: " + ", ".join(f"{b['bot']} ({b['operator']})" for b in others) +
                ". These are the bots that fetch pages to answer and cite, so the page can't appear in those answers.",
                "Allow them explicitly, e.g. 'User-agent: OAI-SearchBot' / 'Allow: /'. You can still block training "
                "bots (GPTBot, ClaudeBot, Google-Extended, CCBot) separately.")
        if blocked_train:
            add("access", "INFO", "TRAINING_BOTS_BLOCKED",
                "Blocked training-only bots: " + ", ".join(b["bot"] for b in blocked_train) +
                ". This keeps content out of model training but does not remove you from AI search answers.",
                "Fine if intentional. Make sure the matching search bots are allowed.")
        if not sm and sitemap_ok is False:
            add("access", "MEDIUM", "NO_SITEMAP", "No Sitemap line in robots.txt and /sitemap.xml not found.",
                "Publish a sitemap and reference it: 'Sitemap: https://<site>/sitemap.xml'.")
    else:
        add("access", "INFO", "NO_ROBOTS_CHECKED", "robots.txt not checked (not provided or not reachable).",
            "Pass --robots, or run against the live URL.")
    rmeta = (p.meta.get("robots", "") + "," + p.meta.get("googlebot", "") + "," + hdr.get("x-robots-tag", "")).lower()
    if "noindex" in rmeta or "none" in [x.strip() for x in rmeta.split(",")]:
        access -= 60
        add("access", "BLOCKER", "NOINDEX", "Page is marked noindex (meta robots or X-Robots-Tag).",
            "Remove noindex if this page should be found.")
    if "nosnippet" in rmeta or re.search(r"max-snippet\s*:\s*0\b", rmeta):
        access -= 25
        add("access", "HIGH", "NOSNIPPET", "nosnippet / max-snippet:0 set. Google won't use the text in AI Overviews; others may treat it similarly.",
            "Remove it, or use data-nosnippet on specific elements only.")
    if status and status >= 400:
        access -= 50
        add("access", "BLOCKER", "HTTP_ERROR", f"Page returned HTTP {status} to a normal browser request.", "Fix the page or URL first.")
    if bot_probe:
        bst, bbody = bot_probe
        challenge = bbody and re.search(r"(cf-chl|challenge-platform|Just a moment|captcha|Access denied|Attention Required)", bbody[:20000], re.I)
        if bst is None or bst in (401, 403, 429, 503) or (challenge and status and status < 400):
            access -= 30
            add("access", "HIGH", "BOT_UA_BLOCKED",
                f"A request with an AI crawler user-agent got {'HTTP ' + str(bst) if bst else 'no response'}"
                f"{' / a challenge page' if challenge else ''}, while a browser request got {status}. A WAF or bot-protection "
                "rule (Cloudflare 'Block AI bots', Vercel/Akamai bot rules) is likely blocking AI crawlers regardless of robots.txt.",
                "In your CDN/WAF, allow verified AI search bots (OAI-SearchBot, ChatGPT-User, Claude-SearchBot, Claude-User, "
                "PerplexityBot). Note: this probe only spoofs a UA; real bots come from published IP ranges, so confirm in CDN logs.")
    scores["access"] = max(0, access)

    # ---- render (content without JS)
    render = 100
    if words < 80 and (p.root_shell or p.counts["script_src"] >= 3):
        render = 10
        add("render", "BLOCKER", "JS_ONLY_CONTENT",
            f"Only {words} words of text in the raw HTML, with an app shell / script bundles. Most AI crawlers "
            "(GPTBot, ClaudeBot, PerplexityBot) don't run JavaScript, so they see an empty page.",
            "Server-render or pre-render: Next.js/Nuxt/SvelteKit SSR or SSG, Astro, or a prerender service for SPA routes.")
    elif words < 250:
        render = 55
        add("render", "MEDIUM", "THIN_HTML_TEXT", f"Only {words} words of text in the raw HTML.",
            "Check whether key content loads client-side; if so, server-render it. If the page is genuinely short, add substance.")
    scores["render"] = render

    # ---- structure
    st = 100
    title = " ".join(p.title.split())
    h1s = [h for t, h in p.headings if t == "h1"]
    h2s = [h for t, h in p.headings if t in ("h2", "h3")]
    desc = p.meta.get("description", "")
    if not title:
        st -= 20; add("structure", "HIGH", "NO_TITLE", "No <title>.", "Add a specific, descriptive title (about 50-60 chars).")
    elif len(title) > 70 or len(title) < 15:
        st -= 5; add("structure", "INFO", "TITLE_LENGTH", f"Title is {len(title)} chars: '{title[:80]}'.", "Aim for 30-65 characters that say what the page answers.")
    if not desc:
        st -= 10; add("structure", "MEDIUM", "NO_META_DESCRIPTION", "No meta description.", "Write a 1-2 sentence summary that directly answers the page's main question.")
    if len(h1s) != 1:
        st -= 10; add("structure", "MEDIUM", "H1_COUNT", f"{len(h1s)} <h1> elements.", "Use exactly one H1 that states the topic.")
    if len(h2s) < 2 and words > 400:
        st -= 15; add("structure", "MEDIUM", "FEW_SUBHEADINGS", "Long page with fewer than 2 subheadings.",
                      "Break content into sections with descriptive H2/H3s. Assistants extract passages by section.")
    q_heads = [h for h in h2s if h.strip().endswith("?") or re.match(r"(?i)(what|how|why|when|which|who|can|does|is|are|should)\b", h)]
    if words > 300 and not q_heads:
        st -= 10; add("structure", "INFO", "NO_QUESTION_HEADINGS", "No headings phrased as the questions people ask.",
                      "Add a few H2s that match real queries ('How much does X cost?') with the answer in the first sentence below.")
    if p.first_p and len(p.first_p.split()) > 80:
        st -= 10; add("structure", "MEDIUM", "NO_ANSWER_FIRST", f"First paragraph is {len(p.first_p.split())} words.",
                      "Open with a 40-60 word direct answer/summary, then elaborate.")
    if words > 600 and p.counts["ul"] + p.counts["ol"] + p.counts["table"] + p.counts["dl"] == 0:
        st -= 10; add("structure", "INFO", "NO_LISTS_TABLES", "No lists or tables on a long page.", "Use lists for steps/features and tables for comparisons, prices and specs.")
    if not p.lang:
        st -= 5; add("structure", "INFO", "NO_LANG", "<html> has no lang attribute.", "Add lang='en' (or the page language).")
    scores["structure"] = max(0, st)

    # ---- schema
    types, bad, items = jsonld_types(p.jsonld)
    sc = 100 if types else 30
    if not p.jsonld:
        add("schema", "MEDIUM", "NO_JSONLD", "No JSON-LD structured data.",
            "Add schema.org JSON-LD: Organization + WebSite on the home page; Article/BlogPosting, Product/Offer, "
            "FAQPage, HowTo, LocalBusiness, SoftwareApplication where they truly match the content.")
    if bad:
        sc -= 30; add("schema", "HIGH", "INVALID_JSONLD", f"{bad} JSON-LD block(s) don't parse.", "Fix the JSON syntax (validator.schema.org).")
    art = [i for i in items if str(i.get("@type")) in ("Article", "BlogPosting", "NewsArticle", "TechArticle")]
    for i in art[:1]:
        missing = [k for k in ("author", "datePublished", "dateModified", "headline") if k not in i]
        if missing:
            sc -= 15; add("schema", "MEDIUM", "ARTICLE_FIELDS", "Article schema missing: " + ", ".join(missing) + ".",
                          "Add them; author and dateModified are common trust/freshness signals.")
    if types and not types & {"Organization", "Person", "LocalBusiness", "Corporation"} and urllib.parse.urlparse(url or "").path in ("", "/"):
        sc -= 15; add("schema", "INFO", "NO_ORG_SCHEMA", "Home page has no Organization schema.", "Add Organization with name, url, logo, sameAs (social/profile links).")
    scores["schema"] = max(0, sc)

    # ---- trust / freshness
    tr = 100
    has_date = bool(p.times) or any(k in p.meta for k in ("article:modified_time", "article:published_time", "last-modified")) \
        or any("dateModified" in i or "datePublished" in i for i in items) \
        or re.search(r"(?i)\b(updated|last updated|published)\b[^.]{0,30}\b(20\d\d)\b", text)
    if not has_date and words > 300:
        tr -= 35; add("trust", "MEDIUM", "NO_DATES", "No visible or machine-readable published/updated date.",
                      "Show 'Updated <date>' and add dateModified in schema. Assistants favour content they can tell is current.")
    has_author = "author" in p.meta or any("author" in i for i in items) or re.search(r"\b(?:[Bb]y|[Ww]ritten by|[Aa]uthor:?)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z.]+)+", text)
    if not has_author and words > 500:
        tr -= 25; add("trust", "INFO", "NO_AUTHOR", "No author or byline found.", "Add a named author with credentials (and Person schema) for expert content.")
    numbers = len(re.findall(r"\b\d[\d,.]*\s?(%|percent|x\b|ms\b|users|customers|hours|days|\$)", text))
    host = urllib.parse.urlparse(url or "").netloc
    ext = [l for l in p.links if l.startswith("http") and host and host not in l]
    if words > 500 and numbers == 0:
        tr -= 15; add("trust", "INFO", "NO_SPECIFICS", "No concrete figures (prices, %, counts, timings).",
                      "Specific, verifiable facts are what assistants quote. Add real numbers where you have them.")
    if words > 800 and not ext:
        tr -= 10; add("trust", "INFO", "NO_SOURCES", "No outbound links to sources.", "Cite primary sources for claims and stats.")
    scores["trust"] = max(0, tr)

    if llms is not None:
        add("access", "INFO", "LLMS_TXT_PRESENT" if llms else "NO_LLMS_TXT",
            "/llms.txt found." if llms else "No /llms.txt.",
            "Optional. llms.txt is a proposed convention; major assistants haven't committed to using it, so treat it as "
            "low priority after the items above." if not llms else "Keep it in sync with your key pages.")

    total = round(sum(scores[k] * w for k, w in WEIGHTS.items()) / sum(WEIGHTS.values()))
    if any(f["severity"] == "BLOCKER" for f in F):
        total = min(total, 35)
    return {
        "url": url, "score": total, "category_scores": scores, "words_in_html": words, "title": title,
        "meta_description": desc, "h1": h1s, "subheadings": h2s[:20], "jsonld_types": sorted(types),
        "first_paragraph": (p.first_p or "")[:300], "ai_bots": bots,
        "findings": sorted(F, key=lambda f: ["BLOCKER", "HIGH", "MEDIUM", "INFO"].index(f["severity"])),
    }


def print_report(r: dict) -> None:
    print(f"== AI search readiness: {r['url'] or '(local file)'} ==")
    print(f"Score: {r['score']}/100   " + "  ".join(f"{k}={v}" for k, v in r["category_scores"].items()))
    print(f"Words in raw HTML: {r['words_in_html']}   Title: {r['title'][:70]!r}")
    print(f"JSON-LD types: {', '.join(r['jsonld_types']) or 'none'}")
    if r["ai_bots"]:
        print("\n== AI crawler access (robots.txt) ==")
        for b in r["ai_bots"]:
            print(f"  {'ALLOW' if b['allowed'] else 'BLOCK'}  {b['bot']:<18} {b['purpose']:<9} {b['operator']:<34} {b['rule']}")
    print("\n== Findings ==")
    for f in r["findings"]:
        print(f"\n[{f['severity']}] {f['code']} ({f['category']})\n  {f['message']}\n  Fix: {f['fix']}")
    if not r["findings"]:
        print("  none")


def main() -> int:
    ap = argparse.ArgumentParser(description="AI search (GEO) readiness check")
    ap.add_argument("url", nargs="?")
    ap.add_argument("--html", help="saved HTML file (offline mode)")
    ap.add_argument("--robots", help="saved robots.txt (offline mode)")
    ap.add_argument("--llms", help="saved llms.txt (offline mode)")
    ap.add_argument("--no-probe", action="store_true", help="skip the AI-crawler user-agent probe")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if not a.url and not a.html:
        ap.error("give a URL or --html")

    headers, status, robots, llms, sitemap_ok, probe = {}, None, None, None, None, None
    if a.html:
        html = open(a.html, encoding="utf-8", errors="replace").read()
        robots = open(a.robots, encoding="utf-8", errors="replace").read() if a.robots else None
        llms = open(a.llms, encoding="utf-8", errors="replace").read() if a.llms else None
        url = a.url or ""
    else:
        url = a.url if re.match(r"https?://", a.url) else "https://" + a.url
        status, headers, html, final = fetch(url)
        if status is None:
            print(f"Could not fetch {url}: {html}", file=sys.stderr)
            return 2
        url = final
        base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(url))
        rs, _, rb, _ = fetch(base + "/robots.txt")
        robots = rb if rs == 200 else ("" if rs == 404 else None)
        ls, _, lb, _ = fetch(base + "/llms.txt")
        llms = lb if ls == 200 and not lb.lstrip().startswith("<") else ""
        ss, _, _, _ = fetch(base + "/sitemap.xml")
        sitemap_ok = ss == 200
        if not a.no_probe:
            bs, _, bb, _ = fetch(url, ua=BOT_UA_PROBE)
            probe = (bs, bb)
    r = audit(html, url, robots, headers, llms, sitemap_ok, probe, status)
    if a.json:
        print(json.dumps(r, indent=2))
    else:
        print_report(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
