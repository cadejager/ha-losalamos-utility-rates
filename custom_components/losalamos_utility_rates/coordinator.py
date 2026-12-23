"""Fetch the county's rates and keep the last good copy of each."""

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, tzinfo
import logging
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_INCLUDE_TAXES,
    CONF_LOCATION,
    DEFAULT_HEAT_CONTENT,
    DOMAIN,
    ELEVATION_FACTORS,
    GAS_HISTORY,
    GAS_SCHEDULE_URL,
    OUT_OF_DATE_AFTER,
    RATES_URL,
    RETRY_INTERVAL,
    UPDATE_INTERVAL,
)
from .parser import SECTION_NAMES, Section, parse_gas_schedule_pdf, parse_page
from .tariff import History, Tariff, build_tariffs, record_rates

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
ISSUE_OUT_OF_DATE = "rates_out_of_date"
_TIMEOUT = aiohttp.ClientTimeout(total=60)

type RatesConfigEntry = ConfigEntry[RatesCoordinator]


@dataclass
class RatesData:
    """The last good copy of everything read."""

    # Rates by section, except gas, whose rates belong to a period.
    sections: dict[str, Section] = field(default_factory=dict)
    # When each section was last read, as an ISO timestamp.
    confirmed: dict[str, str] = field(default_factory=dict)
    # Gas periods by ISO start date. The next one can be published early.
    gas_periods: dict[str, Section] = field(default_factory=dict)
    # Changes seen in each section, on top of KNOWN_HISTORY.
    observed: dict[str, History] = field(default_factory=dict)

    def gas_period(self, today: date) -> Section | None:
        """Return the period for today, or failing that the latest before it."""
        started = [start for start in self.gas_periods if start <= today.isoformat()]
        return self.gas_periods[max(started)] if started else None

    def gas_is_current(self, today: date) -> bool:
        """Return whether we have the gas rate for today."""
        period = self.gas_period(today)
        return period is not None and period["end"] >= today.isoformat()

    def add_gas_period(self, new: Section) -> None:
        """Add a period, preferring the page but keeping the PDF's heat content."""
        old = self.gas_periods.get(new["start"])
        if old is not None:
            heat_content = new["heat_content"] or old["heat_content"]
            if old["source"] == "page" and new["source"] == "pdf":
                new = old
            new = {**new, "heat_content": heat_content}
        self.gas_periods[new["start"]] = new

    def drop_old_gas_periods(self, today: date) -> None:
        """Forget periods too old to price usage with, but never the latest."""
        cutoff = (today - GAS_HISTORY).isoformat()
        latest = max(self.gas_periods, default=None)
        self.gas_periods = {
            start: period
            for start, period in self.gas_periods.items()
            if period["end"] >= cutoff or start == latest
        }


class RatesCoordinator(DataUpdateCoordinator[RatesData]):
    """Poll the rates page daily."""

    config_entry: RatesConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: RatesConfigEntry, time_zone: tzinfo
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self._time_zone = time_zone
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, DOMAIN)
        self._saved = RatesData()
        self._logged_problems: dict[str, str] = {}

    def now(self) -> datetime:
        """Return the time in Los Alamos."""
        return dt_util.now(self._time_zone)

    def tariffs(self, commodity: str) -> list[Tariff]:
        """Return a utility's tariffs, past and present."""
        options = self.config_entry.options
        return build_tariffs(
            commodity,
            self.data.observed,
            self.data.gas_periods,
            include_taxes=options[CONF_INCLUDE_TAXES],
            elevation_factor=ELEVATION_FACTORS[options[CONF_LOCATION]],
            default_heat_content=DEFAULT_HEAT_CONTENT,
        )

    async def async_load(self) -> None:
        """Load the rates saved before the last restart."""
        if stored := await self._store.async_load():
            self._saved = RatesData(**stored)

    async def _async_fetch(self, url: str) -> aiohttp.ClientResponse:
        response = await async_get_clientsession(self.hass).get(url, timeout=_TIMEOUT)
        response.raise_for_status()
        return response

    async def _async_update_data(self) -> RatesData:
        # Work on a copy, so that entities never see a half finished update.
        data = RatesData(
            dict(self._saved.sections),
            dict(self._saved.confirmed),
            dict(self._saved.gas_periods),
            {name: dict(rates) for name, rates in self._saved.observed.items()},
        )
        today = self.now().date()
        problems, pdf_url = await self._async_read_page(data)

        # The PDF has the heat content, past gas rates, and the current one if the
        # page doesn't.
        if (
            not data.gas_is_current(today)
            or len(data.gas_periods) < 12
            or any(
                period["heat_content"] is None and period["end"] >= today.isoformat()
                for period in data.gas_periods.values()
            )
        ):
            problems |= await self._async_read_gas_schedule(data, pdf_url)
        data.drop_old_gas_periods(today)

        self._log_problems(problems)
        if not data.sections and not data.gas_periods:
            raise UpdateFailed(f"No rates could be read: {problems}")

        current = data.gas_is_current(today)
        self.update_interval = (
            UPDATE_INTERVAL if current and not problems else RETRY_INTERVAL
        )
        self._update_issue(data)
        self._saved = data
        await self._store.async_save(asdict(data))
        return data

    async def _async_read_page(
        self, data: RatesData
    ) -> tuple[dict[str, str], str | None]:
        """Read the rates page into data."""
        try:
            html = await (await self._async_fetch(RATES_URL)).text()
        except (aiohttp.ClientError, TimeoutError, UnicodeDecodeError) as err:
            return {"page": f"{type(err).__name__}: {err}"}, None

        sections, problems, pdf_url = await self.hass.async_add_executor_job(
            parse_page, html, RATES_URL
        )
        if gas := sections.pop("gas", None):
            data.add_gas_period(gas)
        for name, rates in sections.items():
            read = data.confirmed.get(name)
            record_rates(
                data.observed,
                name,
                rates,
                self.now().date(),
                datetime.fromisoformat(read).date() if read else None,
            )
        data.sections |= sections
        data.confirmed |= dict.fromkeys(sections, self.now().isoformat())
        return problems, pdf_url

    async def _async_read_gas_schedule(
        self, data: RatesData, url: str | None
    ) -> dict[str, str]:
        """Read the gas schedule PDF into data."""
        try:
            content = await (await self._async_fetch(url or GAS_SCHEDULE_URL)).read()
            periods = await self.hass.async_add_executor_job(
                parse_gas_schedule_pdf, content
            )
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            return {"gas schedule": f"{type(err).__name__}: {err}"}
        for period in periods:
            data.add_gas_period(period)
        return {}

    def _log_problems(self, problems: dict[str, str]) -> None:
        """Log each problem once, not on every retry."""
        for name, problem in problems.items():
            if self._logged_problems.get(name) != problem:
                _LOGGER.warning("Could not read %s: %s", name, problem)
        for name in self._logged_problems.keys() - problems.keys():
            _LOGGER.info("Reading %s works again", name)
        self._logged_problems = problems

    def _update_issue(self, data: RatesData) -> None:
        """Raise a repair issue while rates are missing or out of date."""
        oldest = self.now() - OUT_OF_DATE_AFTER
        out_of_date = [
            name
            for name in SECTION_NAMES
            if name != "gas"
            and (
                name not in data.confirmed
                or datetime.fromisoformat(data.confirmed[name]) < oldest
            )
        ]
        if not data.gas_is_current(oldest.date()):
            out_of_date.insert(0, "gas")
        if not out_of_date:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_OUT_OF_DATE)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_OUT_OF_DATE,
            is_fixable=False,
            learn_more_url=RATES_URL,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_OUT_OF_DATE,
            translation_placeholders={
                "sections": ", ".join(name.replace("_", " ") for name in out_of_date)
            },
        )

    @callback
    def async_hour_changed(self, _: datetime) -> None:
        """Move to the price for the new hour, day or month."""
        self.async_update_listeners()
        # Look for a new gas rate as soon as the old one ends. After that, the
        # retry interval takes over.
        if (
            not self.data.gas_is_current(self.now().date())
            and self.update_interval == UPDATE_INTERVAL
        ):
            self.config_entry.async_create_background_task(
                self.hass, self.async_request_refresh(), f"{DOMAIN} new gas rate"
            )
