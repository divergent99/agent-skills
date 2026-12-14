#!/usr/bin/env python3
"""Plan, save and review a consistent image series made with Agensi's image tools.

Stdlib only. No network: this script builds the tool requests and handles the
results; the agent sends the requests through Agensi's quote_tool / run_tool.

Commands
  looks [--show ID]                 list the looks, or print one look's full spec
  plan BRIEF.json --out DIR         write the look bible, one request per piece,
       [--hero-url URL]             a copy checklist and a cost estimate
  record DIR N URL [--status ok|redo] [--note TEXT]
                                    store piece N's result link and review status
  save RESPONSE.json OUT.png        pull an inline (base64) image out of a raw response
  sheet DIR [--out FILE]            build a contact sheet (HTML) from recorded links
                                    or saved images
"""
import argparse
import base64
import html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOOKS_PATH = os.path.join(HERE, "..", "references", "looks.json")

MODELS = {
    # Starting prices from Agensi at the time of writing. quote_tool is the real price.
    "pro": {"tool": "google-ai.image-gen.gemini-3-pro-image", "model": "gemini-3-pro-image",
            "sizes": ["1K", "2K", "4K"], "from_usd": {"1K": 0.195, "2K": 0.195, "4K": 0.338}},
    "flash": {"tool": "google-ai.image-gen.gemini-3-1-flash-image", "model": "gemini-3.1-flash-image",
              "sizes": ["512", "1K", "2K", "4K"], "from_usd": {"1K": 0.065}},
}
ASPECTS = ["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"]
FIELDS = "candidates(content(parts(text,inlineData)),finishReason),usageMetadata,modelVersion,responseId,promptFeedback"
HERO_PLACEHOLDER = "HERO_IMAGE_URL"
COPY_ORDER = ["title", "tagline", "badge", "small"]
COPY_LABEL = {"title": "Title", "tagline": "Tagline", "badge": "Sticker or badge", "small": "Small print"}


def load_looks():
    with open(LOOKS_PATH, encoding="utf-8") as f:
        return json.load(f)


def die(msg):
    print("error: " + msg, file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------- looks
def cmd_looks(args):
    looks = load_looks()
    if args.show:
        lk = looks.get(args.show) or die("unknown look '%s'. Run: series.py looks" % args.show)
        print("# %s  (%s)\n" % (lk["name"], args.show))
        for k in ("best_for", "default_aspect", "palette", "light", "camera", "texture", "type",
                  "layout", "series_rule", "avoid"):
            print("- **%s**: %s" % (k.replace("_", " "), lk[k]))
        return
    w = max(len(k) for k in looks)
    for k, lk in looks.items():
        print("%-*s  %-24s %s" % (w, k, lk["name"], lk["best_for"]))


# ---------------------------------------------------------------- plan
def validate(brief, looks):
    problems, warnings = [], []
    for key in ("brand", "look", "pieces"):
        if not brief.get(key):
            problems.append("brief needs '%s'" % key)
    look_id = brief.get("look", "")
    if look_id and look_id not in looks and not brief.get("custom_look"):
        problems.append("unknown look '%s' (or give custom_look)" % look_id)
    model = brief.get("model", "pro")
    if model not in MODELS:
        problems.append("model must be 'pro' or 'flash'")
    size = brief.get("size", "1K")
    if model in MODELS and size not in MODELS[model]["sizes"]:
        problems.append("size %s not offered for %s (%s)" % (size, model, ", ".join(MODELS[model]["sizes"])))
    pieces = brief.get("pieces") or []
    if len(pieces) > 12:
        problems.append("keep a series to 12 pieces or fewer")
    ids = set()
    for i, p in enumerate(pieces, 1):
        pid = p.get("id") or "piece%02d" % i
        if pid in ids:
            problems.append("duplicate piece id '%s'" % pid)
        ids.add(pid)
        if not p.get("scene"):
            problems.append("piece '%s' needs a 'scene'" % pid)
        asp = p.get("aspect")
        if asp and asp not in ASPECTS:
            problems.append("piece '%s' aspect %s not in %s" % (pid, asp, ", ".join(ASPECTS)))
        copy = p.get("copy") or {}
        words = sum(len(str(v).split()) for v in copy.values())
        if len(str(copy.get("title", "")).split()) > 6:
            warnings.append("piece '%s': title over 6 words; image models misspell long titles" % pid)
        if words > 25:
            warnings.append("piece '%s': %d words of text; keep it under 25 or add copy later in a design tool" % (pid, words))
        for k in copy:
            if k not in COPY_ORDER:
                warnings.append("piece '%s': copy key '%s' ignored (use %s)" % (pid, k, ", ".join(COPY_ORDER)))
    return problems, warnings


def look_block(lk, has_badge=False):
    layout = lk["layout"]
    if has_badge and lk.get("badge_element"):
        layout += ", " + lk["badge_element"]
    return ("Palette: {palette}. Lighting: {light}. Camera and rendering: {camera}. "
            "Texture and finish: {texture}. Typography: {type}. ").format(**lk) + "Layout: %s." % layout


def copy_block(copy):
    lines = []
    for k in COPY_ORDER:
        v = copy.get(k)
        if v:
            lines.append('%s: "%s"' % (COPY_LABEL[k], str(v)))
    # Tested: when a slot is left empty, the model fills it with invented words.
    missing = [COPY_LABEL[k].lower() for k in ("badge", "small") if not copy.get(k)]
    blank = ("Any signs, screens, posters, packaging labels or neon inside the scene stay blank, "
             "abstract or unreadable.")
    if not lines:
        return "Render no text at all in this image. " + blank
    out = ("Render exactly this text, spelled exactly as written, with no other words, letters or numbers anywhere: "
           + "; ".join(lines) + ". ")
    if missing:
        out += "This piece has no %s: leave those elements out entirely. " % " and no ".join(missing)
    return out + blank


def build_prompt(brief, lk, piece, is_hero, hero_aspect=None, aspect=None):
    parts = []
    parts.append("Create a %s for %s%s." % (lk["name"].lower(), brief["brand"],
                                             (", " + brief["subject"]) if brief.get("subject") else ""))
    parts.append("Scene: %s." % piece["scene"].rstrip("."))
    parts.append("Art direction, identical across the whole series: "
                 + look_block(lk, bool((piece.get("copy") or {}).get("badge"))))
    if brief.get("brand_notes"):
        parts.append("Brand details: %s." % brief["brand_notes"].rstrip("."))
    parts.append(copy_block(piece.get("copy") or {}))
    if not is_hero:
        parts.append("The attached image is the first piece of this series. Match its palette, lighting, "
                     "texture, title lettering style and overall finish exactly. Change only the scene and "
                     "the text described here. " + lk["series_rule"] + ".")
        if lk.get("badge_element") and not (piece.get("copy") or {}).get("badge"):
            # Tested: the sticker shape carries over from the reference, blank, unless named.
            parts.append("The reference has a sticker or badge; this piece has none, so draw no sticker shape at all.")
        if aspect and hero_aspect and aspect != hero_aspect:
            # Tested: a 2:3 reference for a 16:9 frame came back as three covers side by side.
            parts.append("This piece is one continuous %s image, a different shape from the reference. "
                         "Re-compose the look for this frame: one scene, one title, one layout. Do not tile, "
                         "repeat, mirror or place several covers or panels side by side." % aspect)
    parts.append("Avoid: %s; any real company logos or trademarks; watermarks; extra text." % lk["avoid"])
    return " ".join(parts)


def build_request(brief, prompt, aspect, hero_url, is_hero):
    m = MODELS[brief.get("model", "pro")]
    parts = [{"text": prompt}]
    if not is_hero:
        path = (hero_url or "").split("?")[0].lower()
        mime = ("image/jpeg" if path.endswith((".jpg", ".jpeg")) else
                "image/webp" if path.endswith(".webp") else "image/png")
        parts.append({"fileData": {"mimeType": mime, "fileUri": hero_url or HERO_PLACEHOLDER}})
    return {
        "tool": m["tool"],
        "request": {
            "pathParams": {"model": m["model"]},
            "queryParams": {"fields": FIELDS},
            "body": {
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "imageConfig": {"imageSize": brief.get("size", "1K"), "aspectRatio": aspect},
                    "responseModalities": ["IMAGE"],
                },
            },
        },
    }


def cmd_plan(args):
    looks = load_looks()
    with open(args.brief, encoding="utf-8") as f:
        brief = json.load(f)
    problems, warnings = validate(brief, looks)
    for w in warnings:
        print("warning: " + w)
    if problems:
        for p in problems:
            print("problem: " + p)
        sys.exit(2)

    lk = dict(brief.get("custom_look") or looks[brief["look"]])
    lk.setdefault("name", "custom look")
    os.makedirs(args.out, exist_ok=True)
    model = brief.get("model", "pro")
    size = brief.get("size", "1K")
    m = MODELS[model]
    hero_url = args.hero_url

    manifest, checklist = [], []
    hero_aspect = brief["pieces"][0].get("aspect") or lk.get("default_aspect", "4:5")
    for i, p in enumerate(brief["pieces"], 1):
        pid = p.get("id") or "piece%02d" % i
        is_hero = i == 1
        aspect = p.get("aspect") or lk.get("default_aspect", "4:5")
        prompt = build_prompt(brief, lk, p, is_hero, hero_aspect, aspect)
        req = build_request(brief, prompt, aspect, hero_url, is_hero)
        fname = "%02d_%s.request.json" % (i, re.sub(r"[^a-z0-9_-]+", "-", pid.lower()))
        with open(os.path.join(args.out, fname), "w", encoding="utf-8") as f:
            json.dump(req, f, indent=2)
        manifest.append({"n": i, "id": pid, "aspect": aspect, "request": fname,
                         "image": fname.replace(".request.json", ".png"), "hero": is_hero,
                         "copy": p.get("copy") or {}})
        exact = [str(v) for k, v in (p.get("copy") or {}).items() if k in COPY_ORDER and v]
        checklist.append((pid, exact))

    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"brand": brief["brand"], "look": lk["name"], "model": model, "size": size,
                   "pieces": manifest}, f, indent=2)

    bible = ["# Look bible: %s / %s" % (brief["brand"], lk["name"]), ""]
    for k in ("palette", "light", "camera", "texture", "type", "layout", "series_rule", "avoid"):
        if k in lk:
            bible.append("- **%s**: %s" % (k.replace("_", " "), lk[k]))
    if brief.get("brand_notes"):
        bible.append("- **brand notes**: %s" % brief["brand_notes"])
    bible += ["", "## Copy checklist (check every image letter by letter)"]
    for pid, exact in checklist:
        bible.append("- %s: %s" % (pid, " | ".join('"%s"' % e for e in exact) if exact else "(no text)"))
    with open(os.path.join(args.out, "bible.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(bible) + "\n")

    n = len(manifest)
    each = m["from_usd"].get(size)
    print("Plan written to %s" % args.out)
    print("  look: %s   model: %s (%s)   size: %s   pieces: %d" % (lk["name"], model, m["tool"], size, n))
    if each is not None:
        print("  estimate: from $%.3f per image, about $%.2f for the series plus any redos "
              "(quote_tool gives the real price)" % (each, each * n))
    else:
        print("  estimate: get the price from quote_tool before running")
    for e in manifest:
        print("  %2d  %-14s %-5s %s%s" % (e["n"], e["id"], e["aspect"], e["request"], "  (hero)" if e["hero"] else ""))
    if n > 1 and not hero_url:
        print("Next: generate piece 1 (the hero) and approve it, then rerun with --hero-url LINK "
              "(the link Agensi returned, or an upload_file link) so every other piece uses the hero "
              "as its style reference.")


# ---------------------------------------------------------------- save
def find_inline_images(obj, found):
    if isinstance(obj, dict):
        data = obj.get("inlineData") or obj.get("inline_data")
        if isinstance(data, dict) and data.get("data"):
            found.append((data.get("mimeType") or data.get("mime_type") or "image/png", data["data"]))
        for v in obj.values():
            find_inline_images(v, found)
    elif isinstance(obj, list):
        for v in obj:
            find_inline_images(v, found)


def cmd_save(args):
    with open(args.response, encoding="utf-8") as f:
        raw = f.read()
    try:
        obj = json.loads(raw)
    except ValueError:
        obj = None
    found = []
    if obj is not None:
        find_inline_images(obj, found)
    else:
        m = re.search(r"data:image/\w+;base64,([A-Za-z0-9+/=]+)", raw)
        if m:
            found.append(("image/png", m.group(1)))
    if not found:
        reason = ""
        if obj is not None:
            fr = json.dumps(obj)[:400]
            reason = "\nresponse starts: " + fr
        die("no image in the response (blocked prompt or text-only answer?)" + reason)
    mime, data = found[-1]
    blob = base64.b64decode(data)
    with open(args.out, "wb") as f:
        f.write(blob)
    print("saved %s (%s, %d KB)%s" % (args.out, mime, len(blob) // 1024,
                                         "; %d images in response, kept the last" % len(found) if len(found) > 1 else ""))


# ---------------------------------------------------------------- record
def cmd_record(args):
    path = os.path.join(args.dir, "manifest.json")
    if not os.path.exists(path):
        die("no manifest.json in %s; run plan first" % args.dir)
    with open(path, encoding="utf-8") as f:
        man = json.load(f)
    hit = [e for e in man["pieces"] if e["n"] == args.n]
    if not hit:
        die("no piece %d in the plan" % args.n)
    e = hit[0]
    e.setdefault("attempts", []).append({"url": args.url, "status": args.status, "note": args.note or ""})
    e["url"], e["status"] = args.url, args.status
    with open(path, "w", encoding="utf-8") as f:
        json.dump(man, f, indent=2)
    done = sum(1 for x in man["pieces"] if x.get("status") == "ok")
    print("piece %d (%s): %s, attempt %d. %d of %d pieces approved."
          % (e["n"], e["id"], args.status, len(e["attempts"]), done, len(man["pieces"])))


# ---------------------------------------------------------------- sheet
def cmd_sheet(args):
    d = args.dir
    manifest_path = os.path.join(d, "manifest.json")
    entries, title = [], "Image series"
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding="utf-8") as f:
            man = json.load(f)
        title = "%s / %s" % (man.get("brand", ""), man.get("look", ""))
        for e in man["pieces"]:
            cap = "%d. %s (%s)%s" % (e["n"], e["id"], e["aspect"],
                                    "" if e.get("status", "ok") == "ok" else " [needs redo]")
            if os.path.exists(os.path.join(d, e["image"])):
                entries.append((e["image"], cap))
            elif e.get("url"):
                entries.append((e["url"], cap))
    else:
        for name in sorted(os.listdir(d)):
            if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                entries.append((name, name))
    if not entries:
        die("no images found in " + d)
    cards = "\n".join(
        '<figure><img src="%s" alt="%s"><figcaption>%s</figcaption></figure>'
        % (html.escape(src), html.escape(cap), html.escape(cap)) for src, cap in entries)
    page = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>%s</title>
<style>body{margin:0;padding:32px;background:#111;color:#eee;font:14px system-ui,sans-serif}
h1{font-size:18px;font-weight:600;margin:0 0 24px}.grid{display:grid;gap:20px;
grid-template-columns:repeat(auto-fill,minmax(260px,1fr));align-items:start}
figure{margin:0}img{width:100%%;height:auto;border-radius:6px;display:block}
figcaption{margin-top:8px;color:#aaa}</style></head><body><h1>%s</h1>
<div class="grid">%s</div></body></html>""" % (html.escape(title), html.escape(title), cards)
    out = args.out or os.path.join(d, "contact_sheet.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print("contact sheet: %s (%d images)" % (out, len(entries)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("looks"); a.add_argument("--show"); a.set_defaults(fn=cmd_looks)
    a = sub.add_parser("plan"); a.add_argument("brief"); a.add_argument("--out", required=True)
    a.add_argument("--hero-url"); a.set_defaults(fn=cmd_plan)
    a = sub.add_parser("record"); a.add_argument("dir"); a.add_argument("n", type=int); a.add_argument("url")
    a.add_argument("--status", choices=["ok", "redo"], default="ok"); a.add_argument("--note")
    a.set_defaults(fn=cmd_record)
    a = sub.add_parser("save"); a.add_argument("response"); a.add_argument("out"); a.set_defaults(fn=cmd_save)
    a = sub.add_parser("sheet"); a.add_argument("dir"); a.add_argument("--out"); a.set_defaults(fn=cmd_sheet)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
