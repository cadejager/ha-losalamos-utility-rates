"""Build dated tariffs from the parsed rates.

The shape follows OpenEI's utility rate format (energyratestructure and friends).
README.md describes it. This module has no Home Assistant dependencies.
"""

from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from .parser import Section

type Tariff = dict[str, Any]
# Rates by the ISO date they took effect.
type History = dict[str, Section]

GALLONS_PER_KGAL = 1000
UTILITY = "Los Alamos County Department of Public Utilities"

# What the county charged before this integration started watching. The page only
# shows current rates, so these come from the county's rate sheet, its ordinances
# and its older pages. Gas rates come from the gas schedule PDF instead.
KNOWN_HISTORY: dict[str, History] = {
    "electric": {
        "2025-07-01": {
            "on_peak": 0.1463,
            "off_peak": 0.1463,
            "peak_start_hour": 17,
            "peak_end_hour": 23,
            "demand_charge": 0.0,
            "service_charge": 17.60,
        },
        "2026-07-01": {
            "on_peak": 0.1970,
            "off_peak": 0.1100,
            "peak_start_hour": 17,
            "peak_end_hour": 23,
            "demand_charge": 1.0,
            "service_charge": 22.50,
        },
    },
    "gas_service": {
        "2023-10-01": {"service_charge": 11.08},
        "2024-10-01": {"service_charge": 13.00},
        "2025-10-01": {"service_charge": 14.25},
        "2026-09-01": {"service_charge": 15.53},
    },
    "water": {
        "2025-10-01": {
            "non_peak": 7.53,
            "tier_prices": [7.53, 8.28, 9.10],
            "tier_limits": [9000, 15000],
            "peak_start_month": 5,
            "peak_end_month": 9,
            "service_charge": 16.69,
        },
        "2026-10-01": {
            "non_peak": 8.13,
            "tier_prices": [8.13, 8.94, 9.84],
            "tier_limits": [9000, 15000],
            "peak_start_month": 5,
            "peak_end_month": 9,
            "service_charge": 18.03,
        },
    },
    "sewer": {
        "2025-07-01": {"customer_charge": 14.03, "monthly_charge": 50.77},
        "2026-07-01": {"customer_charge": 15.01, "monthly_charge": 54.32},
    },
    "taxes": {
        # Confirmed for early 2026, and assumed for the older gas rates.
        "2023-07-01": {"electric": 7.0625, "gas": 7.0625, "water": 5.0, "sewer": 5.0},
        "2026-07-01": {"electric": 7.6875, "gas": 7.6875, "water": 5.0, "sewer": 5.0},
    },
}
COMMODITIES = ("electric", "gas", "water", "sewer")


def full_history(observed: dict[str, History], section: str) -> History:
    """Return a section's rates, oldest first."""
    return dict(sorted((KNOWN_HISTORY[section] | observed.get(section, {})).items()))


def record_rates(
    observed: dict[str, History],
    section: str,
    rates: Section,
    today: date,
    last_read: date | None,
) -> None:
    """Note a change of rates.

    The page doesn't say when its rates took effect, but the county changes them on
    the first of a month. A change in the second half of a month in which the page
    still had the old rates was posted early, for the next month.
    """

    def in_effect() -> Section | None:
        history = full_history(observed, section)
        started = [day for day in history if day <= today.isoformat()]
        return history[max(started)] if started else None

    def forget_from(day: str) -> None:
        observed[section] = {
            start: old
            for start, old in observed.get(section, {}).items()
            if start < day
        }

    # A change posted early that is still on the page is noted again below.
    forget_from((today + timedelta(days=1)).isoformat())
    if in_effect() == rates:
        return
    first = today.replace(day=1)
    if last_read is not None and last_read >= first and today.day > 15:
        first = (first + timedelta(days=31)).replace(day=1)
    # Replacing a change seen this month covers a mistake that the county corrects.
    forget_from(first.isoformat())
    if in_effect() != rates:
        observed[section][first.isoformat()] = rates


def _spans(*histories: dict[str, Any]) -> Iterator[tuple[str, str | None, list[Any]]]:
    """Yield the first day, last day and values of each stretch without a change."""
    spans: list[tuple[str, list[Any]]] = []
    for start in sorted({day for history in histories for day in history}):
        values = []
        for history in histories:
            if known := [day for day in history if day <= start]:
                values.append(history[max(known)])
        if len(values) == len(histories) and (not spans or spans[-1][1] != values):
            spans.append((start, values))
    for index, (start, values) in enumerate(spans):
        end = None
        if index + 1 < len(spans):
            next_start = date.fromisoformat(spans[index + 1][0])
            end = (next_start - timedelta(days=1)).isoformat()
        yield start, end, values


def _schedule(first_hour: int = 0, end_hour: int = 24, months: range = range(1, 13)):
    """Return a month by hour table: 1 in the given hours and months, 0 elsewhere."""
    return [
        [int(month in months and first_hour <= hour < end_hour) for hour in range(24)]
        for month in range(1, 13)
    ]


def _electric(rates: Section) -> Tariff:
    return {
        "name": "Residential electric (6B)",
        "fixedchargefirstmeter": rates["service_charge"],
        "energyratestructure": [
            [{"rate": rates["off_peak"], "unit": "kWh"}],
            [{"rate": rates["on_peak"], "unit": "kWh"}],
        ],
        "schedule": _schedule(rates["peak_start_hour"], rates["peak_end_hour"]),
        "flatdemandstructure": [[{"rate": rates["demand_charge"]}]],
        "flatdemandmonths": [0] * 12,
        "flatdemandunit": "kW",
    }


def _water(rates: Section) -> Tariff:
    def tier(per_kgal: float) -> dict[str, Any]:
        return {"rate": round(per_kgal / GALLONS_PER_KGAL, 7), "unit": "gal"}

    tiers = [tier(price) for price in rates["tier_prices"]]
    for lower, limit in zip(tiers, rates["tier_limits"], strict=False):
        lower["max"] = limit
    months = range(rates["peak_start_month"], rates["peak_end_month"] + 1)
    return {
        "name": "Residential water (8A)",
        "fixedchargefirstmeter": rates["service_charge"],
        "energyratestructure": [[tier(rates["non_peak"])], tiers],
        "schedule": _schedule(months=months),
    }


def _sewer(rates: Section) -> Tariff:
    return {
        "name": "Residential sewer",
        "fixedchargefirstmeter": round(
            rates["customer_charge"] + rates["monthly_charge"], 2
        ),
        "energyratestructure": [[{"rate": 0.0, "unit": "gal"}]],
        "schedule": _schedule(months=range(0)),
    }


def _gas(rate: float, service_charge: float, therms_per_ccf: float) -> Tariff:
    return {
        "name": "Residential natural gas (7A)",
        "fixedchargefirstmeter": service_charge,
        "energyratestructure": [[{"rate": rate, "unit": "therm"}]],
        "schedule": _schedule(months=range(0)),
        "usageconversion": {
            "from": "CCF",
            "to": "therm",
            "factor": round(therms_per_ccf, 7),
        },
    }


def _finish(
    commodity: str, start: str, end: str | None, tax: float, tariff: Tariff
) -> Tariff:
    """Add what every tariff has."""
    schedule = tariff.pop("schedule")
    return {
        "label": f"losalamos-{commodity}-{start}",
        "utility": UTILITY,
        "sector": "Residential",
        "commodity": commodity,
        "currency": "USD",
        "timezone": "America/Denver",
        "startdate": start,
        "enddate": end,
        "fixedchargeunits": "$/month",
        "energyweekdayschedule": schedule,
        "energyweekendschedule": schedule,
        "taxrate": round(tax / 100, 8),
        **tariff,
    }


def _gas_tariffs(
    gas_periods: dict[str, Section],
    service: History,
    tax: dict[str, float],
    elevation_factor: float,
    default_heat_content: float,
) -> Iterator[Tariff]:
    heat_content = default_heat_content
    for _, period in sorted(gas_periods.items()):
        # A month whose heat content isn't out yet uses the one before it.
        heat_content = period["heat_content"] or heat_content
        for start, end, (charge, percent) in _spans(service, tax):
            first = max(start, period["start"])
            last = min(end or period["end"], period["end"])
            if first <= last:
                yield _finish(
                    "gas",
                    first,
                    last,
                    percent,
                    _gas(
                        period["total"],
                        charge["service_charge"],
                        elevation_factor * heat_content,
                    ),
                )


def build_tariffs(
    commodity: str,
    observed: dict[str, History],
    gas_periods: dict[str, Section],
    *,
    include_taxes: bool,
    elevation_factor: float,
    default_heat_content: float,
) -> list[Tariff]:
    """Return a utility's tariffs, oldest first, without overlaps."""
    tax = {
        start: rates[commodity] if include_taxes else 0.0
        for start, rates in full_history(observed, "taxes").items()
    }
    if commodity == "gas":
        service = full_history(observed, "gas_service")
        return list(
            _gas_tariffs(
                gas_periods, service, tax, elevation_factor, default_heat_content
            )
        )
    build = {"electric": _electric, "water": _water, "sewer": _sewer}[commodity]
    return [
        _finish(commodity, start, end, percent, build(rates))
        for start, end, (rates, percent) in _spans(
            full_history(observed, commodity), tax
        )
    ]
