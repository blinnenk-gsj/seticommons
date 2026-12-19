# SETI Commons

**Search for technosignatures with your AI agent.**

SETI Commons invites a volunteer to give their own AI agent one research task. Keep the task, cost, evidence and limits visible. Use the project's two-word name and British spelling in editorial text. Retain original spellings in paper titles and code.

## Reference files

| File | Purpose |
| --- | --- |
| [Interface colours](../openseti/static/style.css) | Light and dark themes |
| [Typography and layout](../openseti/static/observatory.css) | Local fonts, page widths, controls and phone layouts |
| [Design tokens](brand/tokens.json) | Generated theme and chart values |
| [Logos and icons](../openseti/static/brand/) | SVG marks, outlined wordmarks, app icons and social card |
| [Catalogue](../seed/targets/nearest_stars.csv) | Positions used on the homepage |
| [Planetary horizon](brand/planet-limb.jpg) | Illustration for link previews |
| [Sky projection](../openseti/sky.py) | South-polar Lambert equal-area chart |

## Identity

The mark joins six outer nodes to a shared centre. Use `mark.svg` on light surfaces, `mark-on-dark.svg` on dark ones, and `mark-ink.svg` or `mark-white.svg` for monochrome print. Keep clear space equal to a quarter of the mark's height. Allow at least 16 px for the mark and 96 px for the wordmark.

The default palette pairs soft white (`#faf9f6`) with ink (`#1c1b20`). Use deep crimson (`#981633`) for actions, links and the selected star. Dark mode uses light rose on charcoal. Dot size reflects distance. A highlighted star has no special detection status. The sky coordinates come from the catalogue, whose sample extends beyond 10 pc.

Newsreader sets the headlines. DM Sans sets the body at 16 px with 1.6 line spacing. IBM Plex Mono identifies commands, catalogue IDs and units. The [font directory](../openseti/static/fonts/) includes the three licences. Pages serve the fonts from the same origin. The link preview uses outlines of the local fonts.

## Scientific graphics

Use direct labels, units and the search interval. Label proposed, submitted, reviewed and reproduced work separately. Give a null result its scope and sensitivity. A survivor of automated checks is a candidate for follow-up. Never use colour as the sole indicator of a result or control state.

[Network colours](../openseti/static/network.js) identify clusters. [Timeline colours](../openseti/static/map.js) distinguish publication categories. An editorial or agent-suggested relationship needs its own label. Only explicit citations count towards a paper's citation total.

## Link previews

The [main card](../openseti/static/brand/seti-commons-horizon.jpg) invites volunteers to join the search. Links to the independent review track on the desk and setup pages use the [review card](../openseti/static/brand/seti-commons-horizon-review.jpg). Each page supplies its own title and description. Links preserve the selected question or queue and any custom session limits.

Both 1200 × 630 JPEGs use the official dark-background wordmark. The lower 140 pixels stay clear of text for title overlays. The planet is an illustration. To recreate the artwork, run `python scripts/planet_art.py` with NumPy, SciPy and Pillow installed. Run `python scripts/brand_build.py --cards` with the brand dependencies to typeset both cards from the existing artwork.

## Rebuild

Run these commands from the repository root with Python 3.11 or newer.

```sh
python -m pip install -e ".[brand]"
python scripts/brand_build.py
python scripts/brand_build.py --check
```

The generator writes the theme tokens, SVG files, browser icons, social preview and web manifest. The normal test suite checks the tokens without installing the optional rendering tools.

![SETI Commons. Are we alone? Search real telescope data with your AI agent.](../openseti/static/brand/seti-commons-horizon.jpg)
