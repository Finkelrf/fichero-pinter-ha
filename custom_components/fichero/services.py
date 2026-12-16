"""Services: print_text and print_image."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import aiohttp
import voluptuous as vol
from homeassistant.components import media_source
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    ATTR_ALIGN,
    ATTR_COPIES,
    ATTR_DENSITY,
    ATTR_DEVICE_ID,
    ATTR_DITHER,
    ATTR_FIT,
    ATTR_FONT_SIZE,
    ATTR_IMAGE,
    ATTR_LABEL_LENGTH_MM,
    ATTR_ORIENTATION,
    ATTR_PAPER_TYPE,
    ATTR_PATH,
    ATTR_ROTATE,
    ATTR_TEXT,
    ATTR_URL,
    DOMAIN,
    MAX_IMAGE_BYTES,
    PAPER_TYPES,
    SERVICE_PRINT_IMAGE,
    SERVICE_PRINT_TEXT,
)
from .imaging import load_image

if TYPE_CHECKING:
    from .printer import FicheroCoordinator

_LOGGER = logging.getLogger(__name__)

_COMMON = {
    vol.Optional(ATTR_DEVICE_ID): cv.string,
    vol.Optional(ATTR_COPIES, default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=20)),
    vol.Optional(ATTR_DENSITY): vol.All(vol.Coerce(int), vol.Range(min=0, max=2)),
    vol.Optional(ATTR_PAPER_TYPE): vol.In(PAPER_TYPES),
    vol.Optional(ATTR_LABEL_LENGTH_MM): vol.All(vol.Coerce(int), vol.Range(min=5, max=300)),
}

PRINT_TEXT_SCHEMA = vol.Schema(
    {
        **_COMMON,
        vol.Required(ATTR_TEXT): cv.string,
        vol.Optional(ATTR_FONT_SIZE, default=0): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=200)
        ),
        vol.Optional(ATTR_ALIGN, default="center"): vol.In(["left", "center", "right"]),
        vol.Optional(ATTR_ORIENTATION): vol.In(["landscape", "portrait"]),
    }
)

PRINT_IMAGE_SCHEMA = vol.All(
    vol.Schema(
        {
            **_COMMON,
            vol.Optional(ATTR_IMAGE): vol.Any(cv.string, dict),
            vol.Optional(ATTR_PATH): cv.string,
            vol.Optional(ATTR_URL): cv.url,
            vol.Optional(ATTR_FIT, default="width"): vol.In(["width", "contain"]),
            vol.Optional(ATTR_ROTATE, default=0): vol.All(
                vol.Coerce(int), vol.In([0, 90, 180, 270])
            ),
            vol.Optional(ATTR_DITHER, default=True): cv.boolean,
        }
    ),
    cv.has_at_least_one_key(ATTR_IMAGE, ATTR_PATH, ATTR_URL),
)


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> FicheroCoordinator:
    """Find the printer a call targets."""
    entries = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if getattr(e, "runtime_data", None) is not None
    ]
    if device_id := call.data.get(ATTR_DEVICE_ID):
        device = dr.async_get(hass).async_get(device_id)
        for entry in entries:
            if device and entry.entry_id in device.config_entries:
                return entry.runtime_data
        raise ServiceValidationError("The selected device is not a loaded Fichero printer")
    if len(entries) == 1:
        return entries[0].runtime_data
    if not entries:
        raise ServiceValidationError("No Fichero printer is set up")
    raise ServiceValidationError("Several printers are set up: choose one with device_id")


async def _read_bytes(hass: HomeAssistant, call: ServiceCall) -> bytes:
    """Get image bytes from a media-browser pick, a local path or a URL."""
    if image := call.data.get(ATTR_IMAGE):
        media_id = image.get("media_content_id") if isinstance(image, dict) else image
        item = await media_source.async_resolve_media(hass, media_id, None)
        if path := getattr(item, "path", None):
            return await hass.async_add_executor_job(path.read_bytes)
        url = media_source.async_process_play_media_url(hass, item.url, allow_relative_url=True)
        return await _download(hass, url)

    if path := call.data.get(ATTR_PATH):
        if not hass.config.is_allowed_path(path):
            raise ServiceValidationError(
                f"{path} is not in an allowed directory (see allowlist_external_dirs)"
            )

        def _read() -> bytes:
            with open(path, "rb") as file:
                return file.read(MAX_IMAGE_BYTES + 1)

        try:
            data = await hass.async_add_executor_job(_read)
        except OSError as err:
            raise ServiceValidationError(f"Cannot read {path}: {err}") from err
        if len(data) > MAX_IMAGE_BYTES:
            raise ServiceValidationError("Image file is too large")
        return data

    return await _download(hass, call.data[ATTR_URL])


async def _download(hass: HomeAssistant, url: str) -> bytes:
    session = async_get_clientsession(hass)
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
            resp.raise_for_status()
            data = await resp.content.read(MAX_IMAGE_BYTES + 1)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise HomeAssistantError(f"Could not download image: {err}") from err
    if len(data) > MAX_IMAGE_BYTES:
        raise ServiceValidationError("Image is too large")
    return data


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's services."""

    async def print_text(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        settings = coordinator.with_overrides(
            paper_type=call.data.get(ATTR_PAPER_TYPE),
            label_length_mm=call.data.get(ATTR_LABEL_LENGTH_MM),
            density=call.data.get(ATTR_DENSITY),
        )
        await coordinator.async_print_text(
            call.data[ATTR_TEXT],
            settings=settings,
            copies=call.data[ATTR_COPIES],
            font_size=call.data[ATTR_FONT_SIZE],
            align=call.data[ATTR_ALIGN],
            orientation=call.data.get(ATTR_ORIENTATION),
        )

    async def print_image(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        settings = coordinator.with_overrides(
            paper_type=call.data.get(ATTR_PAPER_TYPE),
            label_length_mm=call.data.get(ATTR_LABEL_LENGTH_MM),
            density=call.data.get(ATTR_DENSITY),
        )
        data = await _read_bytes(hass, call)
        try:
            img = await hass.async_add_executor_job(load_image, data)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await coordinator.async_print_image(
            img,
            settings=settings,
            copies=call.data[ATTR_COPIES],
            fit=call.data[ATTR_FIT],
            rotate=call.data[ATTR_ROTATE],
            dither=call.data[ATTR_DITHER],
        )

    hass.services.async_register(DOMAIN, SERVICE_PRINT_TEXT, print_text, PRINT_TEXT_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_PRINT_IMAGE, print_image, PRINT_IMAGE_SCHEMA)
