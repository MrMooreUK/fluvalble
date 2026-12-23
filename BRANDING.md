# Fluval BLE branding

Fluval BLE uses a lush, planted-aquarium identity called **Tank + Light**: a
glass tank with a green plant scape, an overhead LED light bar and a small
wireless signal, on a deep teal-navy rounded tile. It is original artwork and
uses no Fluval logos, icons or wordmarks.

## Assets

- `images/brand-icon-source.png` is the master: the approved tile cropped
  from the source art, 1024 × 1024 RGBA, with anti-aliased transparent
  corners. Every other image is generated from it.
- `images/logo.svg` is the banner artwork for README and marketing surfaces.
  The wordmark is outlined; the small lines use Inter.
- `images/logo.png` is the rendered README banner, 1120 × 360.
- `images/icon.png` is the rendered square icon, 512 × 512.
- `images/brand-logo.svg` and `images/brand-logo-dark.svg` are the icon and
  wordmark lockups for light and dark backgrounds. The wordmark is Inter
  ExtraBold converted to outlines, so rendering needs no installed fonts.
- `custom_components/fluvalble/icon.svg` is the Home Assistant SVG icon source.
- The SVGs embed a small 256 px preview of the tile, so they stay
  self-contained and light. The PNGs are rendered from the full master.
- `custom_components/fluvalble/brand/` holds the integration brand images
  shipped to Home Assistant (2026.3+ reads them locally):

  | File | Size |
  |---|---|
  | `icon.png` / `icon@2x.png` | 256 × 256 / 512 × 512 |
  | `logo.png` / `logo@2x.png` | 256 / 512 px tall, trimmed, dark wordmark for light themes |
  | `dark_logo.png` / `dark_logo@2x.png` | 256 / 512 px tall, trimmed, white wordmark for dark themes |

  The icon is a self-contained tile that works on both themes, so there is
  no `dark_icon`; Home Assistant falls back to `icon.png`.
  `tests/test_brand_assets.py` enforces the
  [brands image specification](https://github.com/home-assistant/brands#image-specification)
  and checks that the icon corners are transparent.

## Marketplace and HACS icon

Home Assistant shows the bundled `brand/` images on its Integrations page.

The old HACS store loaded icons only from `brands.home-assistant.io`, which no
longer accepts custom integrations, so custom listings showed a blank icon
([hacs/integration#5171](https://github.com/hacs/integration/issues/5171)).
That issue was closed as completed on 2026-10-16 with the note that it is fixed
in the Home Assistant Marketplace, which ships with Home Assistant 2026.11.
The fix was not made in HACS itself, so on HACS the blank icon can remain.

Per the [Marketplace guide](https://contributors.home-assistant.io/marketplace/guides/integrations/),
the Marketplace shows brand images before install too: the brands site reads
them from the **latest GitHub release** of each catalog integration. Nothing in
`hacs.json` or `manifest.json` controls the icon. A new icon therefore reaches
Marketplace listings only after the next release is published; the files on
`main` alone are not enough.

## Visual language

- **Tile:** deep teal-navy glass (`#0d2230`, `#12303a`) with a thin aqua rim.
- **Light:** warm cream-gold beam under a cyan LED bar (`#54f7ff`, `#00c8ff`).
- **Plants:** emerald and jade greens (`#1f8a5b`, `#54ffcf` glints).
- **Banner:** gradient `#031b2c` to `#05303a` to `#0a4a46`, with soft aqua and
  emerald glows.
- **Type:** Inter ExtraBold wordmark, white on dark and `#081522` on light.
- **Mood:** lush, calm, local-first, readable at 24 px.

## Regenerating PNGs

If the master or an SVG changes, regenerate everything with:

```bash
python3 -m pip install pillow cairosvg
python3 scripts/render_brand.py
```

The banner SVG uses live Inter text for its small lines, so render it on a
machine with Inter installed. To rebuild the master from new source artwork
(any rounded tile on a dark matte, at least 1024 px):

```bash
python3 scripts/render_brand.py --from-source path/to/artwork.jpg
```
