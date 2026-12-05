# Approved Verdell identity

These SVGs trace the **upper-right peach/plum** lockup in the unchanged root
`Logo.png`. The original stacked symbol/wordmark relationship, outlines and
letterforms are preserved. Cutouts and the surrounding canvas are transparent.
There are no embedded pixels, substitute fonts, backgrounds, or redesigned shapes.

- `verdell-logo-light.svg`: plum `#541f34`, peach `#f69c70`.
- `verdell-logo-dark.svg`: seafoam `#a3d3c1`, chartreuse `#d4df83`.
- `verdell-symbol-light.svg`, `verdell-symbol-dark.svg`: the same symbol alone.
- `../brand-icon.svg`: identical to the light symbol; existing launcher asset path.

Both colorways have identical paths and transforms. Light colors flatten the
source sheet's slight raster texture into solid fills. Potrace smooths the raster
boundary; a source-resolution silhouette comparison measured 98.93% intersection
over union (the remaining difference is boundary tracing/antialiasing).

Regenerate from the repository root with `.venv/bin/python
ui/scripts/brand/trace-approved.py` (Pillow and potrace required). These are offline
authoring tools, not app dependencies. Header and favicon use the resolved app
appearance, including explicit preferences that override the OS theme.
