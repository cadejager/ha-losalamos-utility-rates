"""Tests for the config and options flow."""

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.losalamos_utility_rates.const import DOMAIN

from .conftest import County, Setup


async def test_user_flow(
    hass: HomeAssistant, county: County, enable_custom_integrations: None
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {"location": "los_alamos", "include_taxes": True}
    await hass.async_block_till_done()
    gas = hass.states.get("sensor.los_alamos_utility_rates_gas_price")
    assert gas is not None
    assert float(gas.state) == 0.818425

    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert again["type"] is FlowResultType.ABORT


async def test_options_flow(hass: HomeAssistant, county: County, setup: Setup) -> None:
    entry = await setup(water_usage_entity="sensor.water")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    # Leaving the usage sensor out clears it.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"location": "white_rock", "include_taxes": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {"location": "white_rock", "include_taxes": True}
    gas = hass.states.get("sensor.los_alamos_utility_rates_gas_price_by_volume")
    assert gas is not None
    assert gas.attributes["elevation_factor"] == 0.81
