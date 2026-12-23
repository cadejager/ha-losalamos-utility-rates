"""Tests for the parser, on real copies of the county's documents."""

from pathlib import Path

import pytest

from custom_components.losalamos_utility_rates.parser import (
    RateParseError,
    parse_gas_schedule,
    parse_gas_schedule_pdf,
    parse_page,
)

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.losalamosnm.gov/Services/Public-Utilities/Rates-and-Fees"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def december() -> str:
    return load("rates_2026_12.html")


def test_december_page(december: str) -> None:
    sections, errors, pdf = parse_page(december, URL)
    assert errors == {}
    assert sections["gas"] == {
        "start": "2026-12-08",
        "end": "2027-01-07",
        "variable_cost_of_gas": 0.24,
        "fixed_consumption_charge": 0.48,
        "prior_month_adjustment": 0.04,
        "total": 0.76,
        "heat_content": None,
        "source": "page",
    }
    assert sections["gas_service"] == {"service_charge": 15.53}
    assert sections["electric"] == {
        "on_peak": 0.197,
        "off_peak": 0.11,
        "peak_start_hour": 17,
        "peak_end_hour": 23,
        "demand_charge": 1.0,
        "service_charge": 22.5,
    }
    assert sections["water"] == {
        "non_peak": 8.13,
        "tier_prices": [8.13, 8.94, 9.84],
        "tier_limits": [9000, 15000],
        "peak_start_month": 5,
        "peak_end_month": 9,
        "service_charge": 18.03,
    }
    assert sections["sewer"] == {"customer_charge": 15.01, "monthly_charge": 54.32}
    assert sections["taxes"] == {
        "electric": 7.6875,
        "gas": 7.6875,
        "water": 5.0,
        "sewer": 5.0,
    }
    assert pdf is not None
    assert pdf.startswith("https://www.losalamosnm.gov/files/")
    assert pdf.endswith("dpu-cost-of-gas-sched.pdf")


def test_november_page_has_a_negative_adjustment() -> None:
    sections, errors, _ = parse_page(load("rates_2026_11.html"), URL)
    assert errors == {}
    assert sections["gas"]["prior_month_adjustment"] == -0.07
    assert sections["gas"]["total"] == 0.60


def test_page_before_time_of_use_loses_only_electric() -> None:
    sections, errors, _ = parse_page(load("rates_2026_03.html"), URL)
    assert set(errors) == {"electric"}
    assert sections["gas"]["total"] == 0.52
    assert sections["taxes"]["gas"] == 7.0625


def test_unrelated_page() -> None:
    sections, errors, pdf = parse_page("<h1>Temporarily offline</h1>", URL)
    assert sections == {}
    assert len(errors) == 6
    assert pdf is None


@pytest.mark.parametrize(
    ("old", "new", "section"),
    [
        # A total that was not updated along with its parts.
        ("Variable cost of gas = $0.24", "Variable cost of gas = $0.42", "gas"),
        ("(12/8/2026 - 1/7/2027)", "", "gas"),
        ("(12/8/2026 - 1/7/2027)", "(12/8/2026 - 13/7/2027)", "gas"),
        ("$0.1970", "$19.70", "electric"),
        ("On-peak (5pm-11pm)", "On-peak (5pm-10pm)", "electric"),
        ("On-peak (5pm-11pm)", "On-peak (5:30pm-11pm)", "electric"),
        ("$8.94 per kgal", "$894 per kgal", "water"),
        ("&gt;15,000 Gallons", "&gt;12,000 Gallons", "water"),
        ("Peak (May-Sep)", "Peak (Jun-Sep)", "water"),
    ],
)
def test_bad_values_are_rejected(
    december: str, old: str, new: str, section: str
) -> None:
    assert old in december
    _, errors, _ = parse_page(december.replace(old, new), URL)
    assert set(errors) == {section}


def test_missing_adjustment_counts_as_zero(december: str) -> None:
    html = december.replace("3) Adjustment for Prior Month Estimate = $0.04", "")
    assert "gas" in parse_page(html, URL)[1]
    html = html.replace("= $0.76/therm", "= $0.72/therm")
    assert parse_page(html, URL)[0]["gas"]["total"] == 0.72


def test_gas_schedule_pdf() -> None:
    periods = parse_gas_schedule_pdf(
        (FIXTURES / "gas_schedule_2026_12.pdf").read_bytes()
    )
    assert len(periods) == 12
    assert periods[0] == {
        "start": "2026-12-08",
        "end": "2027-01-07",
        "variable_cost_of_gas": 0.24,
        "fixed_consumption_charge": 0.48,
        "prior_month_adjustment": 0.04,
        "total": 0.76,
        "heat_content": 1.0069,
        "source": "pdf",
    }
    assert periods[1]["prior_month_adjustment"] == -0.07
    assert periods[-1]["start"] == "2026-01-08"


def test_gas_schedule_skips_rows_that_do_not_add_up() -> None:
    periods = parse_gas_schedule(
        "January 2027 7A & 7E 1.0070 $0.48 $0.30 -$0.02 $0.76\n"
        "December 2026 7A & 7E 1.0069 $0.48 $0.24 $0.04 $7.60\n"
    )
    assert [period["start"] for period in periods] == ["2027-01-08"]
    assert periods[0]["end"] == "2027-02-07"


def test_bad_gas_schedule() -> None:
    with pytest.raises(RateParseError):
        parse_gas_schedule_pdf(b"not a pdf")
    with pytest.raises(RateParseError):
        parse_gas_schedule("nothing here")
