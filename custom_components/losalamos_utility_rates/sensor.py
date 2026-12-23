"""Price sensors for the energy dashboard."""

from abc import abstractmethod
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfEnergy,
    UnitOfVolume,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util.unit_conversion import VolumeConverter

from .const import (
    CONF_INCLUDE_TAXES,
    CONF_LOCATION,
    CONF_WATER_USAGE_ENTITY,
    DEFAULT_HEAT_CONTENT,
    DOMAIN,
    ELEVATION_FACTORS,
    RATES_URL,
)
from .coordinator import RatesConfigEntry, RatesCoordinator
from .parser import Section

GALLONS_PER_KGAL = 1000


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RatesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    async_add_entities(
        sensor(entry.runtime_data)
        for sensor in (
            GasPriceSensor,
            GasVolumePriceSensor,
            ElectricPriceSensor,
            WaterPriceSensor,
            SewerChargeSensor,
        )
    )


@dataclass
class Price:
    """A price before tax, and what it is made of."""

    amount: float
    attributes: dict[str, Any]


class RateSensor(CoordinatorEntity[RatesCoordinator], SensorEntity):
    """A price that is known for as long as we have any copy of its rates."""

    _attr_attribution = "Data from the Los Alamos Department of Public Utilities"
    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _key: str
    _utility: str

    def __init__(self, coordinator: RatesCoordinator) -> None:
        super().__init__(coordinator)
        self._options = coordinator.config_entry.options
        self._attr_translation_key = self._key
        self._attr_unique_id = f"{DOMAIN}_{self._key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, DOMAIN)},
            name="Los Alamos Utility Rates",
            manufacturer="Los Alamos Department of Public Utilities",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=RATES_URL,
        )
        self._update()

    @abstractmethod
    def _price(self) -> Price | None:
        """Return the price at this moment."""

    def _section(self, name: str) -> Section | None:
        return self.coordinator.data.sections.get(name)

    def _update(self) -> None:
        if (price := self._price()) is None:
            self._attr_available = False
            return
        self._attr_available = True
        tax_rate = (self._section("taxes") or {}).get(self._utility)
        taxed = self._options[CONF_INCLUDE_TAXES] and tax_rate is not None
        self._attr_native_value = round(
            price.amount * (1 + tax_rate / 100) if taxed else price.amount, 7
        )
        self._attr_extra_state_attributes = {
            "price_before_tax": round(price.amount, 7),
            "tax_rate_percent": tax_rate,
            "taxes_included": taxed,
            **price.attributes,
        }

    @property
    def available(self) -> bool:
        """Stay available on old rates when the county's site is down."""
        return self._attr_available

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update()
        super()._handle_coordinator_update()


class GasPriceSensor(RateSensor):
    """Gas price per therm, as billed."""

    _attr_native_unit_of_measurement = f"USD/{UnitOfEnergy.THERM}"
    _key = "gas_price"
    _utility = "gas"

    def _price(self) -> Price | None:
        data = self.coordinator.data
        today = self.coordinator.now().date()
        if (period := data.gas_period(today)) is None:
            return None
        return Price(
            period["total"],
            {
                "variable_cost_of_gas": period["variable_cost_of_gas"],
                "fixed_consumption_charge": period["fixed_consumption_charge"],
                "prior_month_adjustment": period["prior_month_adjustment"],
                "service_charge_per_month": (self._section("gas_service") or {}).get(
                    "service_charge"
                ),
                "valid_from": period["start"],
                "valid_until": period["end"],
                "out_of_date": not data.gas_is_current(today),
                "source": period["source"],
            },
        )


class GasVolumePriceSensor(GasPriceSensor):
    """Gas price per metered CCF, for meters that measure volume."""

    _attr_native_unit_of_measurement = f"USD/{UnitOfVolume.CENTUM_CUBIC_FEET}"
    _key = "gas_price_by_volume"

    def _price(self) -> Price | None:
        if (per_therm := super()._price()) is None:
            return None
        heat_content, heat_content_from = self._heat_content()
        elevation_factor = ELEVATION_FACTORS[self._options[CONF_LOCATION]]
        return Price(
            per_therm.amount * elevation_factor * heat_content,
            {
                "price_per_therm": per_therm.amount,
                "elevation_factor": elevation_factor,
                "heat_content": heat_content,
                "heat_content_from": heat_content_from,
                **per_therm.attributes,
            },
        )

    def _heat_content(self) -> tuple[float, str]:
        """Return the latest heat content, and the start of its period."""
        today = self.coordinator.now().date().isoformat()
        known = [
            (start, period["heat_content"])
            for start, period in self.coordinator.data.gas_periods.items()
            if start <= today and period["heat_content"] is not None
        ]
        if not known:
            return DEFAULT_HEAT_CONTENT, "default"
        start, heat_content = max(known)
        return heat_content, start


class ElectricPriceSensor(RateSensor):
    """Electric price at this hour, on residential schedule 6B."""

    _attr_native_unit_of_measurement = f"USD/{UnitOfEnergy.KILO_WATT_HOUR}"
    _key = "electric_price"
    _utility = "electric"

    def _price(self) -> Price | None:
        if (rates := self._section("electric")) is None:
            return None
        start, end = rates["peak_start_hour"], rates["peak_end_hour"]
        on_peak = start <= self.coordinator.now().hour < end
        return Price(
            rates["on_peak"] if on_peak else rates["off_peak"],
            {
                "period": "on_peak" if on_peak else "off_peak",
                "on_peak_price": rates["on_peak"],
                "off_peak_price": rates["off_peak"],
                "peak_hours": f"{start:02}:00-{end:02}:00",
                "demand_charge_per_kw": rates["demand_charge"],
                "service_charge_per_month": rates["service_charge"],
                "last_confirmed": self.coordinator.data.confirmed["electric"],
            },
        )


class WaterPriceSensor(RateSensor):
    """Price of the next gallon of water."""

    # The energy dashboard doesn't know kgal, and would take it for gallons.
    _attr_native_unit_of_measurement = f"USD/{UnitOfVolume.GALLONS}"
    _attr_suggested_display_precision = 5
    _key = "water_price"
    _utility = "water"

    def __init__(self, coordinator: RatesCoordinator) -> None:
        self._usage: float | None = None
        super().__init__(coordinator)

    async def async_added_to_hass(self) -> None:
        """Follow this month's usage, if there is a sensor for it."""
        await super().async_added_to_hass()
        if entity_id := self._options.get(CONF_WATER_USAGE_ENTITY):
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, entity_id, self._async_usage_changed
                )
            )
            self._read_usage(entity_id)
            self._update()

    def _read_usage(self, entity_id: str) -> None:
        """Read the usage, keeping the last value while it is unavailable."""
        if (state := self.hass.states.get(entity_id)) is None:
            return
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit not in VolumeConverter.VALID_UNITS:
            return
        try:
            self._usage = VolumeConverter.convert(
                float(state.state), unit, UnitOfVolume.GALLONS
            )
        except ValueError:
            return

    @callback
    def _async_usage_changed(self, event: Event[EventStateChangedData]) -> None:
        self._read_usage(event.data["entity_id"])
        self._update()
        self.async_write_ha_state()

    def _price(self) -> Price | None:
        if (rates := self._section("water")) is None:
            return None
        month = self.coordinator.now().month
        peak = rates["peak_start_month"] <= month <= rates["peak_end_month"]
        tier = None
        amount = rates["non_peak"]
        if peak:
            # Without usage, assume the first tier, which most use falls in.
            tier = sum((self._usage or 0) >= limit for limit in rates["tier_limits"])
            amount = rates["tier_prices"][tier]
        return Price(
            amount / GALLONS_PER_KGAL,
            {
                "season": "peak" if peak else "non_peak",
                "tier": None if tier is None else tier + 1,
                "month_usage_gallons": (
                    None if self._usage is None else round(self._usage, 1)
                ),
                "price_per_kgal": amount,
                "non_peak_price_per_kgal": rates["non_peak"],
                "tier_prices_per_kgal": rates["tier_prices"],
                "tier_limits_gallons": rates["tier_limits"],
                "service_charge_per_month": rates["service_charge"],
                "last_confirmed": self.coordinator.data.confirmed["water"],
            },
        )


class SewerChargeSensor(RateSensor):
    """Fixed monthly sewer charge. There is no charge by volume."""

    _attr_native_unit_of_measurement = "USD/month"
    _attr_suggested_display_precision = 2
    _key = "sewer_charge"
    _utility = "sewer"

    def _price(self) -> Price | None:
        if (rates := self._section("sewer")) is None:
            return None
        return Price(
            rates["customer_charge"] + rates["monthly_charge"],
            {**rates, "last_confirmed": self.coordinator.data.confirmed["sewer"]},
        )
