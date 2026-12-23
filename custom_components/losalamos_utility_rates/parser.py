"""Parse the county's rates page and gas schedule PDF.

This module has no Home Assistant dependencies. Every parsed section is a plain
dict of JSON types, so it can be stored and restored as is.
"""

from collections.abc import Callable
from contextlib import suppress
from datetime import date
from html.parser import HTMLParser
import io
import re
from typing import Any
from urllib.parse import urljoin

type Section = dict[str, Any]

MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)

# An amount such as $0.24, -$0.07 or $-0.07 (the county writes both).
_MONEY = r"([-\u2212\u2013]?\s*\$\s*[-\u2212\u2013]?\s*[\d,]*\.?\d+)"
_DATE = r"(\d{1,2}/\d{1,2}/\d{4})"
_BLOCK_TAGS = {"p", "br", "li", "div", "h4", "h5", "h6", "tr", "table"}


class RateParseError(ValueError):
    """The county's document does not look the way we expect."""


class _PageText(HTMLParser):
    """Split a page into lines of text, grouped by <h2> and <h3> heading."""

    def __init__(self) -> None:
        super().__init__()
        self.sections: dict[tuple[str, str], list[str]] = {}
        self.links: list[str] = []
        self._h2 = ""
        self._h3 = ""
        self._heading: str | None = None
        self._in_row = False
        self._skip = 0
        self._buffer: list[str] = []

    def _flush(self) -> str:
        text = " ".join("".join(self._buffer).split())
        self._buffer = []
        return text

    def _end_line(self) -> None:
        if text := self._flush():
            self.sections.setdefault((self._h2, self._h3), []).append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a" and (href := dict(attrs).get("href")):
            self.links.append(href)
        elif tag in ("h2", "h3"):
            self._end_line()
            self._heading = tag
        elif tag in ("td", "th"):
            self._buffer.append(" | ")
        elif tag == "tr":
            self._end_line()
            self._in_row = True
        elif tag in _BLOCK_TAGS:
            # Cells hold paragraphs of their own; keep each row on one line.
            if self._in_row:
                self._buffer.append(" ")
            else:
                self._end_line()

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("h2", "h3") and self._heading == tag:
            text = self._flush().casefold()
            if tag == "h2":
                self._h2, self._h3 = text, ""
            else:
                self._h3 = text
            self._heading = None
        elif tag in ("tr", "table"):
            self._end_line()
            self._in_row = False
        elif tag in _BLOCK_TAGS and not self._in_row:
            self._end_line()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buffer.append(data)

    def close(self) -> None:
        super().close()
        self._end_line()


def _amount(text: str) -> float:
    value = float(re.sub(r"[^\d.]", "", text))
    return -value if re.search(r"[-\u2212\u2013]", text) else value


def _find(lines: list[str], pattern: str, what: str) -> re.Match[str]:
    """Find the one line matching pattern."""
    matches = [m for line in lines if (m := re.search(pattern, line, re.I))]
    if len(matches) != 1:
        raise RateParseError(f"expected one {what}, found {len(matches)}")
    return matches[0]


def _money(lines: list[str], pattern: str, what: str, low: float, high: float) -> float:
    """Find an amount and check that it is plausible."""
    return _in_range(_amount(_find(lines, pattern + _MONEY, what)[1]), what, low, high)


def _in_range(value: float, what: str, low: float, high: float) -> float:
    if not low <= value <= high:
        raise RateParseError(f"{what} {value} is not between {low} and {high}")
    return value


def _us_date(text: str) -> date:
    month, day, year = (int(part) for part in text.split("/"))
    try:
        return date(year, month, day)
    except ValueError as err:
        raise RateParseError(f"bad date {text}") from err


def _hour(number: str, half: str) -> int:
    return int(number) % 12 + (12 if half.lower() == "p" else 0)


def _month(name: str) -> int:
    for number, month in enumerate(MONTHS, 1):
        if month.startswith(name.casefold()):
            return number
    raise RateParseError(f"unknown month {name}")


def _gas_period(
    start: date,
    end: date,
    *,
    variable: float,
    fixed: float,
    adjustment: float,
    total: float,
    source: str,
    heat_content: float | None = None,
) -> Section:
    """Build a gas period, checking that the parts add up to the total."""
    if not 25 <= (end - start).days <= 35:
        raise RateParseError(f"gas period {start} to {end} is not one month")
    _in_range(total, "gas total", 0.05, 10)
    if abs(variable + fixed + adjustment - total) > 0.015:
        raise RateParseError(
            f"gas parts {variable} + {fixed} + {adjustment} do not add up to {total}"
        )
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "variable_cost_of_gas": variable,
        "fixed_consumption_charge": fixed,
        "prior_month_adjustment": adjustment,
        "total": total,
        "heat_content": heat_content,
        "source": source,
    }


def _parse_gas(lines: list[str]) -> Section:
    total = _find(
        lines,
        rf"total commodity rate\s*=\s*{_MONEY}\s*/\s*therm\s*"
        rf"\(\s*{_DATE}\s*[-\u2013]\s*{_DATE}\s*\)",
        "gas total rate",
    )
    # Left off, a zero adjustment still adds up; anything else does not.
    adjustment = 0.0
    if any("adjustment" in line.casefold() for line in lines):
        adjustment = _money(
            lines, r"adjustment for prior month.*?=\s*", "gas adjustment", -5, 5
        )
    return _gas_period(
        _us_date(total[2]),
        _us_date(total[3]),
        variable=_money(
            lines, r"variable cost of gas\s*=\s*", "variable cost of gas", 0, 10
        ),
        fixed=_money(
            lines, r"fixed consumption charge\s*=\s*", "fixed gas charge", 0, 10
        ),
        adjustment=adjustment,
        total=_amount(total[1]),
        source="page",
    )


def _parse_gas_service(lines: list[str]) -> Section:
    return {
        "service_charge": _money(
            lines, r"small meter.*?=\s*", "gas service charge", 1, 200
        )
    }


def _parse_electric(lines: list[str]) -> Section:
    def row(label: str) -> tuple[re.Match[str], float]:
        found = _find(
            lines,
            rf"\b{label}\s*\((\d+)\s*([ap])\.?m\.?\s*[-\u2013]\s*"
            rf"(\d+)\s*([ap])\.?m\.?\)[\s|]*6B[\s|]*{_MONEY}",
            f"{label} rate",
        )
        return found, _in_range(_amount(found[5]), f"{label} rate", 0.01, 5)

    on_row, on_peak = row("on-peak")
    off_row, off_peak = row("off-peak")
    start, end = _hour(on_row[1], on_row[2]), _hour(on_row[3], on_row[4])
    if (_hour(off_row[3], off_row[4]), _hour(off_row[1], off_row[2])) != (start, end):
        raise RateParseError("on-peak and off-peak hours do not fill the day")
    charges = _find(
        lines,
        rf"^[\s|]*residential[\s|]*6B[\s|]*{_MONEY}[\s|]*{_MONEY}",
        "electric service charge",
    )
    return {
        "on_peak": on_peak,
        "off_peak": off_peak,
        "peak_start_hour": start,
        "peak_end_hour": end,
        "demand_charge": _in_range(_amount(charges[1]), "demand charge", 0, 100),
        "service_charge": _in_range(
            _amount(charges[2]), "electric service charge", 1, 200
        ),
    }


def _parse_water(lines: list[str]) -> Section:
    # Multi-family prices follow the individually metered ones; leave them out.
    for index, line in enumerate(lines):
        if line.casefold().startswith("multi-family"):
            lines = lines[:index]
            break
    per_kgal = _MONEY + r"\s*per kgal"
    non_peak = _find(
        lines, rf"non-peak \((\w+)\s*[-\u2013]\s*(\w+)\)\s*=\s*{per_kgal}", "water rate"
    )
    peak = _find(lines, r"^peak \((\w+)\s*[-\u2013]\s*(\w+)\)", "water peak season")
    first = _find(lines, rf"^<=\s*([\d,]+) gallons:\s*{per_kgal}", "water tier 1")
    second = _find(
        lines,
        rf"^>\s*([\d,]+)\s*[-\u2013]\s*([\d,]+) gallons:\s*{per_kgal}",
        "water tier 2",
    )
    third = _find(lines, rf"^>\s*([\d,]+) gallons:\s*{per_kgal}", "water tier 3")
    limits = [
        int(text.replace(",", ""))
        for text in (first[1], second[1], second[2], third[1])
    ]
    if limits[0] != limits[1] or limits[2] != limits[3] or limits[0] >= limits[2]:
        raise RateParseError(f"water tier limits {limits} do not line up")
    seasons = [_month(name) for name in (*non_peak.groups()[:2], *peak.groups())]
    if (seasons[1] % 12 + 1, seasons[3] % 12 + 1) != (seasons[2], seasons[0]):
        raise RateParseError("water seasons do not fill the year")
    prices = [
        _in_range(_amount(text), "water rate", 0.5, 200)
        for text in (non_peak[3], first[2], second[3], third[2])
    ]
    return {
        "non_peak": prices[0],
        "tier_prices": prices[1:],
        "tier_limits": [limits[0], limits[2]],
        "peak_start_month": seasons[2],
        "peak_end_month": seasons[3],
        "service_charge": _money(
            lines, r"fixed service charge.*=\s*", "water service charge", 1, 200
        ),
    }


def _parse_sewer(lines: list[str]) -> Section:
    for index, line in enumerate(lines):
        if line.casefold().startswith("multi-family"):
            lines = lines[:index]
            break
    return {
        "customer_charge": _money(
            lines, r"^fixed customer charge\s*=\s*", "sewer customer charge", 1, 500
        ),
        "monthly_charge": _money(
            lines, r"^fixed monthly charge\s*=\s*", "sewer monthly charge", 1, 500
        ),
    }


def _parse_taxes(lines: list[str]) -> Section:
    return {
        utility: _in_range(
            float(
                _find(lines, rf"^{utility}\s+([\d.]+)\s*%.*tax", f"{utility} tax")[1]
            ),
            f"{utility} tax",
            0,
            25,
        )
        for utility in ("electric", "gas", "water", "sewer")
    }


_SECTIONS: dict[str, tuple[tuple[str, str], Callable[[list[str]], Section]]] = {
    "gas": (("residential", "natural gas"), _parse_gas),
    "gas_service": (("residential", "natural gas"), _parse_gas_service),
    "electric": (("residential", "electric"), _parse_electric),
    "water": (("residential", "water"), _parse_water),
    "sewer": (("residential", "sewer"), _parse_sewer),
    "taxes": (("additional fees & charges", "taxes"), _parse_taxes),
}
SECTION_NAMES = tuple(_SECTIONS)


def parse_page(
    html: str, base_url: str
) -> tuple[dict[str, Section], dict[str, str], str | None]:
    """Parse the rates page.

    Sections are independent, so a change to one doesn't lose the others.
    Returns the sections read, an error for each section that could not be
    read, and the URL of the gas schedule PDF.
    """
    page = _PageText()
    page.feed(html)
    page.close()

    sections: dict[str, Section] = {}
    errors: dict[str, str] = {}
    for name, (heading, parse) in _SECTIONS.items():
        try:
            if (lines := page.sections.get(heading)) is None:
                raise RateParseError(f"no '{heading[0]} / {heading[1]}' section")
            sections[name] = parse(lines)
        except ValueError as err:
            errors[name] = str(err)

    pdf = next((link for link in page.links if "cost-of-gas-sched" in link), None)
    return sections, errors, urljoin(base_url, pdf) if pdf else None


def parse_gas_schedule(text: str) -> list[Section]:
    """Parse the residential rows (schedule 7A) of the gas schedule's text.

    A row that doesn't add up is left out, so that a typo in an old month
    doesn't cost us the current one.
    """
    periods = []
    for row in re.finditer(
        rf"^({'|'.join(MONTHS)})\s+(\d{{4}})\s+7A\b[^\d$]*(?:7E)?\s+(\d\.\d+)\s+"
        # A fifth amount is the total with a surcharge that ended in February 2024.
        rf"{_MONEY}\s+{_MONEY}\s+{_MONEY}\s+{_MONEY}(?![\d.]|[^\S\n]*\$)",
        text,
        re.I | re.M,
    ):
        month, year = _month(row[1]), int(row[2])
        with suppress(RateParseError):
            periods.append(
                _gas_period(
                    # A month's rate runs from the 8th to the 7th of the next.
                    date(year, month, 8),
                    date(year + month // 12, month % 12 + 1, 7),
                    fixed=_amount(row[4]),
                    variable=_amount(row[5]),
                    adjustment=_amount(row[6]),
                    total=_amount(row[7]),
                    source="pdf",
                    heat_content=_in_range(float(row[3]), "heat content", 0.8, 1.3),
                )
            )
    if not periods:
        raise RateParseError("no residential rates in the gas schedule")
    return periods


def parse_gas_schedule_pdf(content: bytes) -> list[Section]:
    """Parse the gas schedule PDF, which has one page per year, newest first."""
    from pypdf import PdfReader  # noqa: PLC0415 - slow import, run in the executor

    try:
        # Enough for GAS_HISTORY.
        pages = PdfReader(io.BytesIO(content)).pages[:5]
        text = "\n".join(page.extract_text() for page in pages)
    except Exception as err:  # pypdf raises many kinds of error on bad files
        raise RateParseError(f"unreadable gas schedule PDF: {err}") from err
    return parse_gas_schedule(text)
