"""Render the Fluval BLE brand images from the approved Tank + Light artwork.

Everything is built from one master, ``images/brand-icon-source.png``: a
1024x1024 RGBA rounded-square tile with transparent corners.

Writes:

- ``custom_components/fluvalble/brand/`` to the Home Assistant brands spec
  (https://github.com/home-assistant/brands#image-specification):
  ``icon.png`` 256x256 and ``icon@2x.png`` 512x512 (square), plus
  ``logo.png`` / ``dark_logo.png`` with a 256 px shortest side and the
  ``@2x`` variants at 512 px, trimmed to their visible content.
- ``images/icon.png`` (512x512) and ``images/logo.png`` (1120x360 banner).
- A small embedded preview inside each brand SVG, so the SVGs stay
  self-contained and light (the PNGs use the full master, not the preview).

The icon is a self-contained tile that reads on light and dark themes, so no
``dark_icon`` variant is shipped; Home Assistant falls back to ``icon.png``.

Usage (from the repository root):

    python3 -m pip install cairosvg pillow
    python3 scripts/render_brand.py

To rebuild the master from a new approved source image (any square-ish
tile on a dark matte, at least 1024 px):

    python3 scripts/render_brand.py --from-source path/to/artwork.jpg

The banner SVG uses live Inter text for its small lines, so install Inter
before rendering it. The wordmark itself is outlined and needs no fonts.
"""

from __future__ import annotations

import argparse
import base64
import io
import re
from pathlib import Path

import cairosvg
from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "images"
BRAND = ROOT / "custom_components" / "fluvalble" / "brand"
MASTER = IMAGES / "brand-icon-source.png"
ICON_SVG = ROOT / "custom_components" / "fluvalble" / "icon.svg"
LOGO_SVG = IMAGES / "brand-logo.svg"
DARK_LOGO_SVG = IMAGES / "brand-logo-dark.svg"
BANNER_SVG = IMAGES / "logo.svg"
ALL_SVGS = (ICON_SVG, LOGO_SVG, DARK_LOGO_SVG, BANNER_SVG)

MASTER_SIZE = 1024
# Corner radius of the rounded-square tile, as a share of its side.
CORNER_RATIO = 0.205
PREVIEW_SIZE = 256
ICON_SIZES = {"icon.png": 256, "icon@2x.png": 512}
LOGO_HEIGHTS = {"": 256, "@2x": 512}
# Render oversized, then downsample, so trimmed edges stay crisp.
SUPERSAMPLE = 2
BANNER_SIZE = (1120, 360)

# ``<image href="data:...">``: the embedded tile in every brand SVG.
_IMAGE_HREF = re.compile(r'(<image\b[^>]*?\bhref=")data:image/png;base64,[A-Za-z0-9+/=]+(")')


def _png_bytes(image: Image.Image, **kwargs: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True, **kwargs)
    return buffer.getvalue()


def _data_uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _rounded_mask(size: int, radius: float, inset: float = 0.0) -> Image.Image:
    """Anti-aliased rounded-square alpha mask (drawn at 4x, then reduced)."""
    scale = 4
    mask = Image.new("L", (size * scale, size * scale), 0)
    draw = ImageDraw.Draw(mask)
    edge = inset * scale
    draw.rounded_rectangle(
        (edge, edge, size * scale - 1 - edge, size * scale - 1 - edge),
        radius=(radius - inset) * scale,
        fill=255,
    )
    return mask.resize((size, size), Image.LANCZOS)


def _tile_bbox(source: Image.Image) -> tuple[int, int, int, int]:
    """Bounding box of the tile on the near-black matte around it."""
    rgb = source.convert("RGB")
    matte = rgb.getpixel((4, 4))
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, matte)).convert("L")
    mask = diff.point(lambda v: 255 if v > 5 else 0)
    # Ignore thin noise: keep only rows and columns with a lot of tile pixels.
    cols = mask.resize((rgb.width, 1), Image.BOX).point(lambda v: 255 if v > 40 else 0)
    rows = mask.resize((1, rgb.height), Image.BOX).point(lambda v: 255 if v > 40 else 0)
    left, _, right, _ = cols.getbbox() or (0, 0, rgb.width, 1)
    _, top, _, bottom = rows.getbbox() or (0, 0, 1, rgb.height)
    return left, top, right, bottom


def make_master(source_path: Path) -> Image.Image:
    """Crop the tile out of the source art and cut clean transparent corners."""
    source = Image.open(source_path)
    tile = source.convert("RGB").crop(_tile_bbox(source))
    tile = tile.resize((MASTER_SIZE, MASTER_SIZE), Image.LANCZOS).convert("RGBA")
    # Inset by 2 px so no matte or dark outline survives on light backgrounds.
    tile.putalpha(_rounded_mask(MASTER_SIZE, MASTER_SIZE * CORNER_RATIO, inset=2))
    return tile


def load_master() -> Image.Image:
    image = Image.open(MASTER).convert("RGBA")
    if image.size != (MASTER_SIZE, MASTER_SIZE):
        raise SystemExit(f"{MASTER.name} must be {MASTER_SIZE}x{MASTER_SIZE}, got {image.size}")
    return image


def _save(image: Image.Image, path: Path) -> None:
    image.save(path, format="PNG", optimize=True)
    print(f"wrote {path.relative_to(ROOT)} ({image.width}x{image.height}, {path.stat().st_size} bytes)")


def _trim(image: Image.Image) -> Image.Image:
    """Crop transparent padding so the image has minimal empty edges."""
    bbox = image.getchannel("A").getbbox()
    return image.crop(bbox) if bbox else image


def _with_image(svg_text: str, png: bytes) -> str:
    uri = _data_uri(png)
    new, count = _IMAGE_HREF.subn(lambda m: f"{m.group(1)}{uri}{m.group(2)}", svg_text)
    if count != 1:
        raise SystemExit("expected exactly one embedded <image> in the SVG")
    return new


def _render(svg: Path, master_png: bytes, *, width: int | None = None, height: int | None = None) -> Image.Image:
    text = _with_image(svg.read_text(encoding="utf-8"), master_png)
    png = cairosvg.svg2png(bytestring=text.encode("utf-8"), output_width=width, output_height=height)
    return Image.open(io.BytesIO(png)).convert("RGBA")


def update_svg_previews(master: Image.Image) -> None:
    """Refresh the small embedded tile inside every brand SVG."""
    preview = master.resize((PREVIEW_SIZE, PREVIEW_SIZE), Image.LANCZOS)
    # An 8-bit palette keeps each SVG small; gradients still read cleanly.
    preview = preview.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.FLOYDSTEINBERG)
    png = _png_bytes(preview)
    for svg in ALL_SVGS:
        svg.write_text(_with_image(svg.read_text(encoding="utf-8"), png), encoding="utf-8")
        print(f"updated {svg.relative_to(ROOT)} ({svg.stat().st_size} bytes)")


def render_icons(master: Image.Image) -> None:
    for name, size in ICON_SIZES.items():
        _save(master.resize((size, size), Image.LANCZOS), BRAND / name)
    # README / marketing copy of the square icon.
    _save(master.resize((512, 512), Image.LANCZOS), IMAGES / "icon.png")


def render_logos(master_png: bytes) -> None:
    for prefix, svg in (("", LOGO_SVG), ("dark_", DARK_LOGO_SVG)):
        full = _trim(_render(svg, master_png, height=512 * SUPERSAMPLE))
        for suffix, height in LOGO_HEIGHTS.items():
            width = round(full.width * height / full.height)
            _save(full.resize((width, height), Image.LANCZOS), BRAND / f"{prefix}logo{suffix}.png")


def render_banner(master_png: bytes) -> None:
    width, height = BANNER_SIZE
    full = _render(BANNER_SVG, master_png, width=width * SUPERSAMPLE, height=height * SUPERSAMPLE)
    _save(full.resize(BANNER_SIZE, Image.LANCZOS), IMAGES / "logo.png")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--from-source", type=Path, help="rebuild the master from new source artwork")
    args = parser.parse_args()

    if args.from_source:
        master = make_master(args.from_source)
        master.save(MASTER, format="PNG", optimize=True)
        print(f"wrote {MASTER.relative_to(ROOT)} ({MASTER.stat().st_size} bytes)")
    master = load_master()
    master_png = MASTER.read_bytes()

    BRAND.mkdir(parents=True, exist_ok=True)
    update_svg_previews(master)
    render_icons(master)
    render_logos(master_png)
    render_banner(master_png)


if __name__ == "__main__":
    main()
