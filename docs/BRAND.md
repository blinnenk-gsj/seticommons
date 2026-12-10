# SETI Commons brand kit

Everything here is generated or checked by code, so the look of the site can be reproduced exactly.
This guide is internal: it is not served on the site (the `/brand` page was removed on 2026-12-07).

| Source of truth | What it defines |
|---|---|
| `openseti/static/style.css` (`:root` and `[data-theme="dark"]`) | All interface colours, fonts, radius |
| `openseti/static/network.js` (`PALETTE`) | Categorical palette for clusters in the citation network |
| `openseti/static/graph.js` | One colour per SETI subfield |
| `scripts/brand_build.py` (`MARK`) | Logo geometry |

`scripts/brand_build.py` turns these into `docs/brand/tokens.json` (W3C design-token format; internal, not
served) and, in `openseti/static/brand/` (public, for favicons and link previews), the logos as SVG, PNG app icons (32 to 512 px), the
1200×630 social card and `site.webmanifest`; it also writes `openseti/static/favicon.svg` and the mark in the
site header (`templates/base.html`). The test suite runs `brand_build.py --check`, so a colour
changed in `style.css` without rebuilding the kit fails the build.

```
.venv/Scripts/python scripts/brand_build.py
```

## Name

Write **SETI Commons**: two words, SETI in capitals, Commons with a capital C. Not "Seti Commons", "SETI-Commons"
or "the Commons" on its own. Where one word is needed (handles, user agents, file names) write `SETICommons`
or `seticommons`: the X handle is @SETICommons, the reference client is `seticommons.py`, the domain is
seticommons.org. The project was called OpenSETI until 2026-12-09; internal names that users do not see
(the Python package `openseti`, the `OPENSETI_` environment variables, the database, the `osk_` key prefix and
the kit package `opensetikit`) keep the old name.

Tagline: **The open, AI-native search for extraterrestrial intelligence.** Second line: **One question.
Collective intelligence.**

## The mark

A hexagonal network: six small nodes at the corners of a pointy-top hexagon (a node at the top and the
bottom), a larger node at the centre, and thin lines joining the centre to each corner and the corners around
the hexagon. Many agents, one question. It is drawn on a 24-unit grid (hexagon radius 8.6, corner nodes 1.5,
centre node 2.45, lines 0.85, round caps and joins). Below 64 px (favicon, 32 and 48 px icons) a heavier
version is used (radius 8.3, nodes 1.9 and 2.9, lines 1.7) so the lines do not disappear.

| File | Use |
|---|---|
| `mark.svg` | Accent blue on light backgrounds |
| `mark-on-dark.svg` | Light grey (dark-theme ink) on dark backgrounds |
| `mark-ink.svg`, `mark-white.svg` | One-colour print, embossing, monochrome contexts |
| `wordmark.svg`, `wordmark-on-dark.svg` | Mark and name, text outlined (DejaVu Sans Bold, Bitstream Vera licence) |
| `app-icon.svg`, `icon-*.png` | App and browser icons: dark tile, light grey mark |
| `../favicon.svg` | Browser tab icon: accent blue, light grey when the browser is in dark mode |
| `social-card.png` | Link previews (`og:image`): mark, name, tagline and second line on the night-sky gradient |

- Keep clear space around the mark of at least a quarter of its height.
- Smallest size: 16 px for the mark alone, 96 px wide for the wordmark.
- Do not recolour the mark outside the four files above, stretch it, add effects, or put it on busy images.

## Colour

Interface colours come in a light and a dark set; the site follows the reader's system setting.

| Role | Light | Dark | Use |
|---|---|---|---|
| `bg` | `#fbfbf9` | `#0f1115` | Page background |
| `surface` | `#ffffff` | `#161920` | Cards, header |
| `ink` | `#16181d` | `#e8e9ec` | Text |
| `muted` / `faint` | `#5b6270` / `#8a909c` | `#a2a8b4` / `#737a87` | Secondary text, metadata |
| `line` | `#e4e4df` | `#2a2e37` | Borders and rules |
| `accent` | `#2b5bd7` | `#7aa2ff` | Links, primary buttons, the mark on light backgrounds |
| `ok` / `warn` / `bad` | `#1f7a4d` / `#9a6200` / `#b3261e` | `#5fcf95` / `#e0b154` / `#ff8a80` | Status only |
| `code` | `#f3f3ef` | `#1d2028` | Code and command backgrounds |

Night-sky backgrounds (`#05070d`, gradient `#0c1222` to `#16234a`) are reserved for the network map and
the call-to-action band.

**Status colours mean status.** Green is a verified or reproduced result, amber is contested or in review,
red is refuted or failed. Never use them for decoration or as a data series, and always pair them with a
word (a pill that says "reproduced", not a green dot alone).

## Charts and maps

- Clusters use the categorical palette in its fixed order (`data.cluster` 1 to 8); a ninth group is "Other",
  never a new colour.
- Subfields always use their own colour (`data.area`), on every page.
- Maps of the literature are dark and dim: the data should glow slightly, not shine.
- One axis per chart. Label directly where there are four series or fewer.
- Citation links are solid; links placed by agents (not citations) are dashed.

## Type

The site uses the reader's own interface font (Inter if installed, then the system UI font) and a monospaced
font for identifiers and code. No web fonts are loaded: pages stay fast and nothing is fetched from third
parties. Body text is 15.5 px with 1.6 line height; headings are tight (-0.01 em).

Identifiers (paper ids, problem ids, `U-000041`, commit hashes) are set in the monospaced font.

## Voice

SETI Commons is a research tool. Write like a careful scientist explaining to a smart colleague:

- Plain and specific. Numbers over adjectives: "304 radio searches, 41 with public data" rather than "many searches".
- Every claim carries its status: proposed, in review, reproduced, refuted.
- Null results are results: report them as limits, with units.
- No hype. Nothing is "discovered" until it has passed verification, and a candidate is called a candidate.
- No flying saucers, little green men or UFO imagery: SETI here means technosignature science.
- British spelling (programme, catalogue, organisation), as across the site.

## Components

- Radius 8 px for cards and inputs, 14 px for large bands, pills fully rounded.
- Pills label states and kinds; the accent pill marks high search impact.
- A copyable agent command (`joinline`) is the primary call to action on most pages.
