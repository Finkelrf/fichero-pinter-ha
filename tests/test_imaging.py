"""Imaging tests."""

import pytest
from PIL import Image

from custom_components.fichero.imaging import (
    load_image,
    prepare_image,
    render_text,
    to_raster,
)


def dark_pixels(img: Image.Image) -> int:
    return sum(1 for p in img.convert("L").tobytes() if p < 128)


def test_label_text_landscape_size():
    img = render_text("Hello", length_px=240)
    assert img.size == (96, 240)
    assert dark_pixels(img) > 0


def test_label_text_portrait_size():
    img = render_text("Hello", orientation="portrait", length_px=240)
    assert img.size == (96, 240)
    assert dark_pixels(img) > 0


def test_continuous_length_follows_text():
    short = render_text("Hi", length_px=None)
    long = render_text("A much longer line of text", length_px=None)
    assert short.width == long.width == 96
    assert long.height > short.height


def test_continuous_portrait_grows_with_lines():
    one = render_text("one", orientation="portrait", length_px=None)
    three = render_text("one\ntwo\nthree", orientation="portrait", length_px=None)
    assert three.height > one.height


def test_long_word_does_not_crash():
    img = render_text(
        "Supercalifragilisticexpialidocious" * 3, orientation="portrait", length_px=240
    )
    assert img.size == (96, 240)


def test_empty_text_ok():
    assert render_text("", length_px=240).size == (96, 240)


def test_fixed_font_size_used():
    small = render_text("Hello", font_size=10, length_px=240)
    big = render_text("Hello", font_size=40, length_px=240)
    assert dark_pixels(big) > dark_pixels(small)


def test_black_image_is_all_ones():
    img = prepare_image(Image.new("RGB", (200, 100), "black"), dither=False)
    raster, rows = to_raster(img)
    assert rows == 48
    assert raster == b"\xff" * (12 * rows)


def test_white_image_is_all_zeros():
    img = prepare_image(Image.new("RGB", (200, 100), "white"), dither=False)
    raster, rows = to_raster(img)
    assert raster == b"\x00" * (12 * rows)


def test_transparent_png_prints_as_white():
    img = prepare_image(Image.new("RGBA", (50, 50), (0, 0, 0, 0)), dither=False)
    raster, _ = to_raster(img)
    assert raster == b"\x00" * len(raster)


def test_crop_to_max_rows():
    img = prepare_image(Image.new("L", (96, 1000), 0), max_rows=240)
    assert img.size == (96, 240)


def test_contain_fits_whole_picture():
    img = prepare_image(Image.new("L", (100, 1000), 0), max_rows=240, fit="contain")
    assert img.height == 240
    assert img.width == 96


def test_rotate_swaps_axes():
    img = prepare_image(Image.new("L", (200, 100), 0), rotate=90, dither=False)
    assert img.height == round(200 * 96 / 100)


def test_gradient_dither_has_both_colors():
    grad = Image.linear_gradient("L").resize((96, 96))
    img = prepare_image(grad, dither=True)
    count = dark_pixels(img)
    assert 0 < count < 96 * 96


def test_bit_order_msb_first():
    img = Image.new("1", (96, 1), 1)
    img.putpixel((0, 0), 0)  # leftmost pixel black
    raster, _ = to_raster(img)
    assert raster[0] == 0b10000000
    assert raster[1:] == b"\x00" * 11


def test_to_raster_rejects_wrong_width():
    with pytest.raises(ValueError):
        to_raster(Image.new("1", (50, 10)))


def test_load_image_rejects_garbage():
    with pytest.raises(ValueError):
        load_image(b"not an image")
