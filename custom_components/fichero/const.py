"""Constants for the Fichero Printer integration."""

from __future__ import annotations

DOMAIN = "fichero"

# Bluetooth names the Fichero / AiYin D11 family advertises.
LOCAL_NAME_PREFIXES = ("FICHERO", "D11", "D12", "CRAFTS&CO")

CONF_PAPER_TYPE = "paper_type"
CONF_LABEL_LENGTH_MM = "label_length_mm"
CONF_DENSITY = "density"
CONF_HEAD_WIDTH_PX = "head_width_px"
CONF_POLL_MINUTES = "poll_minutes"
CONF_FEED_DOTS = "feed_dots"

PAPER_LABEL = "label"  # sticker labels with gaps
PAPER_NORMAL = "continuous"  # plain continuous paper
PAPER_TYPES = [PAPER_LABEL, PAPER_NORMAL]

DEFAULT_PAPER_TYPE = PAPER_LABEL
DEFAULT_LABEL_LENGTH_MM = 30
DEFAULT_DENSITY = 1
DEFAULT_HEAD_WIDTH_PX = 96
DEFAULT_POLL_MINUTES = 0  # 0 = never poll, update after each print

# Dots to push the paper out after a print on continuous paper (tear-off).
CONTINUOUS_FEED_DOTS = 40
# Heads at least this wide (dots) print text upright across the paper by default.
WIDE_HEAD_PX = 192
# Extra feed after each sticker label so it clears the tear edge while the next
# label still starts in the same place. Calibrated on a Crafts&Co printer
# (D1_LJ20C_KS) with 15 x 50 mm stickers on a 23 mm pitch; adjustable in options.
DEFAULT_LABEL_FEED_DOTS = 70

ATTR_DEVICE_ID = "device_id"
ATTR_TEXT = "text"
ATTR_FONT_SIZE = "font_size"
ATTR_ALIGN = "align"
ATTR_ORIENTATION = "orientation"
ATTR_IMAGE = "image"
ATTR_PATH = "path"
ATTR_URL = "url"
ATTR_FIT = "fit"
ATTR_ROTATE = "rotate"
ATTR_DITHER = "dither"
ATTR_COPIES = "copies"
ATTR_DENSITY = "density"
ATTR_PAPER_TYPE = "paper_type"
ATTR_LABEL_LENGTH_MM = "label_length_mm"

SERVICE_PRINT_TEXT = "print_text"
SERVICE_PRINT_IMAGE = "print_image"

MAX_IMAGE_BYTES = 10 * 1024 * 1024
