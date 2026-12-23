"""Tests for the tariffs handed to other integrations."""

from datetime import date, timedelta
from itertools import pairwise
import json
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.losalamos_utility_rates.const import DOMAIN
from custom_components.losalamos_utility_rates.parser import parse_gas_schedule
from custom_components.losalamos_utility_rates.tariff import (
    COMMODITIES,
    KNOWN_HISTORY,
    full_history,
    record_rates,
)

from .conftest import FIXTURES, County, Setup
from .test_init import denver, move_to


async def get_tariffs(hass: HomeAssistant, **data: str) -> list[dict[str, Any]]:
    response = await hass.services.async_call(
        DOMAIN, "get_tariffs", data, blocking=True, return_response=True
    )
    assert response is not None
    # It has to survive the trip to a script or the developer tools.
    return json.loads(json.dumps(response))["tariffs"]


def on(tariffs: list[dict[str, Any]], day: str) -> dict[str, Any]:
    """Return the one tariff for a day."""
    found = [
        tariff
        for tariff in tariffs
        if tariff["startdate"] <= day
        and (tariff["enddate"] is None or day <= tariff["enddate"])
    ]
    assert len(found) == 1, day
    return found[0]


def rates(tariff: dict[str, Any], month: int, hour: int) -> list[dict[str, Any]]:
    period = tariff["energyweekdayschedule"][month - 1][hour]
    return tariff["energyratestructure"][period]


def show(county: County, month: str) -> None:
    county.page = (FIXTURES / f"rates_2026_{month}.html").read_text(encoding="utf-8")
    county.serve()


async def test_rate_changes_across_the_saved_pages(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Follow the county's page from March to November to December 2026."""
    show(county, "03")
    county.serve(pdf_status=404)
    freezer.move_to(denver(2026, 3, 20, 12))
    await setup(include_taxes=True)
    march = on(await get_tariffs(hass, commodity="gas"), "2026-03-20")
    assert march["energyratestructure"] == [[{"rate": 0.52, "unit": "therm"}]]
    assert march["fixedchargefirstmeter"] == 14.25
    assert march["taxrate"] == 0.070625

    show(county, "11")
    county.serve(pdf_status=404)
    await move_to(hass, freezer, denver(2026, 11, 20, 12))
    show(county, "12")
    await move_to(hass, freezer, denver(2026, 12, 9, 12))

    gas = await get_tariffs(hass, commodity="gas")
    # The old rate is still there for usage that arrives late.
    for day, rate, heat_content in (
        ("2026-03-20", 0.52, 1.0083),
        ("2026-11-08", 0.60, 1.0179),
        ("2026-12-07", 0.60, 1.0179),
        ("2026-12-08", 0.76, 1.0069),
        ("2027-01-07", 0.76, 1.0069),
    ):
        tariff = on(gas, day)
        assert rates(tariff, 12, 0) == [{"rate": rate, "unit": "therm"}]
        assert tariff["usageconversion"] == {
            "from": "CCF",
            "to": "therm",
            "factor": pytest.approx(0.78 * heat_content),
        }
    # Nothing is promised past the end of the published month.
    assert max(tariff["enddate"] for tariff in gas) == "2027-01-07"
    assert on(gas, "2026-12-01")["taxrate"] == 0.076875
    assert on(gas, "2026-12-01")["fixedchargefirstmeter"] == 15.53

    # The service charge changed in the middle of a gas month.
    assert on(gas, "2026-08-31")["fixedchargefirstmeter"] == 14.25
    assert on(gas, "2026-09-01")["fixedchargefirstmeter"] == 15.53
    assert rates(on(gas, "2026-08-31"), 8, 0) == rates(on(gas, "2026-09-01"), 9, 0)

    # The pages agree with the dates we have for the other utilities.
    data = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data
    assert not any(data.observed.values())


async def test_electric_and_water(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(denver(2026, 12, 22, 12))
    await setup()
    electric = await get_tariffs(hass, commodity="electric")
    before, after = on(electric, "2026-06-30"), on(electric, "2026-07-01")
    assert {rates(before, 6, hour)[0]["rate"] for hour in range(24)} == {0.1463}
    assert before["fixedchargefirstmeter"] == 17.60
    assert [rates(after, 7, hour)[0]["rate"] for hour in (16, 17, 22, 23)] == [
        0.11,
        0.197,
        0.197,
        0.11,
    ]
    assert after["energyweekendschedule"] == after["energyweekdayschedule"]
    assert after["fixedchargefirstmeter"] == 22.50
    assert after["flatdemandstructure"] == [[{"rate": 1.0}]]
    assert after["enddate"] is None
    # Taxes are left out, as the option says.
    assert after["taxrate"] == 0

    water = await get_tariffs(hass, commodity="water")
    assert rates(on(water, "2026-07-01"), 7, 0) == [
        {"rate": 0.00753, "unit": "gal", "max": 9000},
        {"rate": 0.00828, "unit": "gal", "max": 15000},
        {"rate": 0.0091, "unit": "gal"},
    ]
    assert rates(on(water, "2026-10-01"), 10, 0) == [{"rate": 0.00813, "unit": "gal"}]
    assert on(water, "2026-10-01")["fixedchargefirstmeter"] == 18.03
    # The tax on electricity changed on July 1, which is nothing to do with water.
    assert len(water) == 2


async def test_every_utility(hass: HomeAssistant, county: County, setup: Setup) -> None:
    await setup()
    tariffs = await get_tariffs(hass)
    assert {tariff["commodity"] for tariff in tariffs} == set(COMMODITIES)
    for tariff in tariffs:
        periods = len(tariff["energyratestructure"])
        for day in ("week", "weekend"):
            table = tariff[f"energy{day if day == 'weekend' else 'weekday'}schedule"]
            assert [len(row) for row in table] == [24] * 12
            assert all(period < periods for row in table for period in row)
    for commodity in COMMODITIES:
        dated = [tariff for tariff in tariffs if tariff["commodity"] == commodity]
        for old, new in pairwise(dated):
            assert old["enddate"] < new["startdate"]


async def test_new_rate_is_dated_and_saved(
    hass: HomeAssistant,
    county: County,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(denver(2027, 9, 28, 12))
    entry = await setup()
    county.page = county.page.replace("$8.13 per kgal", "$8.78 per kgal")
    county.serve()
    # Posted two days early, for October.
    await move_to(hass, freezer, denver(2027, 9, 29, 12, 30))
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    water = await get_tariffs(hass, commodity="water")
    assert rates(on(water, "2027-09-30"), 1, 0)[0]["rate"] == 0.00813
    assert rates(on(water, "2027-10-01"), 1, 0)[0]["rate"] == 0.00878


def test_when_a_change_took_effect() -> None:
    old = KNOWN_HISTORY["gas_service"]["2026-09-01"]
    new = {"service_charge": 16.0}

    def start(today: date, last_read: date | None) -> str:
        observed: dict[str, Any] = {}
        record_rates(observed, "gas_service", old, today, last_read)
        assert not any(observed.values())
        record_rates(observed, "gas_service", new, today, last_read)
        return next(iter(observed["gas_service"]))

    day = date(2027, 9, 3)
    assert start(day, day - timedelta(days=1)) == "2027-09-01"
    assert start(date(2027, 9, 28), date(2027, 9, 27)) == "2027-10-01"
    assert start(date(2027, 12, 28), date(2027, 12, 27)) == "2028-01-01"
    # First read, or not read for a while: it can have changed long ago.
    assert start(date(2027, 9, 28), None) == "2027-09-01"
    assert start(date(2027, 9, 28), date(2027, 7, 1)) == "2027-09-01"


def test_a_corrected_mistake_leaves_no_trace() -> None:
    observed: dict[str, Any] = {}
    old = KNOWN_HISTORY["gas_service"]["2026-09-01"]
    today = date(2027, 9, 3)
    record_rates(observed, "gas_service", {"service_charge": 155.3}, today, today)
    record_rates(observed, "gas_service", old, today + timedelta(days=1), today)
    assert full_history(observed, "gas_service") == KNOWN_HISTORY["gas_service"]

    # The same for one that looked like next month's rate, after staying a while.
    late = date(2027, 9, 20)
    for days in range(3):
        day = late + timedelta(days=days)
        record_rates(observed, "gas_service", {"service_charge": 155.3}, day, day)
        assert list(observed["gas_service"]) == ["2027-10-01"]
    day = late + timedelta(days=3)
    record_rates(observed, "gas_service", old, day, day)
    assert full_history(observed, "gas_service") == KNOWN_HISTORY["gas_service"]


async def test_no_tariffs_until_set_up(
    hass: HomeAssistant, county: County, setup: Setup
) -> None:
    entry = await setup()
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await get_tariffs(hass)


def test_gas_rows_with_the_old_surcharge_are_skipped() -> None:
    periods = parse_gas_schedule(
        "April 2024 7A & 7E 1.0266 $0.27 $0.11 $0.00 $0.38 N/A\n"
        "March 2024 7A & 7E 1.0466 $0.27 $0.11 $0.00 $0.38 N/A\n"
        "February 2024 7A & 7E 1.0464 $0.27 $0.45 -$0.04 $0.68 $1.12\n"
    )
    assert [period["start"] for period in periods] == ["2024-04-08", "2024-03-08"]
