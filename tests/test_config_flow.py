"""Setup wizard tests."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.fichero.const import DOMAIN
from custom_components.fichero.protocol import PrinterInfo, PrinterNotFound, PrinterStatus

ADDR = "AA:BB:CC:DD:EE:FF"
PRINTER = SimpleNamespace(address=ADDR, name="FICHERO_5836", rssi=-50)
OTHER = SimpleNamespace(address="11:22:33:44:55:66", name="JBL Speaker", rssi=-40)
INFO = PrinterInfo("D11s", "2.4.6", "SN1", 86, PrinterStatus(0))

FLOW = "custom_components.fichero.config_flow"


@pytest.fixture(autouse=True)
def no_real_entry_setup():
    """The wizard tests do not need entities."""
    with patch("custom_components.fichero.async_setup_entry", return_value=True):
        yield


@pytest.fixture
def discovery(request):
    devices = getattr(request, "param", [PRINTER, OTHER])
    with (
        patch(f"{FLOW}.async_discovered_service_info", return_value=devices),
        patch(f"{FLOW}.bluetooth.async_request_active_scan", AsyncMock()),
    ):
        yield


@pytest.fixture
def probe():
    with patch(f"{FLOW}.async_probe_printer", AsyncMock(return_value=INFO)) as mock:
        yield mock


@pytest.fixture
def test_print():
    with patch(f"{FLOW}.async_print_image", AsyncMock(return_value=INFO)) as mock:
        yield mock


async def test_full_wizard_label_paper(hass, discovery, probe, test_print):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "user"
    # only the printer is offered, plus the "not listed" escape hatch
    assert len(result["data_schema"].schema["address"].container) == 2

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDR})
    assert result["step_id"] == "connect"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "paper"
    assert result["description_placeholders"]["model"] == "D11s"
    assert result["description_placeholders"]["battery"] == "86%"
    # known model: head width is not asked
    assert "head_width_px" not in {str(k) for k in result["data_schema"].schema}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"paper_type": "label", "label_length_mm": 30, "density": "2"}
    )
    assert result["step_id"] == "test_print"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"print_test": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "FICHERO_5836"
    assert result["data"]["address"] == ADDR
    assert result["data"]["model"] == "D11s"
    assert result["options"] == {"paper_type": "label", "label_length_mm": 30, "density": 2}
    test_print.assert_awaited_once()


async def test_wizard_normal_paper_skip_test_print(hass, discovery, probe, test_print):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDR})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"paper_type": "continuous", "label_length_mm": 30, "density": "1"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"print_test": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["paper_type"] == "continuous"
    test_print.assert_not_awaited()


@pytest.mark.parametrize("discovery", [[OTHER]], indirect=True)
async def test_unknown_name_falls_back_to_all_devices(hass, discovery, probe):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "all_devices"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"address": OTHER.address}
    )
    assert result["step_id"] == "connect"


async def test_not_listed_escape_hatch(hass, discovery):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"address": "__show_all__"}
    )
    assert result["step_id"] == "all_devices"


@pytest.mark.parametrize("discovery", [[]], indirect=True)
async def test_abort_when_nothing_in_range(hass, discovery):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_unknown_model_asks_head_width(hass, discovery, test_print):
    odd = PrinterInfo("X9000", "1.0", None, 50, PrinterStatus(0))
    with patch(f"{FLOW}.async_probe_printer", AsyncMock(return_value=odd)):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"address": ADDR}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert "head_width_px" in {str(k) for k in result["data_schema"].schema}


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (PrinterNotFound("gone"), "not_found"),
        (TimeoutError(), "cannot_connect"),
    ],
)
async def test_connect_errors_then_retry(hass, discovery, error, key):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDR})
    with patch(f"{FLOW}.async_probe_printer", AsyncMock(side_effect=error)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "connect"
    assert result["errors"] == {"base": key}
    with patch(f"{FLOW}.async_probe_printer", AsyncMock(return_value=INFO)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "paper"


async def test_silent_device_is_not_a_printer(hass, discovery):
    with patch(f"{FLOW}.async_probe_printer", AsyncMock(return_value=PrinterInfo())):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"address": ADDR}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "not_a_printer"}


async def test_test_print_failure_allows_skip(hass, discovery, probe):
    with patch(f"{FLOW}.async_print_image", AsyncMock(side_effect=TimeoutError())):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"address": ADDR}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"paper_type": "label", "label_length_mm": 30, "density": "1"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"print_test": True}
        )
        assert result["errors"] == {"base": "print_failed"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"print_test": False}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_bluetooth_discovery_skips_picker(hass, probe):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=PRINTER
    )
    assert result["step_id"] == "connect"
    assert result["description_placeholders"]["name"] == "FICHERO_5836"


async def test_already_configured_aborts(hass, discovery):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    MockConfigEntry(domain=DOMAIN, unique_id=ADDR, data={"address": ADDR}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=PRINTER
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
