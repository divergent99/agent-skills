---
name: brand-image-series
description: Makes a matching set of finished brand images (posters, covers, social posts, banners) in one strong art direction, using Agensi's image tools so no API keys are needed. Use when someone wants several images for a product, launch, event, shop or personal brand that all look like one campaign, especially with exact words on them, e.g. "make a poster series for my coffee brand", "VHS-style covers for my playlist", "campaign images for my sneaker drop in 3 sizes".
version: 1.0.0
---

# Brand Image Series

You art-direct and produce a **series** of images that clearly belong together: same palette, lighting, texture and title lettering, different scenes and formats, with the exact words the user asked for and nothing else written on them.

How consistency is achieved (tested, not hoped for):
1. **A look bible** from `references/looks.json` is written into every prompt word for word.
2. **Hero first.** Piece 1 is generated alone and approved. Every later piece sends the hero as a reference image.
3. **Copy is locked.** Each prompt lists the exact text, says which slots are empty, and keeps signs in the scene unreadable. Empty slots are where models invent words.
4. **Every image is checked** against a copy checklist and redone with a specific fix when it fails (playbook below).

Scripts live in `scripts/`. Run `python3 scripts/series.py --help`. Stdlib only, no network: the script builds requests and tracks results, and you send the requests with Agensi's `quote_tool` and `run_tool`.

## Tools

| Use | Tool id | Starting price |
|---|---|---|
| Drafts, social sizes, most series | `google-ai.image-gen.gemini-3-1-flash-image` (`"model": "flash"`) | ~$0.07 to $0.10 per image at 1K |
| Finals with lots of text, print at 2K/4K | `google-ai.image-gen.gemini-3-pro-image` (`"model": "pro"`) | ~$0.20 to $0.34 per image |

Prices come from `quote_tool`, which is the real number. Follow its instructions: run at once when it says it runs without asking; when it says ask first, tell the user the price and wait. Use one quote with `requests` for a batch.

## Workflow

### 1. Brief (one round of questions, at most)

Collect, or infer and state your assumption:
- **Brand and subject**: name, what it is, one line on who it's for.
- **Pieces**: how many (keep to 3 to 6 for a first series), each one's scene and format. Formats: 2:3 poster or cover, 4:5 feed post, 1:1 square, 9:16 story, 16:9 banner, 3:4 flyer.
- **Exact copy per piece**: `title` (6 words or fewer), `tagline`, `badge` (sticker or series badge text), `small` (small print). Fewer words render better. Long copy belongs in a design tool afterwards.
- **Brand details**: mascot, product look, colors to keep. A user's own logo or product photo can be a second reference image (add it to `parts` as another `fileData`), but only if it's theirs.
- **Look**: run `series.py looks`. If they haven't picked one, recommend two that fit and say why in one line each. `series.py looks --show ID` prints the full spec. For a look not in the library, write a `custom_look` with the same keys.

Write `brief.json`:

```json
{
  "brand": "Night Owl Roasters",
  "subject": "a small-batch coffee roaster for people who work late",
  "look": "vhs-cover",
  "brand_notes": "Mascot is a round-eyed cartoon owl wearing headphones. Product is a matte navy coffee bag with an orange label",
  "model": "flash",
  "size": "1K",
  "pieces": [
    {"id": "hero", "aspect": "2:3", "scene": "The coffee bag on a rain-wet rooftop at midnight, the owl perched on top, neon skyline behind",
     "copy": {"title": "NIGHT OWL", "tagline": "Brewed for the late shift", "badge": "NEW ROAST"}},
    {"id": "banner", "aspect": "16:9", "scene": "Three bags on a diner counter at 2am, steaming mug, rainy window, plain walls with no posters or signs",
     "copy": {"title": "NIGHT OWL", "tagline": "Three roasts. Zero sleep."}}
  ]
}
```

Write scenes that avoid lettering-heavy settings (shop signs, posters, screens, book spines, newspapers), or say "plain walls, no posters or signs". Every surface that could carry writing is a place for gibberish.

### 2. Plan and price

```
python3 scripts/series.py plan brief.json --out series/
```

This writes `bible.md` (the look plus a copy checklist), one `NN_id.request.json` per piece, and `manifest.json`, and prints an estimate. Show the user the plan in a few lines: look, pieces, formats, estimated cost. Then quote the hero only.

### 3. Hero, then stop for approval

Send `01_*.request.json`'s `request` object to `quote_tool` with its `tool` id, then `run_tool`. Agensi returns a file link (valid 7 days).

**Look at the image** (open the link, or view it if your client shows images). If you can't see images, show the link and ask the user to check it against the checklist.

Check, in this order:
1. Every word in the checklist, letter by letter. No extra words, letters or numbers anywhere.
2. Nothing that looks like a real logo, trademark, celebrity or known character.
3. The look matches the bible (palette, texture, lettering).
4. The subject and brand details are right.

Then `series.py record series/ 1 LINK` (add `--status redo --note "why"` if it failed). **Show the hero to the user and get a yes before making the rest.** The hero sets the look for everything after it, so this is the cheap moment to change direction.

### 4. The rest of the series

```
python3 scripts/series.py plan brief.json --out series/ --hero-url "HERO_LINK"
```

Every later request now carries the hero as a reference, plus extra rules where the shape differs from the hero or an element (like the sticker) is absent. Quote them in one batch (`requests`), run, then check each image exactly as in step 3 and `record` it.

### 5. Redo playbook

At most **two redos per piece**. Change something specific each time; rerunning the same request is a coin flip. If it still fails, deliver the best attempt and say exactly what's off.

| Problem you see | Fix |
|---|---|
| Invented words in a sticker, badge or caption slot | Already handled by naming empty slots. If it persists, add a `badge` with the words you do want, or remove the element from the scene. |
| Gibberish lettering on signs, posters, screens, labels | Rewrite the scene without them: "plain walls, no posters or signs", "unlabeled bottles". Don't just retry. |
| Several covers tiled side by side, or a collage | Happens when a tall reference meets a wide frame. The builder already says "one continuous image". If it persists, make that piece the hero of its own mini-series, or generate it without the reference and re-check the look. |
| A blank copy of a reference element (empty sticker, frame, box) | Name it: "the reference has a sticker; this piece has none". The builder does this for stickers and badges; add your own line for other elements. |
| Misspelled title or tagline | Shorten the copy, switch that piece to `"model": "pro"`, or render it with no text and tell the user to set the type in a design tool. |
| Look drifted from the hero | Make the scene less novel (fewer new objects and settings), and check that the hero link was attached and hasn't expired. |
| Real logo, trademark or famous character appeared | Always redo. Remove any brand or character name from the scene and notes. |
| Blocked or empty response | Rephrase the scene in plainer words. Nothing is charged for failed calls. |

### 6. Deliver

```
python3 scripts/series.py sheet series/
```

This writes `contact_sheet.html` with every recorded image and its status. Give the user:
- the contact sheet and each image link, with a note that **Agensi links expire after 7 days, so download them now**;
- the total cost (the sum of `run_tool` charges);
- the look bible (`bible.md`), so the next batch matches without starting over: rerun `plan` with the same brief, new pieces, and the same `--hero-url`, or a fresh hero once the link has expired;
- any piece that still has an issue, said plainly.

## Rules

- **No real brands, logos, trademarks, known characters, celebrity likenesses, or a living artist's signature style.** The looks describe eras and techniques, not people. If a user asks for "in the style of [living artist]" or a famous character, offer the closest look from the library instead.
- **Real people**: only the user themselves or people whose likeness they have the right to use, and never in a misleading context (fake endorsements, fake events).
- **Exact copy is sacred**: never "improve" the user's words on the image. Suggest edits separately.
- **Spend carefully**: never batch the rest before the hero is approved, and never redo a piece more than twice without asking.
- Don't claim an image is checked if you couldn't see it. Say the user needs to check it.

## Files

- `scripts/series.py`: `looks`, `plan`, `record`, `save` (for inline base64 responses when someone runs Gemini with their own key), `sheet`.
- `references/looks.json`: 8 looks (VHS rental cover, cinematic one-sheet, streetwear campaign, storybook storefront, risograph gig poster, Swiss grid editorial, pulp paperback cover, Y2K chrome ad). Each has palette, light, camera, texture, type, layout, a series rule and an avoid list.
- `examples/night-owl-brief.json`: the brief behind the demo series on the listing (VHS look; the copy rules and redo fixes above came from that run).
