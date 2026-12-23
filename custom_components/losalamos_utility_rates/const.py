"""Constants for the Los Alamos utility rates integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "losalamos_utility_rates"

RATES_URL: Final = (
    "https://www.losalamosnm.gov/Services/Public-Utilities/Rates-and-Fees"
)
# The county's short link, which redirects to the current gas schedule PDF.
GAS_SCHEDULE_URL: Final = "https://ladpu.com/GasRateNow"

# Rates change at local midnight / on local hours, whatever zone HA runs in.
TIME_ZONE: Final = "America/Denver"

UPDATE_INTERVAL: Final = timedelta(days=1)
RETRY_INTERVAL: Final = timedelta(hours=6)
# How long rates may go unconfirmed before a repair issue is raised.
OUT_OF_DATE_AFTER: Final = timedelta(days=3)

CONF_INCLUDE_TAXES: Final = "include_taxes"
CONF_LOCATION: Final = "location"
CONF_WATER_USAGE_ENTITY: Final = "water_usage_entity"

LOCATION_LOS_ALAMOS: Final = "los_alamos"
LOCATION_WHITE_ROCK: Final = "white_rock"
# From the gas schedule PDF: converts metered CCF to CCF at sea level.
ELEVATION_FACTORS: Final = {
    LOCATION_LOS_ALAMOS: 0.78,
    LOCATION_WHITE_ROCK: 0.81,
}
# Therms per sea-level CCF, used only until the PDF has been read once. The
# published monthly values stayed within 1.005-1.029 through 2025 and 2026.
DEFAULT_HEAT_CONTENT: Final = 1.01
# How long to keep gas rates for pricing past usage: 3 years and some room.
GAS_HISTORY: Final = timedelta(days=3 * 366 + 60)
