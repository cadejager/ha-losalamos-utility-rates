"""Test the prices in Home Assistant's own energy dashboard."""

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.energy.validate import async_validate
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from .conftest import County, Setup
from .test_init import ELECTRIC, GAS, GAS_VOLUME, USAGE, WATER, denver


def meter(hass: HomeAssistant, name: str, value: float, unit: str, kind: str) -> None:
    hass.states.async_set(
        f"sensor.{name}",
        str(value),
        {
            "unit_of_measurement": unit,
            "device_class": kind,
            "state_class": "total_increasing",
        },
    )


@pytest.mark.parametrize(
    ("source", "unit", "kind", "price", "used", "cost"),
    [
        ("gas", "thm", "energy", GAS, 10, 7.60),
        ("gas", "CCF", "gas", GAS_VOLUME, 10, 7.6 * 0.78 * 1.0069),
        ("gas", "ft³", "gas", GAS_VOLUME, 1000, 7.6 * 0.78 * 1.0069),
        ("water", "gal", "water", WATER, 1000, 8.94),
        ("water", "CCF", "water", WATER, 1, 0.00894 * 748.05195),
        ("grid", "kWh", "energy", ELECTRIC, 10, 1.10),
    ],
)
async def test_cost(
    recorder_mock: None,
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
    source: str,
    unit: str,
    kind: str,
    price: str,
    used: float,
    cost: float,
) -> None:
    # Gas needs December, when its rate is current; water needs a summer tier.
    freezer.move_to(
        denver(2026, 12, 22, 12) if source != "water" else denver(2027, 7, 1, 12)
    )
    hass.states.async_set(USAGE, "10000", {"unit_of_measurement": "gal"})
    await setup(water_usage_entity=USAGE)
    meter(hass, "meter", 100, unit, kind)
    assert await async_setup_component(hass, "energy", {})
    manager = await async_get_manager(hass)
    config: dict[str, object] = {
        "type": source,
        "stat_energy_from": "sensor.meter",
        "stat_cost": None,
        "entity_energy_price": price,
        "number_energy_price": None,
    }
    if source == "grid":
        config |= {
            "stat_energy_to": None,
            "stat_compensation": None,
            "entity_energy_price_export": None,
            "number_energy_price_export": None,
            "cost_adjustment_day": 0,
        }
    await manager.async_update({"energy_sources": [config]})
    await hass.async_block_till_done()

    meter(hass, "meter", 100 + used, unit, kind)
    await hass.async_block_till_done()
    total = hass.states.get("sensor.meter_cost")
    assert total is not None
    assert float(total.state) == pytest.approx(cost, abs=0.006)

    problems = (await async_validate(hass)).as_dict()["energy_sources"][0]
    assert not [p for p in problems if "unit" in p["type"]], problems
