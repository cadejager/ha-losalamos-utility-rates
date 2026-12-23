"""Tests for fetching, falling back, and the sensors."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.losalamos_utility_rates.const import DOMAIN

from .conftest import FIXTURES, County, Setup

PREFIX = "sensor.los_alamos_utility_rates_"
GAS = PREFIX + "gas_price"
GAS_VOLUME = PREFIX + "gas_price_by_volume"
ELECTRIC = PREFIX + "electric_price"
WATER = PREFIX + "water_price"
SEWER = PREFIX + "sewer_charge"
USAGE = "sensor.water_this_month"


def denver(*args: int) -> datetime:
    return datetime(*args, tzinfo=ZoneInfo("America/Denver"))


async def move_to(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: datetime
) -> None:
    freezer.move_to(when)
    async_fire_time_changed(hass, when)
    await hass.async_block_till_done(wait_background_tasks=True)


def state(hass: HomeAssistant, entity_id: str) -> State:
    found = hass.states.get(entity_id)
    assert found is not None
    return found


def value(hass: HomeAssistant, entity_id: str) -> float:
    return float(state(hass, entity_id).state)


def issue(hass: HomeAssistant) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, "rates_out_of_date")


@pytest.fixture(autouse=True)
def december(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(denver(2026, 12, 22, 12))


async def test_prices(hass: HomeAssistant, county: County, setup: Setup) -> None:
    await setup()
    gas = state(hass, GAS)
    assert float(gas.state) == 0.76
    assert gas.attributes["unit_of_measurement"] == "USD/thm"
    assert gas.attributes["variable_cost_of_gas"] == 0.24
    assert gas.attributes["fixed_consumption_charge"] == 0.48
    assert gas.attributes["prior_month_adjustment"] == 0.04
    assert gas.attributes["service_charge_per_month"] == 15.53
    assert gas.attributes["valid_until"] == "2027-01-07"
    assert gas.attributes["out_of_date"] is False
    assert gas.attributes["source"] == "page"

    volume = state(hass, GAS_VOLUME)
    assert volume.attributes["unit_of_measurement"] == "USD/CCF"
    assert float(volume.state) == pytest.approx(0.76 * 0.78 * 1.0069)
    assert volume.attributes["heat_content_from"] == "2026-12-08"

    assert value(hass, ELECTRIC) == 0.11
    assert state(hass, WATER).attributes["unit_of_measurement"] == "USD/gal"
    assert value(hass, WATER) == 0.00813
    assert value(hass, SEWER) == pytest.approx(69.33)
    assert issue(hass) is None


async def test_taxes_and_white_rock(
    hass: HomeAssistant, county: County, setup: Setup
) -> None:
    await setup(include_taxes=True, location="white_rock")
    assert value(hass, GAS) == pytest.approx(0.76 * 1.076875)
    assert state(hass, GAS).attributes["price_before_tax"] == 0.76
    assert value(hass, GAS_VOLUME) == pytest.approx(
        0.76 * 0.81 * 1.0069 * 1.076875, abs=1e-6
    )
    assert value(hass, WATER) == pytest.approx(0.00813 * 1.05)


async def test_electric_price_switches_on_los_alamos_hours(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert hass.config.time_zone != "America/Denver"
    await setup()
    for month, day in ((12, 22), (7, 4)):
        year = 2026 if month == 12 else 2027
        for hour, price in ((16, 0.11), (17, 0.197), (22, 0.197), (23, 0.11)):
            await move_to(hass, freezer, denver(year, month, day, hour, 0))
            assert value(hass, ELECTRIC) == price
    assert state(hass, ELECTRIC).attributes["period"] == "off_peak"


async def test_next_gas_rate_waits_for_the_8th(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The page can show next month's rate before it applies."""
    county.page = (FIXTURES / "rates_2026_11.html").read_text(encoding="utf-8")
    county.serve()
    freezer.move_to(denver(2026, 12, 6, 12))
    await setup()
    assert value(hass, GAS) == 0.60

    county.page = (FIXTURES / "rates_2026_12.html").read_text(encoding="utf-8")
    county.serve()
    await move_to(hass, freezer, denver(2026, 12, 7, 12, 30))
    assert value(hass, GAS) == 0.60
    await move_to(hass, freezer, denver(2026, 12, 8, 0, 0))
    assert value(hass, GAS) == 0.76


async def test_old_gas_rate_is_refreshed_when_it_ends(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
) -> None:
    county.page = (FIXTURES / "rates_2026_11.html").read_text(encoding="utf-8")
    county.serve(pdf_status=404)
    freezer.move_to(denver(2026, 12, 7, 23, 30))
    entry = await setup()
    # Without the PDF there is a problem to retry; start from a clean day.
    entry.runtime_data.update_interval = timedelta(days=1)
    assert value(hass, GAS) == 0.60

    county.page = (FIXTURES / "rates_2026_12.html").read_text(encoding="utf-8")
    county.serve()
    await move_to(hass, freezer, denver(2026, 12, 8, 0, 0))
    await move_to(hass, freezer, denver(2026, 12, 8, 0, 1))
    assert value(hass, GAS) == 0.76


async def test_pdf_covers_for_an_old_page(
    hass: HomeAssistant, county: County, setup: Setup
) -> None:
    county.page = (FIXTURES / "rates_2026_11.html").read_text(encoding="utf-8")
    county.serve()
    await setup()
    assert value(hass, GAS) == 0.76
    assert state(hass, GAS).attributes["source"] == "pdf"
    assert issue(hass) is None


async def test_pdf_is_used_when_the_page_is_down(
    hass: HomeAssistant, county: County, setup: Setup
) -> None:
    county.serve(page_status=503)
    await setup()
    assert value(hass, GAS) == 0.76
    assert state(hass, ELECTRIC).state == "unavailable"
    found = issue(hass)
    assert found is not None
    assert found.translation_placeholders is not None
    assert "electric" in found.translation_placeholders["sections"]


async def test_retry_when_everything_is_down_at_first(
    hass: HomeAssistant, county: County, setup: Setup
) -> None:
    county.serve(page_status=503, pdf_status=503)
    entry = await setup()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_outage_keeps_the_last_prices(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = await setup()
    county.serve(page_status=503, pdf_status=503)

    # The prices also survive a restart during the outage.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert value(hass, GAS) == 0.76
    assert value(hass, ELECTRIC) == 0.11
    assert issue(hass) is None

    start = denver(2026, 12, 22, 12, 1)
    for hours in range(6, 100, 6):
        await move_to(hass, freezer, start + timedelta(hours=hours, minutes=hours))
    assert value(hass, GAS) == 0.76
    assert issue(hass) is not None
    assert caplog.text.count("Could not read page") == 1

    # The gas rate ends during the outage.
    await move_to(hass, freezer, denver(2027, 1, 8, 1))
    assert value(hass, GAS) == 0.76
    assert state(hass, GAS).attributes["out_of_date"] is True

    county.serve()
    await move_to(hass, freezer, denver(2027, 1, 8, 9))
    found = issue(hass)
    assert found is None or found.translation_placeholders == {"sections": "gas"}
    assert value(hass, ELECTRIC) == 0.11


async def test_layout_change_loses_one_section(
    hass: HomeAssistant, county: County, setup: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup()
    county.page = county.page.replace("Off-peak (11pm-5pm)", "Cheap hours")
    county.page = county.page.replace("$8.13 per kgal", "$8.20 per kgal")
    county.serve()
    await move_to(hass, freezer, denver(2026, 12, 23, 12, 30))
    assert value(hass, WATER) == 0.0082
    assert value(hass, ELECTRIC) == 0.11


async def test_water_tiers(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(denver(2027, 7, 15, 12))
    await setup(water_usage_entity=USAGE)
    assert value(hass, WATER) == 0.00813
    assert state(hass, WATER).attributes["month_usage_gallons"] is None

    for usage, unit, price, tier in (
        (8999, "gal", 0.00813, 1),
        (9001, "gal", 0.00894, 2),
        (15001, "gal", 0.00984, 3),
        (13, "CCF", 0.00894, 2),
        ("unavailable", "CCF", 0.00894, 2),
        (0, "CCF", 0.00813, 1),
        (21, "CCF", 0.00984, 3),
    ):
        hass.states.async_set(USAGE, str(usage), {"unit_of_measurement": unit})
        await hass.async_block_till_done()
        assert value(hass, WATER) == price
        assert state(hass, WATER).attributes["tier"] == tier

    await move_to(hass, freezer, denver(2027, 10, 1, 0, 0))
    assert value(hass, WATER) == 0.00813
    assert state(hass, WATER).attributes["tier"] is None


async def test_remove(hass: HomeAssistant, county: County, setup: Setup) -> None:
    entry = await setup()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(GAS) is None
