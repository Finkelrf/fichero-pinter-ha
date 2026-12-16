"""Turn text and pictures into printer rasters. Pillow only."""

from __future__ import annotations

import io
import logging
from typing import Literal

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .protocol import DEFAULT_HEAD_PX, MAX_ROWS

_LOGGER = logging.getLogger(__name__)

DOTS_PER_MM = 8  # 203 DPI
MARGIN = 4

Align = Literal["left", "center", "right"]
Orientation = Literal["landscape", "portrait"]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except (OSError, TypeError):  # no FreeType: fixed-size bitmap font
        return ImageFont.load_default()


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_w: float | None) -> list[str]:
    """Greedy word wrap; breaks words longer than a line."""
    if max_w is None:
        return text.split("\n")
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else f"{cur} {word}"
            if font.getlength(cand) <= max_w:
                cur = cand
                continue
            if cur:
                lines.append(cur)
                cur = ""
            while len(word) > 1 and font.getlength(word) > max_w:
                k = len(word) - 1
                while k > 1 and font.getlength(word[:k]) > max_w:
                    k -= 1
                lines.append(word[:k])
                word = word[k:]
            cur = word
        lines.append(cur)
    return lines


def _line_height(font: ImageFont.FreeTypeFont) -> int:
    try:
        ascent, descent = font.getmetrics()
        return ascent + descent
    except AttributeError:
        return 12


def render_text(
    text: str,
    *,
    head_px: int = DEFAULT_HEAD_PX,
    font_size: int = 0,
    align: Align = "center",
    orientation: Orientation = "landscape",
    length_px: int | None = None,
) -> Image.Image:
    """Render text to a 1-bit-looking "L" image exactly ``head_px`` wide.

    ``landscape`` runs the text along the feed direction (reads sideways on the
    roll, the usual way for narrow labels); ``portrait`` runs across the head.
    ``length_px`` fixes the label length; ``None`` sizes it to the text.
    ``font_size`` 0 picks the largest size that fits.
    """
    text = text.strip("\n") or " "
    landscape = orientation == "landscape"
    # Frame = the canvas the text is laid out on, before any rotation.
    frame_w = length_px if landscape else head_px
    frame_h = head_px if landscape else length_px
    avail_w = None if frame_w is None else frame_w - 2 * MARGIN
    avail_h = None if frame_h is None else frame_h - 2 * MARGIN

    if font_size:
        sizes = [font_size]
    elif avail_h is None:
        sizes = [24]
    else:
        sizes = list(range(96, 7, -2))

    lines: list[str] = []
    font = _font(sizes[-1])
    line_h = _line_height(font)
    for size in sizes:
        font = _font(size)
        line_h = _line_height(font)
        lines = _wrap(text, font, avail_w)
        if avail_h is None or len(lines) * line_h <= avail_h:
            break

    text_w = max((font.getlength(line) for line in lines), default=0)
    block_h = len(lines) * line_h
    cw = frame_w or max(16, int(text_w) + 2 * MARGIN)
    ch = frame_h or max(16, block_h + 2 * MARGIN)

    img = Image.new("L", (cw, ch), 255)
    draw = ImageDraw.Draw(img)
    draw.fontmode = "1"  # no antialiasing: pure black/white glyphs
    y = (ch - block_h) // 2
    for line in lines:
        w = font.getlength(line)
        if align == "left":
            x = MARGIN
        elif align == "right":
            x = cw - MARGIN - w
        else:
            x = (cw - w) / 2
        draw.text((x, y), line, fill=0, font=font)
        y += line_h

    if landscape:
        img = img.rotate(90, expand=True)
    return img


def prepare_image(
    img: Image.Image,
    *,
    head_px: int = DEFAULT_HEAD_PX,
    max_rows: int | None = None,
    rotate: int = 0,
    dither: bool = True,
    fit: Literal["width", "contain"] = "width",
) -> Image.Image:
    """Scale any picture to the printhead and reduce it to black/white.

    ``fit="width"`` scales to the head width and crops at ``max_rows``;
    ``fit="contain"`` shrinks the whole picture to fit width x ``max_rows``.
    """
    max_rows = min(max_rows or MAX_ROWS, MAX_ROWS)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        flat = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        flat.alpha_composite(rgba)
        img = flat
    img = img.convert("L")
    if rotate:
        img = img.rotate(-rotate, expand=True)  # clockwise degrees

    w, h = img.size
    if fit == "contain":
        scale = min(head_px / w, max_rows / h)
        new_w, new_h = max(1, round(w * scale)), max(1, round(h * scale))
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        canvas = Image.new("L", (head_px, new_h), 255)
        canvas.paste(img, ((head_px - new_w) // 2, 0))
        img = canvas
    else:
        new_h = max(1, round(h * head_px / w))
        img = img.resize((head_px, new_h), Image.Resampling.LANCZOS)
        if new_h > max_rows:
            _LOGGER.warning("Image %dpx tall exceeds %dpx, cropping bottom", new_h, max_rows)
            img = img.crop((0, 0, head_px, max_rows))

    img = ImageOps.autocontrast(img, cutoff=1)
    if dither:
        return img.convert("1")  # Pillow default dither = Floyd-Steinberg
    return img.point(lambda p: 255 if p >= 128 else 0).convert("1", dither=Image.Dither.NONE)


def to_raster(img: Image.Image, head_px: int = DEFAULT_HEAD_PX) -> tuple[bytes, int]:
    """Pack to the printer format: (bytes, rows). 1 bit = black, MSB first."""
    if img.width != head_px:
        raise ValueError(f"Expected width {head_px}, got {img.width}")
    inverted = ImageOps.invert(img.convert("L")).convert("1", dither=Image.Dither.NONE)
    return inverted.tobytes(), img.height


def load_image(data: bytes) -> Image.Image:
    """Decode image bytes; raises ``ValueError`` if they are not an image."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as err:
        raise ValueError("Not a readable image") from err
    return img
