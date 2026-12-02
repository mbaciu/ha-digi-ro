"""The Digi Romania integration.

Author: PanTeraS
Login/2FA/parsing adapted from HAForgeLabs/utilitati_romania (MIT).
"""

from __future__ import annotations

__author__ = "PanTeraS"

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import DigiApiClient
from .coordinator import DigiDataCoordinator
from .const import DOMAIN
from .http import DigiInvoiceView

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]

type DigiConfigEntry = ConfigEntry[DigiDataCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: DigiConfigEntry) -> bool:
    """Set up Digi Romania from a config entry."""
    if not hass.data.get(f"{DOMAIN}_view"):  # fork: PDF proxy
        hass.http.register_view(DigiInvoiceView())
        hass.data[f"{DOMAIN}_view"] = True
    # Isolated session: Digi's cookies must never touch HA's shared jar.
    client = DigiApiClient(async_create_clientsession(hass))
    coordinator = DigiDataCoordinator(hass, entry, client)

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    coordinator._last_options = dict(entry.options)  # fork: reload only when OPTIONS change
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def _options_updated(hass: HomeAssistant, entry: DigiConfigEntry) -> None:
    # the coordinator also updates entry.data (rotated cookies) on every poll: ignore those
    if dict(entry.options) != getattr(entry.runtime_data, "_last_options", dict(entry.options)):
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: DigiConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
