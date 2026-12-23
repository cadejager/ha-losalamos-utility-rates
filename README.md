# Los Alamos Utility Rates

A Home Assistant integration with the residential rates of the Los Alamos County
Department of Public Utilities (DPU), read daily from the county's
[rates page](https://www.losalamosnm.gov/Services/Public-Utilities/Rates-and-Fees).
Its sensors work as the "entity with current price" in the energy dashboard.

This project is not affiliated with Los Alamos County. Check your bill for what
you actually owe.

## Sensors

| Sensor | Unit | Changes |
| --- | --- | --- |
| Gas price | USD/thm | On the 8th of each month |
| Gas price by volume | USD/CCF | On the 8th of each month |
| Electric price | USD/kWh | At 5 pm and 11 pm (schedule 6B) |
| Water price | USD/gal | With the season, and with usage in summer |
| Sewer charge | USD/month | Rarely; sewer has fixed charges only |

The attributes hold the published parts of each price, such as the variable cost of
gas, the tier prices and the monthly service charge. Attributes are before tax.

## Install

1. In HACS, open the menu, choose **Custom repositories**, and add
   `https://github.com/cadejager/ha-losalamos-utility-rates` as an **Integration**.
2. Download **Los Alamos Utility Rates** and restart Home Assistant (2026.10 or later).
3. Go to **Settings > Devices & services > Add integration** and pick
   **Los Alamos Utility Rates**.

| Setting | Meaning |
| --- | --- |
| Location | Los Alamos or White Rock. Sets the elevation factor for gas by volume. |
| Include taxes | Adds the gross receipts tax listed on the page. On by default. |
| Water used this month | Optional. Picks the summer water tier; see below. |

## Energy dashboard

Under **Settings > Dashboards > Energy**, edit a source and choose
**Use an entity with current price**.

- **Gas:** pick the sensor that matches your meter's unit. For therms (or any other
  unit of energy) use **Gas price**. For CCF, ft³ or m³ use **Gas price by volume**.
  Home Assistant can't convert between energy and volume, and records no cost if
  they are mixed.
- **Electricity:** use **Electric price**.
- **Water:** use **Water price**.

The dashboard multiplies each increase of the meter by the price at that moment, so:

- **The meter has to be a live sensor.** Usage that arrives hours late is charged at
  the price when it arrives, which is wrong for time-of-use electricity.
- **Long-term statistics without a sensor can't use a price entity.** Home Assistant
  doesn't allow it. This includes the usage statistics of the Sensus Analytics
  integration, which need a cost statistic instead.
- **Monthly service charges and the electric demand charge are not included.** The
  dashboard has no place for them. They are in the attributes.

### Water tiers

From May to September the price depends on how much water you have used that month.
The sensor gives the price of the *next* gallon, which is what the dashboard needs.

To follow the tiers, create a **Utility meter** helper on your water meter with a
monthly reset cycle, offset to your meter reading day if you know it. Then select it
as **Water used this month**. Don't select the meter itself: its running total would
always be in the top tier. Without a sensor, the first tier is used.

A reading that crosses a tier limit is charged entirely at one of the two prices, so
expect a small difference in those months.

### Gas by volume

DPU bills therms: CCF × elevation factor × heat content. The factor is 0.78 in Los
Alamos and 0.81 in White Rock. The heat content changes monthly and comes from DPU's
gas schedule PDF.

## When the county's page can't be read

- Each utility is read separately, so a change to one table doesn't affect the others.
- Values that are implausible or don't add up are rejected.
- Gas falls back to the gas schedule PDF.
- Otherwise the last known price stays in use, also after a restart, and the page is
  tried again every 6 hours.
- Home Assistant shows a repair issue if a rate can't be read at first, or hasn't been
  confirmed for 3 days.

## Development

```bash
uv venv --python 3.14
uv pip install -r requirements_test.txt
uv pip install -r requirements_test.txt -c .venv/lib/python3.14/site-packages/homeassistant/package_constraints.txt
uv run --no-project pytest
```

## License

[GNU Affero General Public License v3.0](LICENSE)
