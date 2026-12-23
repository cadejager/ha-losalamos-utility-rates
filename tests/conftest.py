"""Shared fixtures."""

from collections.abc import Awaitable, Callable
from pathlib import Path

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.losalamos_utility_rates.const import (
    DOMAIN,
    GAS_SCHEDULE_URL,
    RATES_URL,
)

FIXTURES = Path(__file__).parent / "fixtures"
PDF_PATH = (
    "/files/sharedassets/public/v/{}/departments/utilities/documents"
    "/regularly-updating-files/dpu-cost-of-gas-sched.pdf"
)

type Setup = Callable[..., Awaitable[MockConfigEntry]]


class County:
    """The county's website."""

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self.mocker = mocker
        self.page = (FIXTURES / "rates_2026_12.html").read_text(encoding="utf-8")
        self.pdf = (FIXTURES / "gas_schedule_2026_12.pdf").read_bytes()
        self.serve()

    def serve(self, *, page_status: int = 200, pdf_status: int = 200) -> None:
        """Serve the current documents."""
        self.mocker.clear_requests()
        self.mocker.get(RATES_URL, text=self.page, status=page_status)
        for version in (30, 39, 40):
            self.mocker.get(
                "https://www.losalamosnm.gov" + PDF_PATH.format(version),
                content=self.pdf,
                status=pdf_status,
            )
        self.mocker.get(GAS_SCHEDULE_URL, content=self.pdf, status=pdf_status)


@pytest.fixture
def county(aioclient_mock: AiohttpClientMocker) -> County:
    return County(aioclient_mock)


@pytest.fixture
def setup(hass: HomeAssistant, enable_custom_integrations: None) -> Setup:
    """Return a function that sets up the integration."""

    async def _setup(**options: object) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Los Alamos Utility Rates",
            options={"location": "los_alamos", "include_taxes": False} | options,
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup
