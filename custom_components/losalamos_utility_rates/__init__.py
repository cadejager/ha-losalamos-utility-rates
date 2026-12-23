"""Los Alamos County utility rates for the energy dashboard."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_utc_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import DOMAIN, TIME_ZONE
from .coordinator import (
    ISSUE_OUT_OF_DATE,
    STORAGE_VERSION,
    RatesConfigEntry,
    RatesCoordinator,
)
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RatesConfigEntry) -> bool:
    """Set up the integration."""
    time_zone = await dt_util.async_get_time_zone(TIME_ZONE)
    assert time_zone is not None
    coordinator = RatesCoordinator(hass, entry, time_zone)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(
        async_track_utc_time_change(
            hass, coordinator.async_hour_changed, minute=0, second=0
        )
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RatesConfigEntry) -> bool:
    """Unload the integration."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_OUT_OF_DATE)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: RatesConfigEntry) -> None:
    """Delete the saved rates."""
    await Store(hass, STORAGE_VERSION, DOMAIN).async_remove()
