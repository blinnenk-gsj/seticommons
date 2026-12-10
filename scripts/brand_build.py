"""Build the SETI Commons brand kit from the site's own sources, so the design can be reproduced exactly.

Single sources of truth:
  openseti/static/style.css   colour, type and radius tokens (light and dark)
  openseti/static/network.js  cluster palette of the citation network
  openseti/static/graph.js    subfield (area) colours
  MARK below                  the logo geometry (a hexagonal network: six nodes around a centre node)

Outputs: SVG logos, PNG icons and the social card go to openseti/static/brand/ (public: favicons and link
previews use them); tokens.json goes to docs/brand/ (internal, not served).
Run:  .venv/Scripts/python scripts/brand_build.py        (needs Pillow, fontTools, matplotlib for its DejaVu font)
      .venv/Scripts/python scripts/brand_build.py --check (fails if tokens.json is out of date; used by the tests)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "openseti" / "static"
OUT = STATIC / "brand"
TOKENS = ROOT / "docs" / "brand" / "tokens.json"   # internal: not served by the site

# ---------------------------------------------------------------- tokens


def _vars(block: str) -> dict[str, str]:
    return {k: v.strip() for k, v in re.findall(r"--([a-z0-9-]+):\s*([^;]+);", block)}


def read_tokens() -> dict:
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    light = _vars(re.search(r":root\s*\{(.*?)\}", css, re.S).group(1))
    dark = _vars(re.search(r':root\[data-theme="dark"\]\s*\{(.*?)\}', css, re.S).group(1))
    net = (STATIC / "network.js").read_text(encoding="utf-8")
    palette = re.findall(r'"(#[0-9a-fA-F]{6})"', re.search(r"PALETTE = \[(.*?)\]", net).group(1))
    graph = (STATIC / "graph.js").read_text(encoding="utf-8")
    areas = dict(re.findall(r'"([a-z-]+)":\s*"(#[0-9a-fA-F]{6})"', graph))
    hero = re.search(r"\.cta-band \{[^}]*linear-gradient\(135deg, (#[0-9a-f]{6}), (#[0-9a-f]{6})\)", css)

    def colours(d: dict) -> dict:
        return {k: {"$type": "color", "$value": v} for k, v in d.items() if v.startswith("#")}

    return {
        "$description": "SETI Commons design tokens, generated from openseti/static/style.css by scripts/brand_build.py. "
                        "Do not edit by hand.",
        "color": {
            "light": colours(light),
            "dark": colours({**light, **dark}),
            "night-sky": {"$description": "Backgrounds of the network map and the call-to-action band",
                          "deep": {"$type": "color", "$value": "#05070d"},
                          "band-start": {"$type": "color", "$value": hero.group(1)},
                          "band-end": {"$type": "color", "$value": hero.group(2)}},
        },
        "data": {
            "cluster": {"$description": "Categorical palette for clusters, in fixed order (never cycled)",
                        **{str(i + 1): {"$type": "color", "$value": c} for i, c in enumerate(palette)}},
            "area": {"$description": "One colour per SETI subfield",
                     **{k: {"$type": "color", "$value": v} for k, v in areas.items()}},
        },
        "font": {
            "sans": {"$type": "fontFamily", "$value": light["font"]},
            "mono": {"$type": "fontFamily", "$value": light["mono"]},
            "body-size": {"$type": "dimension", "$value": "15.5px"},
            "line-height": {"$type": "number", "$value": 1.6},
        },
        "radius": {"base": {"$type": "dimension", "$value": light["radius"]},
                   "card-large": {"$type": "dimension", "$value": "14px"},
                   "pill": {"$type": "dimension", "$value": "999px"}},
    }


# ---------------------------------------------------------------- logo geometry
# The mark lives on a 24-unit grid: a pointy-top hexagon of six small nodes (one at the top, one at the bottom)
# around a larger centre node, with thin lines joining the centre to each corner and the corners around the
# hexagon. Many agents, one question: a small network, or a wheel.
MARK = {"centre": (12.0, 12.0), "radius": 8.6, "node_r": 1.5, "centre_r": 2.45, "stroke": 0.85}
# Small sizes (favicon, 32 and 48 px icons) use heavier lines and nodes so the network does not vanish.
MARK_SMALL = {**MARK, "radius": 8.3, "node_r": 1.9, "centre_r": 2.9, "stroke": 1.7}


def _corners(m: dict = MARK) -> list[tuple[float, float]]:
    import math
    cx, cy = m["centre"]
    return [(cx + m["radius"] * math.cos(math.radians(a)), cy + m["radius"] * math.sin(math.radians(a)))
            for a in (-90, -30, 30, 90, 150, 210)]


def _mark_body(colour: str, m: dict = MARK) -> str:
    cx, cy = m["centre"]
    pts = _corners(m)
    ring = "M" + " L".join(f"{x:.3f} {y:.3f}" for x, y in pts) + "Z"
    spokes = "".join(f"M{cx:g} {cy:g}L{x:.3f} {y:.3f}" for x, y in pts)
    nodes = "".join(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{m["node_r"]}"/>' for x, y in pts)
    return (f'<path d="{ring}{spokes}" fill="none" stroke="{colour}" stroke-width="{m["stroke"]}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
            f'<g fill="{colour}">{nodes}<circle cx="{cx:g}" cy="{cy:g}" r="{m["centre_r"]}"/></g>')


def mark_svg(colour: str, size: int = 24, extra: str = "", m: dict = MARK) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24">{extra}'
            f'{_mark_body(colour, m)}</svg>\n')


def mark_group(colour: str, x: float, y: float, scale: float) -> str:
    return f'<g transform="translate({x:.2f} {y:.2f}) scale({scale:.4f})">{_mark_body(colour)}</g>'


def favicon_svg(light: str, dark: str) -> str:
    """Favicon that follows the browser's colour scheme (heavier small-size geometry)."""
    style = (f"<style>.m{{color:{light}}}@media (prefers-color-scheme: dark){{.m{{color:{dark}}}}}</style>")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{style}'
            f'<g class="m">{_mark_body("currentColor", MARK_SMALL)}</g></svg>\n')


def inline_mark(size: int = 22) -> str:
    """The mark as the site header draws it (currentColor, so it follows the text colour and theme)."""
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" aria-hidden="true">'
            f'{_mark_body("currentColor")}</svg>')


# ---------------------------------------------------------------- wordmark (outlined, so it renders the same everywhere)

NAME = "SETI Commons"
TAGLINE = "The open, AI-native search for extraterrestrial intelligence."
SLOGAN = "One question. Collective intelligence."


def _font_path(bold: bool = True) -> Path:
    import matplotlib
    return Path(matplotlib.__file__).parent / "mpl-data" / "fonts" / "ttf" / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")


def text_path(text: str, size: float, x: float, y: float, tracking: float = -0.01, bold: bool = True) -> tuple[str, float]:
    """SVG path data for text set in DejaVu Sans, baseline at y; returns (d, advance width)."""
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont
    font = TTFont(str(_font_path(bold)))
    gs, cmap, upm = font.getGlyphSet(), font.getBestCmap(), font["head"].unitsPerEm
    s = size / upm
    pen = SVGPathPen(gs)
    cx = x
    for ch in text:
        g = cmap[ord(ch)]
        gs[g].draw(TransformPen(pen, (s, 0, 0, -s, cx, y)))
        cx += gs[g].width * s + tracking * size
    return pen.getCommands(), cx - x


def wordmark_svg(mark: str, ink: str, bg: str | None = None) -> str:
    h, size = 64, 34.0
    d, w = text_path(NAME, size, 66, 44.5)
    width = int(66 + w + 10)
    rect = f'<rect width="{width}" height="{h}" rx="12" fill="{bg}"/>' if bg else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h}" viewBox="0 0 {width} {h}">'
            f'<title>{NAME}</title>{rect}{mark_group(mark, 8, 8, 2.0)}<path d="{d}" fill="{ink}"/></svg>\n')


# Social card layout (1200x630): mark on the left, name, tagline in two lines, slogan.
CARD = {"mark": (80, 222, 190), "x": 310, "right": 1140,
        "lines": [  # (text, size, baseline, bold, colour role)
            (NAME, 88, 252, True, "ink"),
            ("The open, AI-native search for", 36, 326, False, "muted"),
            ("extraterrestrial intelligence.", 36, 372, False, "muted"),
            (SLOGAN, 32, 446, True, "slogan")]}


def _card_colours(t: dict) -> dict:
    dark = t["color"]["dark"]
    return {"mark": dark["ink"]["$value"], "ink": dark["ink"]["$value"], "muted": dark["muted"]["$value"],
            "slogan": dark["accent"]["$value"]}


def social_svg(t: dict) -> str:
    band = t["color"]["night-sky"]
    col = _card_colours(t)
    mx, my, ms = CARD["mark"]
    paths = ""
    for text, size, base, bold, role in CARD["lines"]:
        d, w = text_path(text, size, CARD["x"], base, tracking=-0.01 if bold else 0, bold=bold)
        assert CARD["x"] + w <= CARD["right"], f"{text!r} is {w:.0f} px wide and would be clipped"
        paths += f'<path d="{d}" fill="{col[role]}"/>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">'
            f'<title>{NAME}: {TAGLINE} {SLOGAN}</title>'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{band["band-start"]["$value"]}"/>'
            f'<stop offset="1" stop-color="{band["band-end"]["$value"]}"/></linearGradient></defs>'
            f'<rect width="1200" height="630" fill="url(#g)"/>{mark_group(col["mark"], mx, my, ms / 24)}{paths}</svg>\n')


# ---------------------------------------------------------------- raster (Pillow, supersampled)

def _draw_mark(img, colour: str, box: tuple[float, float, float], m: dict = MARK) -> None:
    from PIL import ImageDraw
    x0, y0, side = box
    u = side / 24.0
    dr = ImageDraw.Draw(img)
    P = lambda x, y: (x0 + x * u, y0 + y * u)   # noqa: E731
    c = P(*m["centre"])
    pts = [P(x, y) for x, y in _corners(m)]
    sw = m["stroke"] * u
    w = max(1, round(sw))
    for i, p in enumerate(pts):
        dr.line([c, p], fill=colour, width=w)
        dr.line([p, pts[(i + 1) % 6]], fill=colour, width=w)
    for (x, y), r in [(p, m["node_r"] * u) for p in pts] + [(c, m["centre_r"] * u)]:
        dr.ellipse([x - r, y - r, x + r, y + r], fill=colour)


def icon_png(path: Path, px: int, fg: str, bg: str, radius_frac: float = 0.22, pad_frac: float = 0.14) -> None:
    from PIL import Image, ImageDraw
    k = 8
    S = px * k
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * radius_frac), fill=bg)
    pad = S * pad_frac
    _draw_mark(img, fg, (pad, pad, S - 2 * pad), MARK_SMALL if px <= 48 else MARK)
    img.resize((px, px), Image.LANCZOS).save(path, optimize=True)


def social_png(path: Path, t: dict) -> None:
    from PIL import Image, ImageDraw, ImageFont
    k = 2
    W, H = 1200 * k, 630 * k
    band = t["color"]["night-sky"]
    a = tuple(int(band["band-start"]["$value"][i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(band["band-end"]["$value"][i:i + 2], 16) for i in (1, 3, 5))
    img = Image.new("RGB", (W, H))
    px = img.load()
    for yy in range(H):
        for xx in range(0, W, 4):
            f = (xx / W + yy / H) / 2
            c = tuple(int(a[i] + (b[i] - a[i]) * f) for i in range(3))
            for dx in range(4):
                if xx + dx < W:
                    px[xx + dx, yy] = c
    col = _card_colours(t)
    mx, my, ms = CARD["mark"]
    _draw_mark(img, col["mark"], (mx * k, my * k, ms * k))
    dr = ImageDraw.Draw(img)
    for text, size, base, bold, role in CARD["lines"]:
        font = ImageFont.truetype(str(_font_path(bold)), size * k)
        assert dr.textlength(text, font=font) <= (CARD["right"] - CARD["x"]) * k, f"{text!r} would be clipped"
        dr.text((CARD["x"] * k, base * k), text, font=font, fill=col[role], anchor="ls")
    img.resize((1200, 630), Image.LANCZOS).save(path, optimize=True)


# ---------------------------------------------------------------- main

def build() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    t = read_tokens()
    TOKENS.parent.mkdir(parents=True, exist_ok=True)
    TOKENS.write_text(json.dumps(t, indent=2) + "\n", encoding="utf-8")
    L, D = t["color"]["light"], t["color"]["dark"]
    acc_l = L["accent"]["$value"]
    files = {
        "mark.svg": mark_svg(acc_l, 96),
        "mark-on-dark.svg": mark_svg(D["ink"]["$value"], 96),
        "mark-ink.svg": mark_svg(L["ink"]["$value"], 96),
        "mark-white.svg": mark_svg("#ffffff", 96),
        "app-icon.svg": ('<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">'
                         f'<rect width="512" height="512" rx="112" fill="{D["bg"]["$value"]}"/>'
                         f'{mark_group(D["ink"]["$value"], 72, 72, 15.3333)}</svg>\n'),
        "wordmark.svg": wordmark_svg(acc_l, L["ink"]["$value"]),
        "wordmark-on-dark.svg": wordmark_svg(D["ink"]["$value"], D["ink"]["$value"]),
        "social-card.svg": social_svg(t),
    }
    for name, svg in files.items():
        (OUT / name).write_text(svg, encoding="utf-8")
    for px in (512, 192, 180, 48, 32):
        icon_png(OUT / f"icon-{px}.png", px, D["ink"]["$value"], D["bg"]["$value"])
    social_png(OUT / "social-card.png", t)
    (STATIC / "favicon.svg").write_text(favicon_svg(acc_l, D["ink"]["$value"]), encoding="utf-8")
    _update_header_mark()
    manifest = {"name": NAME, "short_name": NAME, "description": TAGLINE, "start_url": "/", "display": "browser",
                "background_color": D["bg"]["$value"], "theme_color": D["bg"]["$value"],
                "icons": [{"src": f"/static/brand/icon-{p}.png", "sizes": f"{p}x{p}", "type": "image/png"}
                          for p in (192, 512)]}
    (STATIC / "site.webmanifest").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"brand kit written to {OUT.relative_to(ROOT)}: {len(files)} SVG, 6 PNG, favicon.svg, tokens.json")


def _update_header_mark() -> None:
    """Keep the inline mark in the site header (templates/base.html) identical to the brand kit."""
    base = ROOT / "openseti" / "templates" / "base.html"
    html = base.read_text(encoding="utf-8")
    new = re.sub(r'(<a class="brand" href="/">)<svg .*?</svg>', lambda m: m.group(1) + inline_mark(), html, count=1, flags=re.S)
    base.write_bytes(new.encode("utf-8"))


def check() -> int:
    want = json.dumps(read_tokens(), indent=2) + "\n"
    have = TOKENS.read_text(encoding="utf-8") if TOKENS.exists() else ""
    if want != have:
        print("tokens.json is out of date with style.css: run scripts/brand_build.py")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(check() if "--check" in sys.argv else build())
