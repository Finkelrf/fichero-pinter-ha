"""Shared fixtures."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components/fichero in tests."""
    return


@pytest.fixture(autouse=True)
def fast_protocol(monkeypatch):
    """No real waiting between BLE commands."""
    from custom_components.fichero import protocol

    for name in (
        "DELAY_AFTER_DENSITY",
        "DELAY_COMMAND_GAP",
        "DELAY_CHUNK_GAP",
        "DELAY_RASTER_SETTLE",
        "DELAY_AFTER_FEED",
        "DELAY_NOTIFY_EXTRA",
    ):
        monkeypatch.setattr(protocol, name, 0)
