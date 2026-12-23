"""The action that hands the tariffs to other integrations."""

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
import voluptuous as vol

from .const import DOMAIN
from .coordinator import RatesConfigEntry
from .tariff import COMMODITIES

ATTR_COMMODITY = "commodity"
SERVICE_GET_TARIFFS = "get_tariffs"
_SCHEMA = vol.Schema({vol.Optional(ATTR_COMMODITY): vol.In(COMMODITIES)})


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the action."""

    @callback
    def get_tariffs(call: ServiceCall) -> ServiceResponse:
        entries: list[RatesConfigEntry] = hass.config_entries.async_loaded_entries(
            DOMAIN
        )
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        wanted = call.data.get(ATTR_COMMODITY)
        return {
            "tariffs": [
                tariff
                for commodity in ((wanted,) if wanted else COMMODITIES)
                for tariff in entries[0].runtime_data.tariffs(commodity)
            ]
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_TARIFFS,
        get_tariffs,
        schema=_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
