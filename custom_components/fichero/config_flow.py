"""Setup wizard for the Fichero Printer integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_DENSITY,
    CONF_FEED_DOTS,
    CONF_HEAD_WIDTH_PX,
    CONF_LABEL_LENGTH_MM,
    CONF_PAPER_TYPE,
    CONF_POLL_MINUTES,
    DEFAULT_DENSITY,
    DEFAULT_HEAD_WIDTH_PX,
    DEFAULT_LABEL_FEED_DOTS,
    DEFAULT_LABEL_LENGTH_MM,
    DEFAULT_PAPER_TYPE,
    DEFAULT_POLL_MINUTES,
    DOMAIN,
    LOCAL_NAME_PREFIXES,
    PAPER_TYPES,
)
from .printer import (
    BLE_ERRORS,
    PrintSettings,
    async_print_image,
    async_probe_printer,
    async_render_text,
)
from .protocol import PrinterInfo, PrinterNotFound

_LOGGER = logging.getLogger(__name__)

SHOW_ALL = "__show_all__"
KNOWN_96PX_MODELS = ("D11", "D12", "FICHERO")
# Wider printers (Crafts&Co label maker, 48 mm head at 203 DPI) report other names.
WIDE_HEAD_WIDTH_PX = 384


def _looks_like_printer(info: BluetoothServiceInfoBleak) -> bool:
    return bool(info.name) and info.name.upper().startswith(LOCAL_NAME_PREFIXES)


def _paper_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=PAPER_TYPES,
            translation_key=CONF_PAPER_TYPE,
            mode=SelectSelectorMode.LIST,
        )
    )


def _density_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=["0", "1", "2"],
            translation_key=CONF_DENSITY,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def _settings_schema(defaults: dict[str, Any], *, ask_head: bool, poll: bool) -> vol.Schema:
    """Schema shared by the wizard's paper step and the options flow."""
    fields: dict[Any, Any] = {
        vol.Required(
            CONF_PAPER_TYPE, default=defaults.get(CONF_PAPER_TYPE, DEFAULT_PAPER_TYPE)
        ): _paper_selector(),
        vol.Required(
            CONF_LABEL_LENGTH_MM,
            default=defaults.get(CONF_LABEL_LENGTH_MM, DEFAULT_LABEL_LENGTH_MM),
        ): NumberSelector(
            NumberSelectorConfig(
                min=5, max=300, step=1, unit_of_measurement="mm", mode=NumberSelectorMode.BOX
            )
        ),
        vol.Required(
            CONF_DENSITY, default=str(defaults.get(CONF_DENSITY, DEFAULT_DENSITY))
        ): _density_selector(),
    }
    if ask_head:
        fields[
            vol.Required(
                CONF_HEAD_WIDTH_PX,
                default=defaults.get(CONF_HEAD_WIDTH_PX, DEFAULT_HEAD_WIDTH_PX),
            )
        ] = NumberSelector(
            NumberSelectorConfig(
                min=8, max=2000, step=8, unit_of_measurement="px", mode=NumberSelectorMode.BOX
            )
        )
    if poll:
        fields[
            vol.Required(
                CONF_FEED_DOTS, default=defaults.get(CONF_FEED_DOTS, DEFAULT_LABEL_FEED_DOTS)
            )
        ] = NumberSelector(
            NumberSelectorConfig(
                min=0, max=255, step=1, unit_of_measurement="dots", mode=NumberSelectorMode.BOX
            )
        )
        fields[
            vol.Required(
                CONF_POLL_MINUTES, default=defaults.get(CONF_POLL_MINUTES, DEFAULT_POLL_MINUTES)
            )
        ] = NumberSelector(
            NumberSelectorConfig(
                min=0, max=1440, step=1, unit_of_measurement="min", mode=NumberSelectorMode.BOX
            )
        )
    return vol.Schema(fields)


def _clean_settings(user_input: dict[str, Any]) -> dict[str, Any]:
    """Normalize selector output to stored types."""
    out = dict(user_input)
    out[CONF_DENSITY] = int(out[CONF_DENSITY])
    out[CONF_LABEL_LENGTH_MM] = int(out[CONF_LABEL_LENGTH_MM])
    if CONF_HEAD_WIDTH_PX in out:
        out[CONF_HEAD_WIDTH_PX] = int(out[CONF_HEAD_WIDTH_PX])
    if CONF_FEED_DOTS in out:
        out[CONF_FEED_DOTS] = int(out[CONF_FEED_DOTS])
    if CONF_POLL_MINUTES in out:
        out[CONF_POLL_MINUTES] = int(out[CONF_POLL_MINUTES])
    return out


class FicheroConfigFlow(ConfigFlow, domain=DOMAIN):
    """Wizard: pick printer -> connect -> choose paper -> test print."""

    VERSION = 1

    def __init__(self) -> None:
        """Init wizard state."""
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}
        self._address: str | None = None
        self._name: str = ""
        self._info: PrinterInfo | None = None
        self._settings: dict[str, Any] = {}

    # --- step 1: find the printer -------------------------------------

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Printer discovered by Home Assistant's Bluetooth scanner."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address
        self._name = discovery_info.name or discovery_info.address
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_connect()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """List nearby printers."""
        if user_input is not None:
            if user_input[CONF_ADDRESS] == SHOW_ALL:
                return await self.async_step_all_devices()
            return await self._select(user_input[CONF_ADDRESS])

        await bluetooth.async_request_active_scan(self.hass)
        configured = self._async_current_ids(include_ignore=False)
        self._discovered = {
            i.address: i
            for i in async_discovered_service_info(self.hass, connectable=True)
            if i.address not in configured
        }
        printers = {a: i for a, i in self._discovered.items() if _looks_like_printer(i)}
        if not printers:
            if not self._discovered:
                return self.async_abort(reason="no_devices_found")
            return await self.async_step_all_devices()

        options = {a: f"{i.name} ({a})" for a, i in printers.items()}
        options[SHOW_ALL] = "My printer is not listed"
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(options)}),
        )

    async def async_step_all_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fallback: every Bluetooth device in range (name unknown)."""
        if user_input is not None:
            return await self._select(user_input[CONF_ADDRESS])
        options = {
            a: f"{i.name or 'Unnamed'} ({a}) {i.rssi} dBm"
            for a, i in sorted(self._discovered.items(), key=lambda kv: -kv[1].rssi)
        }
        return self.async_show_form(
            step_id="all_devices",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(options)}),
        )

    async def _select(self, address: str) -> ConfigFlowResult:
        await self.async_set_unique_id(address, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        info = self._discovered.get(address)
        self._address = address
        self._name = (info.name if info else None) or address
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_connect()

    # --- step 2: connect and read the printer --------------------------

    async def async_step_connect(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the user to power the printer on, then read model/battery."""
        assert self._address is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._info = await async_probe_printer(self.hass, self._address, self._name)
            except PrinterNotFound:
                errors["base"] = "not_found"
            except BLE_ERRORS as err:
                _LOGGER.warning("Probe of %s failed: %r", self._address, err)
                errors["base"] = "cannot_connect"
            else:
                if not (self._info.model or self._info.firmware):
                    errors["base"] = "not_a_printer"
                else:
                    return await self.async_step_paper()
        return self.async_show_form(
            step_id="connect",
            data_schema=vol.Schema({}),
            description_placeholders={"name": self._name},
            errors=errors,
        )

    # --- step 3: paper -------------------------------------------------

    async def async_step_paper(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose sticker labels or plain paper, size and darkness."""
        model = (self._info.model if self._info else None) or ""
        ask_head = not model.upper().startswith(KNOWN_96PX_MODELS)
        if user_input is not None:
            self._settings = _clean_settings(user_input)
            return await self.async_step_test_print()
        info = self._info
        return self.async_show_form(
            step_id="paper",
            data_schema=_settings_schema(
                {CONF_HEAD_WIDTH_PX: WIDE_HEAD_WIDTH_PX}, ask_head=ask_head, poll=False
            ),
            description_placeholders={
                "model": (info.model if info else None) or "?",
                "firmware": (info.firmware if info else None) or "?",
                "battery": f"{info.battery}%" if info and info.battery is not None else "?",
            },
        )

    # --- step 4: test print --------------------------------------------

    async def async_step_test_print(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Optionally print a test label, then finish."""
        assert self._address is not None
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"error": ""}
        if user_input is not None:
            if not user_input["print_test"]:
                return self._create()
            settings = PrintSettings.from_mapping(self._settings)
            try:
                img = await async_render_text(self.hass, "Home Assistant", settings)
                await async_print_image(
                    self.hass,
                    self._address,
                    self._name,
                    img,
                    settings,
                    is_text=True,
                )
            except BLE_ERRORS as err:
                _LOGGER.warning("Test print failed: %r", err)
                errors["base"] = "print_failed"
                placeholders["error"] = str(err) or type(err).__name__
            else:
                return self._create()
        return self.async_show_form(
            step_id="test_print",
            data_schema=vol.Schema({vol.Required("print_test", default=True): BooleanSelector()}),
            description_placeholders=placeholders,
            errors=errors,
        )

    def _create(self) -> ConfigFlowResult:
        assert self._address is not None
        info = self._info or PrinterInfo()
        return self.async_create_entry(
            title=self._name,
            data={
                CONF_ADDRESS: self._address,
                CONF_NAME: self._name,
                "model": info.model,
                "firmware": info.firmware,
                "serial": info.serial,
            },
            options=self._settings,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FicheroOptionsFlow:
        """Options (paper, density, polling) after setup."""
        return FicheroOptionsFlow()


class FicheroOptionsFlow(OptionsFlow):
    """Change paper type, label size, density and polling later."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Single options form."""
        if user_input is not None:
            return self.async_create_entry(data=_clean_settings(user_input))
        defaults = {**self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=_settings_schema(defaults, ask_head=True, poll=True),
        )
