# Release announcement images

Generates the announcement image set for a Familia release from one YAML content
spec. Text is laid out in HTML/CSS and captured with headless Chrome/Chromium, so
every word is rendered exactly as written.

## Render this release

```sh
python3 tools/release-images/render.py tools/release-images/release.yaml --out /workspace/familia-release-images
```

Outputs (sizes are fixed per format):

| File | Format | Size |
|---|---|---|
| `01-hero-<release>.png` | hero | 1600x900 |
| `1N-card-<id>.png` | feature card, one per `cards:` entry, plus `minor:` | 1080x1080 |
| `80-credits.png` | credits / "built on" card | 1080x1080 |
| `90-banner.png` | X-header banner | 1500x500 |

Options: `--only id1,id2` renders a subset, `--scale 2` renders at retina size,
`--browser PATH` picks a Chrome/Chromium binary, `--keep-html` keeps the
intermediate HTML, `--list` lists the jobs, `--allow-overflow` reports problems
but exits 0.

Requirements: Python 3 with PyYAML, and Chrome or Chromium on `PATH` (or
`--browser` / `$CHROME`). No Playwright needed.

## Overflow check

After each screenshot, the renderer loads the same page again and inspects the
layout. It flags:

- any element that extends outside the canvas,
- text wider or taller than its box,
- text clipped by a container with hidden overflow,
- overlapping text blocks.

Flagged images are listed with the element and its position, and the command
exits 1. `manifest.json` in the output folder records the result for every image.
Always look at the PNGs as well; the check cannot judge taste or wording.

## Files

- `release.yaml`: the content spec for the current release.
- `templates/hero.html`, `templates/card.html`, `templates/credits.html`, `templates/banner.html`: one template per format. The roundup card reuses `card.html`.
- `templates/style.css`: shared dark theme. Colours and fonts come from `theme:` in the spec.
- `assets/background.svg`: committed background art. It is never regenerated during a render. Replace the file to change the art, or set `theme.background: false`.
- `draft_from_prs.py`: optional helper that drafts a spec from merged PRs.

Templates use a small built-in syntax: `{{field}}` (escaped), `{{{field}}}`
(raw HTML, used for `<br>` and highlight spans), `{{#list}}...{{/list}}`
(repeat or show if present) and `{{.}}` for a plain string item.

## Spec fields

```yaml
release: {brand, brand_tagline, name, version, kicker, url}
theme:   {bg, text, muted, accent, accent_soft, mint, mint_soft,
          font_display, font_body, font_mono, logo, background}
hero:    {headline, tagline, metrics: [{from, value, unit, label, gain}],
          terminal: {title, lines: [...]}, chips: [...]}
cards:   [{id, eyebrow, title, subtitle, metrics, terminal, bullets, source}]
minor:   {id, eyebrow, title, groups: [{title, kind, items}], source}
credits: {line, eyebrow, title, subtitle, ours: [...], built_on_title, items: [{name, note}]}
banner:  {headline, tagline, chips, metrics}
```

Terminal lines may use colour spans: `{p:...}` accent, `{tool:...}` mint,
`{dim:...}` muted, `{ok:...}` success. `headline` and `title` accept `<br>`
and `<span class="accent">...</span>`.

## Refill for the next release

1. Copy `release.yaml` to keep the old one, for example `releases/<old-name>.yaml`.
2. Optionally draft a skeleton from merged PRs since the last release:

   ```sh
   python3 tools/release-images/draft_from_prs.py --since 2026-12-20 > /tmp/draft.yaml
   python3 tools/release-images/draft_from_prs.py --since v0.5.0   # or a tag
   ```

3. Curate the spec by hand (see the guidance below), then render and review.
4. Keep rendered PNGs out of git unless they are small; they can be rebuilt from the spec.

## Curation guidance

- **Our work first.** Focus and visual weight go to what Familia contributors
  built. Credit upstream projects in the small credits line and on the credits card.
- **Drop upstream duplicates.** If upstream also implemented something and we
  added nothing big ourselves, leave it out. This includes work that arrived
  through the ThinkOffApp tensorfold upstream merge. When unsure, check
  `git log` / `git blame` for who authored the change and where it came from.
- **Features and performance lead.** Put measured gains (tok/s, AMX/CPU-accel
  builds, the SM11 GPU backend, KV cache work, routing) on the hero and the first
  cards. Use only real measured numbers from the repo, docs or benchmark logs,
  and record each number's source in the card's `source` field.
- **Reliability is real but quiet.** Auto-restart, self-update re-exec and
  updater fixes go in the minor roundup's Reliability group, not on headline cards.
- **Don't overclaim.** Mark unfinished or optional work with a badge such as
  `<span class="badge">experimental</span>`, `in progress` or `proof of concept`.
- **Check the fit.** Re-render until the overflow check passes, then view each PNG.
