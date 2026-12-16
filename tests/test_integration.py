"""Setup, entities and services with a mocked printer."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fichero.const import DOMAIN
from custom_components.fichero.protocol import PrinterInfo, PrinterNotFound, PrinterStatus

ADDR = "AA:BB:CC:DD:EE:FF"
INFO = PrinterInfo("D11s", "2.4.6", "SN1", 86, PrinterStatus(0))
PRINTER = "custom_components.fichero.printer"


def make_entry(options=None) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDR,
        title="FICHERO_5836",
        data={"address": ADDR, "name": "FICHERO_5836", "model": "D11s"},
        options=options or {"paper_type": "label", "label_length_mm": 30, "density": 1},
    )


@pytest.fixture
def mock_probe():
    with patch(f"{PRINTER}.async_probe_printer", AsyncMock(return_value=INFO)) as m:
        yield m


@pytest.fixture
def mock_print():
    with patch(f"{PRINTER}.async_print_image", AsyncMock(return_value=INFO)) as m:
        yield m


async def setup(hass: HomeAssistant, entry=None) -> MockConfigEntry:
    entry = entry or make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_entities_created_and_battery_read(hass, mock_probe):
    await setup(hass)
    assert hass.states.get("sensor.fichero_5836_battery").state == "86"
    assert hass.states.get("sensor.fichero_5836_status").state == "ready"
    assert hass.states.get("text.fichero_5836_label_text") is not None
    assert hass.states.get("button.fichero_5836_print_label") is not None


async def test_setup_ok_when_printer_is_off(hass):
    with patch(f"{PRINTER}.async_probe_printer", AsyncMock(side_effect=PrinterNotFound("off"))):
        entry = await setup(hass)
    assert entry.state.value == "loaded"
    assert hass.states.get("sensor.fichero_5836_battery").state == "unknown"


async def test_print_text_service_uses_entry_settings(hass, mock_probe, mock_print):
    await setup(hass)
    await hass.services.async_call(
        DOMAIN, "print_text", {"text": "Spices", "copies": 2}, blocking=True
    )
    mock_print.assert_awaited_once()
    args = mock_print.await_args
    img, settings, copies = args.args[3], args.args[4], args.args[5]
    assert img.size == (96, 240)  # 30 mm label
    assert settings.paper_type == "label"
    assert settings.density == 1
    assert copies == 2
    assert args.kwargs["is_text"] is True


async def test_print_text_overrides_paper_and_density(hass, mock_probe, mock_print):
    await setup(hass)
    await hass.services.async_call(
        DOMAIN,
        "print_text",
        {"text": "Receipt", "paper_type": "continuous", "density": "2"},
        blocking=True,
    )
    img, settings = mock_print.await_args.args[3], mock_print.await_args.args[4]
    assert settings.paper_type == "continuous"
    assert settings.density == 2
    assert img.width == 96 and img.height != 240  # length follows text


async def test_print_image_from_path(hass, mock_probe, mock_print, tmp_path):
    from PIL import Image

    await setup(hass)
    path = tmp_path / "logo.png"
    Image.new("RGB", (200, 100), "black").save(path)
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    await hass.services.async_call(
        DOMAIN, "print_image", {"path": str(path), "dither": False}, blocking=True
    )
    mock_print.assert_awaited_once()
    assert mock_print.await_args.kwargs["dither"] is False
    assert mock_print.await_args.kwargs["is_text"] is False


async def test_print_image_path_outside_allowlist(hass, mock_probe, mock_print, tmp_path):
    await setup(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "print_image", {"path": str(tmp_path / "x.png")}, blocking=True
        )
    mock_print.assert_not_awaited()


async def test_print_image_not_an_image(hass, mock_probe, mock_print, tmp_path):
    await setup(hass)
    path = tmp_path / "fake.png"
    path.write_text("hello")
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "print_image", {"path": str(path)}, blocking=True)


async def test_print_image_needs_a_source(hass, mock_probe):
    await setup(hass)
    with pytest.raises(Exception, match="at least one"):
        await hass.services.async_call(DOMAIN, "print_image", {}, blocking=True)


async def test_text_entity_and_print_button(hass, mock_probe, mock_print):
    await setup(hass)
    await hass.services.async_call(
        "text",
        "set_value",
        {"entity_id": "text.fichero_5836_label_text", "value": "Hi"},
        blocking=True,
    )
    assert hass.states.get("text.fichero_5836_label_text").state == "Hi"
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.fichero_5836_print_label"}, blocking=True
    )
    mock_print.assert_awaited_once()


async def test_print_button_with_empty_text(hass, mock_probe, mock_print):
    await setup(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.fichero_5836_print_label"}, blocking=True
        )
    mock_print.assert_not_awaited()


async def test_print_failure_becomes_ha_error(hass, mock_probe):
    await setup(hass)
    with patch(f"{PRINTER}.async_print_image", AsyncMock(side_effect=PrinterNotFound("off"))):
        with pytest.raises(HomeAssistantError, match="not reachable"):
            await hass.services.async_call(DOMAIN, "print_text", {"text": "x"}, blocking=True)


async def test_status_sensor_after_print_shows_no_paper(hass, mock_probe):
    await setup(hass)
    no_paper = PrinterInfo("D11s", "2.4.6", "SN1", 80, PrinterStatus(0x04))
    with patch(f"{PRINTER}.async_print_image", AsyncMock(return_value=no_paper)):
        await hass.services.async_call(DOMAIN, "print_text", {"text": "x"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.fichero_5836_status").state == "no_paper"
    assert hass.states.get("sensor.fichero_5836_battery").state == "80"


async def test_device_registered_with_bluetooth_connection(hass, mock_probe):
    await setup(hass)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert (DOMAIN, ADDR) in device.identifiers
    assert device is not None
    assert device.model == "D11s"


async def test_two_printers_need_device_id(hass, mock_probe, mock_print):
    await setup(hass)
    second = MockConfigEntry(
        domain=DOMAIN,
        unique_id="11:22:33:44:55:66",
        title="Other",
        data={"address": "11:22:33:44:55:66", "name": "Other"},
        options={},
    )
    await setup(hass, second)
    with pytest.raises(ServiceValidationError, match="Several"):
        await hass.services.async_call(DOMAIN, "print_text", {"text": "x"}, blocking=True)


async def test_options_flow_changes_paper(hass, mock_probe):
    entry = await setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "paper_type": "continuous",
            "label_length_mm": 40,
            "density": "2",
            "head_width_px": 96,
            "poll_minutes": 0,
        },
    )
    await hass.async_block_till_done()
    assert entry.options["paper_type"] == "continuous"
    assert entry.options["density"] == 2
    assert entry.runtime_data.settings.paper_type == "continuous"


async def test_unload(hass, mock_probe):
    entry = await setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state.value == "not_loaded"
