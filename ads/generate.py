"""Build the ad creatives: each photo with a discount banner added below it, as an animated SVG.

    python ads/generate.py

The photo itself is not edited. It's resized to the ad width and embedded as a JPEG, and the
banner is drawn underneath. Banner animations are CSS inside the SVG, so they play in a plain
<img> tag and loop every 15 seconds, the same time each ad stays on screen.

Arms are (photo type) x (banner style): 2 x 4 = 8. Each arm has five creatives, one per photo of
that type; the server picks one of the five uniformly at random when it shows the arm.

Outputs:
    ads/creatives/<photo>__<style>.svg   40 creatives
    ads/catalog.json                      the 8 arms and their creatives
    ads/preview.html                      every creative on one page, for checking by eye
"""

from __future__ import annotations

import base64
import io
import json
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
PHOTOS = HERE / "photos"
CREATIVES = HERE / "creatives"

AD_WIDTH = 480  # px; the page shows ads at about half this, so they stay sharp on high-DPI screens
BANNER_HEIGHT = 140
LOOP_SECONDS = 15
JPEG_QUALITY = 82

HEADLINE = "20% OFF"
SUBLINE = "Running shoes · this week only"
TAG = "DEMO AD · NOT A REAL OFFER"

PHOTO_TYPES = {
    "wearing": "Worn on feet",
    "just_shoe": "Shoe only",
}

NEON = ["#39ff14", "#ff00cc", "#00f0ff", "#ffef00", "#ff3d00"]
NEON_TEXT = ["#ff00cc", "#2200ff", "#ff3d00", "#ff00cc", "#00f0ff"]


@dataclass(frozen=True)
class Style:
    key: str
    label: str
    css: str
    banner_fill: str
    text_fill: str
    sub_fill: str
    tag_fill: str
    glow: bool = False


FADE = f"""
.KEY-msg {{ animation: KEY-fade {LOOP_SECONDS}s ease-in-out infinite; }}
@keyframes KEY-fade {{
  0% {{ opacity: 0; }}
  20% {{ opacity: 1; }}
  80% {{ opacity: 1; }}
  100% {{ opacity: 0; }}
}}"""


def _flash_css() -> str:
    """Banner and text switch to a new fluorescent color every second."""
    n = len(NEON)
    bg = "\n".join(f"  {100 * i / n:.0f}% {{ fill: {c}; }}" for i, c in enumerate(NEON))
    fg = "\n".join(f"  {100 * i / n:.0f}% {{ fill: {c}; }}" for i, c in enumerate(NEON_TEXT))
    return f"""
.KEY-banner {{ animation: KEY-flashbg {n}s step-end infinite; }}
.KEY-msg text {{ animation: KEY-flashfg {n}s step-end infinite; }}
@keyframes KEY-flashbg {{
{bg}
}}
@keyframes KEY-flashfg {{
{fg}
}}"""


STYLES = [
    Style("classic_fade", "Classic, fades in and out", FADE, "#ffffff", "#1b1b1b", "#555555", "#8a8a8a"),
    Style("classic_static", "Classic, static", "", "#ffffff", "#1b1b1b", "#555555", "#8a8a8a"),
    Style("neon_fade", "Fluorescent, fades in and out", FADE, NEON[0], NEON[1], NEON[1], "#1b1b1b", glow=True),
    Style("neon_flash", "Fluorescent, changes color every second", _flash_css(), NEON[0], NEON_TEXT[0],
          NEON_TEXT[0], "#1b1b1b", glow=True),
]


def embed_photo(path: Path) -> tuple[str, int]:
    image = Image.open(path).convert("RGB")
    height = round(image.height * AD_WIDTH / image.width)
    image = image.resize((AD_WIDTH, height), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii"), height


def render_svg(photo_b64: str, photo_height: int, style: Style) -> str:
    w, h, b = AD_WIDTH, photo_height, BANNER_HEIGHT
    total = h + b
    glow = (
        f'<filter id="{style.key}-glow" x="-20%" y="-50%" width="140%" height="200%">'
        '<feDropShadow dx="0" dy="0" stdDeviation="3" flood-color="#ffffff" flood-opacity="0.9"/>'
        "</filter>"
        if style.glow
        else ""
    )
    text_filter = f' filter="url(#{style.key}-glow)"' if style.glow else ""
    divider = (
        f'<line x1="0" y1="{h + 0.5}" x2="{w}" y2="{h + 0.5}" stroke="#e2e2e2" stroke-width="1"/>'
        if style.banner_fill == "#ffffff"
        else ""
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{total}" viewBox="0 0 {w} {total}" role="img" aria-label="{HEADLINE} running shoes (demo ad)">
<style>
text {{ font-family: "Helvetica Neue", Arial, sans-serif; }}{style.css.replace("KEY", style.key)}
</style>
<defs>{glow}</defs>
<image href="data:image/jpeg;base64,{photo_b64}" x="0" y="0" width="{w}" height="{h}"/>
<rect class="{style.key}-banner" x="0" y="{h}" width="{w}" height="{b}" fill="{style.banner_fill}"/>
{divider}
<g class="{style.key}-msg"{text_filter}>
  <text x="{w / 2}" y="{h + 66}" text-anchor="middle" font-size="54" font-weight="800" letter-spacing="1" fill="{style.text_fill}">{HEADLINE}</text>
  <text x="{w / 2}" y="{h + 100}" text-anchor="middle" font-size="18" fill="{style.sub_fill}">{SUBLINE}</text>
</g>
<text x="{w / 2}" y="{total - 12}" text-anchor="middle" font-size="10" letter-spacing="1.5" fill="{style.tag_fill}" opacity="0.8">{TAG}</text>
</svg>
"""


def main() -> None:
    CREATIVES.mkdir(exist_ok=True)
    photos = {kind: sorted(PHOTOS.glob(f"{kind}_*.jpg")) for kind in PHOTO_TYPES}
    for kind, paths in photos.items():
        if not paths:
            raise SystemExit(f"no photos matching {kind}_*.jpg in {PHOTOS}")

    arms = []
    for kind, kind_label in PHOTO_TYPES.items():
        for style in STYLES:
            creatives = []
            for photo in photos[kind]:
                b64, height = embed_photo(photo)
                out = CREATIVES / f"{photo.stem}__{style.key}.svg"
                out.write_text(render_svg(b64, height, style), encoding="utf-8")
                creatives.append({
                    "path": f"creatives/{out.name}",
                    "photo": photo.name,
                    "width": AD_WIDTH,
                    "height": height + BANNER_HEIGHT,
                })
            arms.append({
                "id": len(arms),
                "slug": f"{kind}__{style.key}",
                "photo_type": kind,
                "style": style.key,
                "label": f"{kind_label} · {style.label}",
                "creatives": creatives,
            })

    catalog = {"loop_seconds": LOOP_SECONDS, "arms": arms}
    (HERE / "catalog.json").write_text(json.dumps(catalog, indent=2), encoding="utf-8")

    cards = "\n".join(
        f'<figure><img src="{c["path"]}" alt=""><figcaption>{arm["id"]}: {arm["label"]}<br>{c["photo"]}</figcaption></figure>'
        for arm in arms
        for c in arm["creatives"]
    )
    (HERE / "preview.html").write_text(
        f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Ad creatives</title>
<style>
body {{ font: 13px system-ui, sans-serif; margin: 24px; color: #191919; }}
main {{ display: grid; grid-template-columns: repeat(auto-fill, 240px); gap: 20px; }}
figure {{ margin: 0; }} img {{ width: 240px; display: block; }}
figcaption {{ color: #666; margin-top: 6px; }}
</style></head>
<body><h1>Ad creatives ({len(arms)} arms, {sum(len(a["creatives"]) for a in arms)} creatives)</h1><main>
{cards}
</main></body></html>
""",
        encoding="utf-8",
    )
    sizes = [p.stat().st_size for p in CREATIVES.glob("*.svg")]
    print(f"{len(sizes)} creatives, {min(sizes) // 1024}-{max(sizes) // 1024} KB each, {len(arms)} arms")


if __name__ == "__main__":
    main()
