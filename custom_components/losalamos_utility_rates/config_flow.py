"""Config and options flow."""

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers import selector
import voluptuous as vol

from .const import (
    CONF_INCLUDE_TAXES,
    CONF_LOCATION,
    CONF_WATER_USAGE_ENTITY,
    DOMAIN,
    ELEVATION_FACTORS,
    LOCATION_LOS_ALAMOS,
)
from .coordinator import RatesConfigEntry

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(
            CONF_LOCATION, default=LOCATION_LOS_ALAMOS
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(ELEVATION_FACTORS), translation_key=CONF_LOCATION
            )
        ),
        vol.Required(CONF_INCLUDE_TAXES, default=True): selector.BooleanSelector(),
        vol.Optional(CONF_WATER_USAGE_ENTITY): selector.EntitySelector(
            selector.EntitySelectorConfig(
                filter=selector.EntityFilterSelectorConfig(
                    domain=Platform.SENSOR,
                    device_class=[SensorDeviceClass.WATER, SensorDeviceClass.VOLUME],
                )
            )
        ),
    }
)


class RatesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up the integration. All settings are options, to be changed later."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the settings."""
        if user_input is not None:
            return self.async_create_entry(
                title="Los Alamos Utility Rates", data={}, options=user_input
            )
        return self.async_show_form(step_id="user", data_schema=OPTIONS_SCHEMA)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: RatesConfigEntry) -> RatesOptionsFlow:
        """Return the options flow."""
        return RatesOptionsFlow()


class RatesOptionsFlow(OptionsFlowWithReload):
    """Change the settings."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the settings."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
