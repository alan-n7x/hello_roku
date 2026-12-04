#!/usr/bin/env python3
"""Gera os assets de canal (poster + splash) nos tamanhos exigidos pela Roku.

Arte e proposital e simples: fundo escuro + titulo, sem depender de material
de terceiros. Regenerar: `python3 tools/make_assets.py`.

Tamanhos (https://developer.roku.com/docs/developer-program/manifest.md):
  channel poster  FHD 540x405 | HD 290x218 | SD 214x144
  splash screen   FHD 1920x1080 | HD 1280x720 | SD 720x480
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "images"
BACKGROUND = "#101010"          # mesmo fundo da cena (0x101010FF)
FOREGROUND = "#FFFFFF"
ACCENT = "#72D7EE"              # azul claro, como no sample oficial
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

POSTERS = {"fhd": (540, 405), "hd": (290, 218), "sd": (214, 144)}
SPLASHES = {"fhd": (1920, 1080), "hd": (1280, 720), "sd": (720, 480)}


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except OSError:
        return ImageFont.load_default(size=size)


def _centered(draw: ImageDraw.ImageDraw, text: str, font, y: int, width: int, fill: str) -> None:
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text(((width - (right - left)) / 2 - left, y - top), text, font=font, fill=fill)


def _render(size: tuple[int, int], title: str, subtitle: str | None = None) -> Image.Image:
    width, height = size
    image = Image.new("RGB", size, BACKGROUND)
    draw = ImageDraw.Draw(image)
    title_font = _font(max(14, int(height * 0.11)))
    sub_font = _font(max(10, int(height * 0.05)))

    title_y = height * (0.40 if subtitle else 0.45)
    _centered(draw, title, title_font, int(title_y), width, FOREGROUND)
    if subtitle:
        _centered(draw, subtitle, sub_font, int(height * 0.40 + height * 0.15), width, ACCENT)
    return image


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for name, size in POSTERS.items():
        path = OUT / f"channel-poster_{name}.png"
        _render(size, "Hello World").save(path, "PNG", optimize=True)
        print(f"  ok {path.relative_to(ROOT)}  {size[0]}x{size[1]}")
    for name, size in SPLASHES.items():
        path = OUT / f"splash-screen_{name}.jpg"
        _render(size, "Hello World Roku", "BrightScript + SceneGraph").save(path, "JPEG", quality=90)
        print(f"  ok {path.relative_to(ROOT)}  {size[0]}x{size[1]}")


if __name__ == "__main__":
    main()
