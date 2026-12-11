"""Build the SETI Commons brand kit from the site's own sources, so the design can be reproduced exactly.

Single sources of truth:
  openseti/static/style.css   colour, type and radius tokens (light and dark)
  openseti/static/network.js  cluster palette of the citation network
  openseti/static/graph.js    subfield (area) colours
  MARK below                  the logo geometry (a hexagonal network: six nodes around a centre node)

Outputs: SVG logos, PNG icons and the social card go to openseti/static/brand/ (public: favicons and link
previews use them); tokens.json goes to docs/brand/ (internal, not served).
Run:  .venv/Scripts/python scripts/brand_build.py        (needs the [brand] optional dependencies)
      .venv/Scripts/python scripts/brand_build.py --check (fails if tokens.json is out of date; used by the tests)
"""
from __future__ import annotations

from functools import lru_cache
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

    def colours(d: dict) -> dict:
        return {k: {"$type": "color", "$value": v} for k, v in d.items() if v.startswith("#")}

    return {
        "$description": "SETI Commons design tokens, generated from openseti/static/style.css by scripts/brand_build.py. "
                        "Do not edit by hand.",
        "color": {
            "light": colours(light),
            "dark": colours({**light, **dark}),
        },
        "data": {
            "cluster": {"$description": "Categorical palette for clusters, in fixed order (never cycled)",
                        **{str(i + 1): {"$type": "color", "$value": c} for i, c in enumerate(palette)}},
            "area": {"$description": "One colour per SETI subfield",
                     **{k: {"$type": "color", "$value": v} for k, v in areas.items()}},
        },
        "font": {
            "display": {"$type": "fontFamily", "$value": light["display"]},
            "sans": {"$type": "fontFamily", "$value": light["font"]},
            "mono": {"$type": "fontFamily", "$value": light["mono"]},
            "body-size": {"$type": "dimension", "$value": "16px"},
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
TAGLINE = "Search for signs of technology beyond Earth."
SLOGAN = "Give your AI agent one research task."


@lru_cache(maxsize=5)
def font_instance(bold: bool, face: str):
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    weight = 520 if face.startswith("newsreader") else (660 if bold else 460)
    return instantiateVariableFont(TTFont(STATIC / "fonts" / f"{face}.woff2"), {"wght": weight})


def text_path(text: str, size: float, x: float, y: float, tracking: float = -0.01,
              bold: bool = True, face: str = "dm-sans") -> tuple[str, float]:
    """Convert a local font to outlines, with a given baseline."""
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    font = font_instance(bold, face)
    gs, cmap, upm = font.getGlyphSet(), font.getBestCmap(), font["head"].unitsPerEm
    s = size / upm
    pen = SVGPathPen(gs, ntos=lambda n: str(round(n, 2)))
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


def _chart_paths(ink: str, accent: str, bg: str, muted: str) -> str:
    """Use the same projection and grid as the landing page, with self-contained labels."""
    import xml.etree.ElementTree as ET
    from jinja2 import Environment, FileSystemLoader
    sys.path.insert(0, str(ROOT))
    from openseti import sky, targets

    targets.set_seed_dir(ROOT / "seed")
    env = Environment(loader=FileSystemLoader(ROOT / "openseti" / "templates"), autoescape=True)
    rendered = env.get_template("_sky.html").render(sky=sky.chart())
    chart = ET.fromstring(rendered[rendered.index("<svg "):rendered.index("</svg>") + 6])
    chart.attrib.clear()
    chart.tag = "g"
    chart.set("transform", "translate(558 35) scale(1.06)")
    chart.set("color", ink)
    labels = {"ra-label": (11, muted), "star-id": (15, muted),
              "star-name": (19, accent), "star-distance": (14, ink)}
    for el in chart.iter():
        key = el.get("class")
        if key == "sky-label":
            el.attrib.update(fill=bg, width="174")
        if key == "sky-star":
            el.attrib.update(fill=ink)
        if key == "sky-target":
            el.set("color", accent)
        if el.tag == "text":
            size, colour = labels[key]
            x, y = float(el.get("x", 0)), float(el.get("y", el.get("dy", 0)))
            d, w = text_path(el.text.replace("τ", "Tau"), size, 0, y, bold=key == "star-name")
            x -= {"middle": w/2, "end": w}.get(el.get("text-anchor"), 0)
            transform = el.get("transform", "") + f" translate({x:.2f} 0)"
            el.clear()
            el.tag = "path"
            el.attrib.update(d=d, transform=transform.strip(), fill=colour, stroke=bg,
                             **{"stroke-width": "3", "paint-order": "stroke", "stroke-linejoin": "round"})
        for attr in list(el.attrib):
            if attr.startswith("data-") or attr == "class":
                del el.attrib[attr]
    return re.sub(r">\s+<", ">\n<", ET.tostring(chart, encoding="unicode"))


def social_svg(t: dict) -> str:
    light = t["color"]["light"]
    ink, accent, muted, bg = (light[k]["$value"] for k in ("ink", "accent", "muted", "bg"))
    lines = [(NAME, 32, 128, 108, ink, True, "dm-sans"),
             ("Search for signs", 76, 69, 240, ink, True, "newsreader"),
             ("of technology", 76, 69, 316, ink, True, "newsreader"),
             ("beyond Earth.", 76, 69, 392, accent, True, "newsreader-italic"),
             (SLOGAN, 25, 72, 461, muted, False, "dm-sans"),
             ("seticommons.org", 21, 72, 567, accent, True, "dm-sans")]
    paths = ""
    for text, size, x, y, col, bold, face in lines:
        d, w = text_path(text, size, x, y, tracking=-.034 if bold else -.008, bold=bold, face=face)
        assert x + w <= 620, f"Label collides with the chart: {text}"
        paths += f'<path d="{d}" fill="{col}"/>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">'
            f'<title>{NAME}. {TAGLINE} {SLOGAN}</title>'
            f'<rect width="1200" height="630" fill="{bg}"/>{mark_group(accent, 68, 69, 2.15)}'
            f'{paths}{_chart_paths(ink, accent, bg, muted)}</svg>\n')


def raster(path: Path, svg: str, width: int) -> None:
    from resvg_py import svg_to_bytes
    path.write_bytes(svg_to_bytes(svg_string=svg, width=width, skip_system_fonts=True))


# ---------------------------------------------------------------- main

def build() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    t = read_tokens()
    TOKENS.parent.mkdir(parents=True, exist_ok=True)
    TOKENS.write_text(json.dumps(t, indent=2) + "\n", encoding="utf-8", newline="\n")
    L, D = t["color"]["light"], t["color"]["dark"]
    acc_l, acc_d = L["accent"]["$value"], D["accent"]["$value"]
    files = {
        "mark.svg": mark_svg(acc_l, 96),
        "mark-on-dark.svg": mark_svg(acc_d, 96),
        "mark-ink.svg": mark_svg(L["ink"]["$value"], 96),
        "mark-white.svg": mark_svg("#ffffff", 96),
        "app-icon.svg": ('<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">'
                         f'<rect width="512" height="512" rx="112" fill="{acc_l}"/>'
                         f'{mark_group("#ffffff", 72, 72, 15.3333)}</svg>\n'),
        "wordmark.svg": wordmark_svg(acc_l, L["ink"]["$value"]),
        "wordmark-on-dark.svg": wordmark_svg(acc_d, D["ink"]["$value"]),
        "social-card.svg": social_svg(t),
    }
    for name, svg in files.items():
        (OUT / name).write_text(svg, encoding="utf-8", newline="\n")
    for px in (512, 192, 180, 48, 32):
        svg = files["app-icon.svg"]
        if px <= 48:
            svg = svg.replace(_mark_body("#ffffff"), _mark_body("#ffffff", MARK_SMALL))
        raster(OUT / f"icon-{px}.png", svg, px)
    raster(OUT / "social-card.png", files["social-card.svg"], 1200)
    (STATIC / "favicon.svg").write_text(favicon_svg(acc_l, acc_d), encoding="utf-8", newline="\n")
    _update_header_mark()
    manifest = {"name": NAME, "short_name": NAME, "description": TAGLINE, "start_url": "/", "display": "browser",
                "background_color": L["bg"]["$value"], "theme_color": L["bg"]["$value"],
                "icons": [{"src": f"/static/brand/icon-{p}.png", "sizes": f"{p}x{p}", "type": "image/png"}
                          for p in (192, 512)]}
    (STATIC / "site.webmanifest").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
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
