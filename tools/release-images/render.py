#!/usr/bin/env python3
"""Render Familia release announcement images from a YAML content spec.

    python3 tools/release-images/render.py tools/release-images/release.yaml --out /workspace/familia-release-images

Renders each image with headless Chrome/Chromium, then runs an overflow check in
the page: text that spills out of its box, elements outside the canvas, and
text boxes that overlap. Exit status is 1 when any image is flagged (use
--allow-overflow to keep going). Standard library + PyYAML only.
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

HERE = Path(__file__).resolve().parent
FORMATS = {
    "hero": (1600, 900),
    "card": (1080, 1080),
    "roundup": (1080, 1080),
    "credits": (1080, 1080),
    "banner": (1500, 500),
}
TEMPLATE_FOR = {"hero": "hero", "card": "card", "roundup": "card", "credits": "credits", "banner": "banner"}
DEFAULT_THEME = {
    "bg": "#0E1628", "text": "#F4F1EA", "muted": "#93A0BA",
    "accent": "#E07B52", "accent_soft": "#F2A585",
    "mint": "#4FC79A", "mint_soft": "#8FE3BF",
    "font_display": "Sora", "font_body": "Inter", "font_mono": "Geist Mono",
}

SECTION = re.compile(r"{{([#^])\s*([\w.]+)\s*}}(.*?){{/\s*\2\s*}}", re.S)
VAR = re.compile(r"{{{(?!{)\s*([\w.]+)\s*}}}|{{(?![#^/!])\s*([\w.]+)\s*}}")


def lookup(ctx, key):
    if key == ".":
        return ctx.get(".") if isinstance(ctx, dict) else ctx
    cur = ctx
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            # walk up to parent scopes
            parent = ctx.get("__parent__") if isinstance(ctx, dict) else None
            while parent is not None:
                if isinstance(parent, dict) and part in parent and "." not in key:
                    cur = parent[part]
                    break
                if isinstance(parent, dict) and key.split(".")[0] in parent:
                    cur = parent
                    for p in key.split("."):
                        cur = cur.get(p) if isinstance(cur, dict) else None
                    break
                parent = parent.get("__parent__") if isinstance(parent, dict) else None
            else:
                return None
    return cur


def truthy(v):
    return not (v is None or v is False or v == "" or v == [] or v == {})


OPEN = re.compile(r"{{([#^])\s*([\w.]+)\s*}}")
CLOSE = re.compile(r"{{/\s*([\w.]+)\s*}}")


def find_sections(tpl):
    """Yield (start, end, kind, key, body) for top-level sections, honouring nesting."""
    out = []
    pos = 0
    while True:
        m = OPEN.search(tpl, pos)
        if not m:
            return out
        key = m.group(2)
        depth = 1
        i = m.end()
        while depth:
            no = OPEN.search(tpl, i)
            nc = CLOSE.search(tpl, i)
            if not nc:
                raise ValueError(f"unclosed section {key}")
            if no and no.start() < nc.start():
                if no.group(2) == key:
                    depth += 1
                i = no.end()
            else:
                if nc.group(1) == key:
                    depth -= 1
                    if depth == 0:
                        out.append((m.start(), nc.end(), m.group(1), key, tpl[m.end():nc.start()]))
                i = nc.end()
        pos = out[-1][1]


def render_template(tpl, ctx):
    parts = []
    pos = 0
    for start, end, kind, key, body in find_sections(tpl):
        parts.append(tpl[pos:start])
        val = lookup(ctx, key)
        if kind == "^":
            if not truthy(val):
                parts.append(render_template(body, ctx))
        elif truthy(val):
            if isinstance(val, list):
                for item in val:
                    scope = dict(item) if isinstance(item, dict) else {".": item}
                    scope["__parent__"] = ctx
                    parts.append(render_template(body, scope))
            elif isinstance(val, dict):
                scope = dict(val)
                scope["__parent__"] = ctx
                parts.append(render_template(body, scope))
            else:
                parts.append(render_template(body, ctx))
        pos = end
    parts.append(tpl[pos:])
    tpl = "".join(parts)

    def var(m):
        raw, esc = m.group(1), m.group(2)
        val = lookup(ctx, raw or esc)
        if val is None:
            return ""
        if isinstance(val, (dict, list)):
            return ""
        return str(val) if raw else html.escape(str(val), quote=True)

    return VAR.sub(var, tpl)


CHECK_JS = r"""
<script>
window.addEventListener('load', function () {
  const W = __W__, H = __H__;
  const issues = [];
  const label = el => (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).join('.') : el.tagName.toLowerCase())
      + ' "' + (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 50) + '"';
  const all = Array.from(document.querySelectorAll('body *'));
  for (const el of all) {
    if (el.classList.contains('bg') || el.closest('svg')) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    if (r.right > W + 1 || r.bottom > H + 1 || r.left < -1 || r.top < -1) {
      issues.push('outside canvas: ' + label(el) + ' [' + [r.left, r.top, r.right, r.bottom].map(Math.round).join(',') + ']');
    }
    const cs = getComputedStyle(el);
    const clips = ['hidden', 'clip', 'auto', 'scroll'];
    const hasText = Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim());
    if (hasText && (el.scrollWidth > el.clientWidth + 2) && cs.display !== 'inline') {
      issues.push('text wider than its box: ' + label(el));
    }
    if (hasText && (el.scrollHeight > el.clientHeight + 2) && clips.includes(cs.overflowY) && cs.display !== 'inline') {
      issues.push('text taller than its box: ' + label(el));
    }
    // clipped by an ancestor with overflow hidden
    let p = el.parentElement;
    while (p && p !== document.body) {
      const pcs = getComputedStyle(p);
      if (clips.includes(pcs.overflowX) || clips.includes(pcs.overflowY)) {
        const pr = p.getBoundingClientRect();
        if (r.right > pr.right + 2 || r.bottom > pr.bottom + 2 || r.left < pr.left - 2 || r.top < pr.top - 2) {
          issues.push('clipped by container: ' + label(el));
          break;
        }
      }
      p = p.parentElement;
    }
  }
  // overlap between leaf text blocks
  const leaves = all.filter(el => {
    if (el.classList.contains('bg') || el.closest('svg') || el.tagName === 'IMG') return false;
    const txt = (el.textContent || '').trim();
    if (!txt) return false;
    return !Array.from(el.children).some(c => (c.textContent || '').trim());
  });
  for (let i = 0; i < leaves.length; i++) {
    for (let j = i + 1; j < leaves.length; j++) {
      const a = leaves[i], b = leaves[j];
      if (a.contains(b) || b.contains(a)) continue;
      if (a.parentElement === b.parentElement && getComputedStyle(a).display === 'inline' && getComputedStyle(b).display === 'inline') continue;
      const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
      const ox = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
      const oy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
      if (ox > 3 && oy > 3) issues.push('overlap: ' + label(a) + ' <-> ' + label(b));
    }
  }
  const pre = document.createElement('pre');
  pre.id = 'release-images-check';
  pre.textContent = JSON.stringify(issues);
  document.body.appendChild(pre);
});
</script>
"""


def find_browser(explicit=None):
    cands = [explicit] if explicit else []
    cands += [os.environ.get("CHROME"), "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"]
    for c in cands:
        if c and shutil.which(c):
            return shutil.which(c)
    sys.exit("No Chrome/Chromium found. Install one or pass --browser /path/to/chrome.")


def font_css(theme):
    out = []
    for f in theme.get("font_files") or []:
        p = Path(f).expanduser()
        if p.exists():
            out.append(f"@font-face {{ font-family: '{p.stem}'; src: url('{p.as_uri()}'); }}")
    return "\n".join(out)


def file_uri(path, base):
    if not path:
        return ""
    p = Path(path)
    if not p.is_absolute():
        p = (base / p).resolve()
    if not p.exists():
        sys.exit(f"asset not found: {p}")
    return p.as_uri()


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-") or "image"


def terminal_html(term):
    if not term:
        return None
    lines = term.get("lines", [])
    rendered = []
    for ln in lines:
        s = html.escape(str(ln))
        s = re.sub(r"\{(\w+):(.*?)\}", lambda m: f'<span class="{m.group(1)}">{m.group(2)}</span>', s)
        rendered.append(s)
    return {"title": term.get("title", ""), "lines": "\n".join(rendered)}


def build_jobs(spec):
    jobs = []
    if spec.get("hero") is not None:
        jobs.append(("hero", "hero", spec["hero"]))
    cards = spec.get("cards") or []
    for i, c in enumerate(cards, 1):
        kind = "roundup" if c.get("layout") == "roundup" else "card"
        jobs.append((kind, c.get("id") or f"card-{i}", c))
    if spec.get("minor") is not None:
        m = dict(spec["minor"])
        m["layout"] = "roundup"
        jobs.append(("roundup", m.get("id") or "minor-features", m))
    if spec.get("credits") is not None:
        jobs.append(("credits", "credits", spec["credits"]))
    if spec.get("banner") is not None:
        jobs.append(("banner", "banner", spec["banner"]))
    return jobs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", nargs="?", default=str(HERE / "release.yaml"))
    ap.add_argument("--out", default=str(HERE / "out"), help="output directory for PNGs")
    ap.add_argument("--only", help="comma-separated job ids to render")
    ap.add_argument("--browser", help="path to Chrome/Chromium")
    ap.add_argument("--scale", type=float, default=1.0, help="device scale factor (2 = retina)")
    ap.add_argument("--keep-html", action="store_true", help="keep the intermediate HTML next to the PNGs")
    ap.add_argument("--allow-overflow", action="store_true", help="report overflow but exit 0")
    ap.add_argument("--list", action="store_true", help="list jobs and exit")
    args = ap.parse_args()

    spec_path = Path(args.spec).resolve()
    spec = yaml.safe_load(spec_path.read_text())
    base = spec_path.parent
    theme = dict(DEFAULT_THEME)
    theme.update(spec.get("theme") or {})
    release = dict(spec.get("release") or {})
    release.setdefault("brand", "familia")

    jobs = build_jobs(spec)
    if args.only:
        want = set(args.only.split(","))
        jobs = [j for j in jobs if j[1] in want or j[0] in want]
    if args.list:
        for kind, jid, _ in jobs:
            print(kind, jid)
        return 0

    browser = find_browser(args.browser)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    css = (HERE / "templates" / "style.css").read_text()
    logo = file_uri(theme.get("logo", "../../assets/logo/familia-arbol-mark.svg"), base)
    background = file_uri(theme.get("background", "assets/background.svg"), base) if theme.get("background", True) else ""
    credits_line = (spec.get("credits") or {}).get("line", "")

    n_cards = sum(1 for k, _, _ in jobs if k in ("card", "roundup"))
    card_no = 0
    flagged = 0
    manifest = []
    tmpdir = Path(tempfile.mkdtemp(prefix="release-images-"))
    try:
        for kind, jid, data in jobs:
            w, h = FORMATS[kind]
            tpl = (HERE / "templates" / f"{TEMPLATE_FOR[kind]}.html").read_text()
            data = dict(data)
            if data.get("terminal"):
                data["terminal"] = terminal_html(data["terminal"])
            ctx = {
                "release": release, "theme": theme, "css": css, "font_css": font_css(theme),
                "width": w, "height": h, "logo": logo, "background": background,
                "credits_line": credits_line,
                "body_class": ("card roundup" if kind == "roundup" else kind),
            }
            if kind == "hero":
                ctx["hero"] = data
            elif kind in ("card", "roundup"):
                card_no += 1
                ctx["card"] = data
                ctx["index"] = f"{card_no:02d}"
                ctx["total"] = f"{n_cards:02d}"
            elif kind == "credits":
                data.setdefault("eyebrow", "Credits")
                data.setdefault("built_on_title", "Built on")
                ctx["credits"] = data
            elif kind == "banner":
                ctx["banner"] = data
            page = render_template(tpl, ctx).replace("</body>", CHECK_JS.replace("__W__", str(w)).replace("__H__", str(h)) + "</body>")
            html_path = tmpdir / f"{jid}.html"
            html_path.write_text(page)
            prefix = {"hero": "01-hero", "banner": "90-banner", "credits": "80-credits"}.get(kind)
            if prefix is None:
                prefix = f"{10 + card_no:02d}-card"
            name = f"{prefix}-{slug(jid)}.png" if kind in ("card", "roundup") else f"{prefix}.png"
            if kind == "hero":
                name = f"01-hero-{slug(jid if jid != 'hero' else release.get('name', 'hero'))}.png"
            png = out / name
            common = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-sandbox",
                      "--allow-file-access-from-files", f"--force-device-scale-factor={args.scale}",
                      f"--window-size={w},{h}", "--virtual-time-budget=3000"]
            subprocess.run(common + [f"--screenshot={png}", html_path.as_uri()], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            dom = subprocess.run(common + ["--dump-dom", html_path.as_uri()], check=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120).stdout.decode()
            m = re.search(r'<pre id="release-images-check">(.*?)</pre>', dom, re.S)
            issues = json.loads(html.unescape(m.group(1))) if m else ["overflow check did not run"]
            if args.keep_html:
                shutil.copy(html_path, out / (png.stem + ".html"))
            status = "OK" if not issues else f"FLAGGED ({len(issues)})"
            print(f"{png.name:48s} {w}x{h}  {status}")
            for i in issues:
                print("    - " + i)
            flagged += bool(issues)
            manifest.append({"file": png.name, "format": kind, "id": jid, "width": w, "height": h, "issues": issues})
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    if flagged and not args.allow_overflow:
        print(f"{flagged} image(s) flagged by the overflow check", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
