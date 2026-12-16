"""Publish the Bank of Russia's effective USD/RUB rates for the Android widget."""
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from time import sleep
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

BASE = "https://www.cbr.ru/scripts/"
USD = "R01235"
OUTPUT = Path(__file__).resolve().parents[1] / "apps/usd-rub/cbr-usd.json"


def request_xml(endpoint, **params):
    url = BASE + endpoint + "?" + urlencode(params, safe="/")
    request = Request(url, headers={"Accept": "application/xml", "User-Agent": "Prilovzhukhi-CBR/1.0"})
    with urlopen(request, timeout=25) as response:
        document = ElementTree.fromstring(response.read(524289))
    if document.tag != "ValCurs":
        raise ValueError("Unexpected Bank of Russia document")
    return document


def cbr_date(value):
    return datetime.strptime(value, "%d.%m.%Y").date()


def usd_value(node):
    if node is None or node.findtext("Nominal") != "1":
        raise ValueError("Expected one US dollar")
    value = Decimal(node.findtext("Value", "").replace(",", "."))
    if not value.is_finite() or value <= 0 or value != value.quantize(Decimal("0.0001")):
        raise ValueError("Invalid USD rate")
    return format(value, ".4f")


def checked_daily(day):
    doc = request_xml("XML_daily.asp", date_req=day.strftime("%d/%m/%Y"))
    effective = cbr_date(doc.attrib["Date"])
    usd = doc.find("./Valute[@ID='R01235']")
    if effective > day or usd is None or usd.findtext("CharCode") != "USD":
        raise ValueError("Invalid effective date or currency in daily table")
    return effective, usd_value(usd)


def snapshot(today):
    start = today - timedelta(days=35)
    tomorrow = today + timedelta(days=1)
    history = request_xml("XML_dynamic.asp", date_req1=start.strftime("%d/%m/%Y"),
                          date_req2=tomorrow.strftime("%d/%m/%Y"), VAL_NM_RQ=USD)
    if history.get("ID") != USD:
        raise ValueError("Unexpected series")
    prices = {}
    for row in history.findall("Record"):
        day = cbr_date(row.attrib["Date"])
        if row.get("Id", row.get("ID")) != USD or not start <= day <= tomorrow or day in prices:
            raise ValueError("Invalid USD history")
        prices[day] = usd_value(row)
    if not prices or min(prices) > today - timedelta(days=7):
        raise ValueError("Missing previous USD history")
    effective, value = checked_daily(today)
    if prices.get(effective) != value or max(d for d in prices if d <= today) != effective:
        raise ValueError("The daily table and USD history disagree")
    # Tomorrow is usable at midnight only after the bank publishes a rate effective that day.
    through = today
    if tomorrow in prices:
        if checked_daily(tomorrow) != (tomorrow, prices[tomorrow]):
            raise ValueError("Next effective rate has not been confirmed")
        through = tomorrow
    # Keep one baseline for the weekly comparison plus every later effective rate.
    # This also bounds the work of the interpreter in already-installed widgets.
    baseline = max(d for d in prices if d <= today - timedelta(days=7))
    return {"source": BASE + "XML_daily.asp", "currency": "USD", "through": through.isoformat(),
            "rates": [{"from": d.isoformat(), "value": prices[d]} for d in sorted(prices) if d >= baseline]}


def main():
    for attempt in range(3):
        try:
            result = snapshot(datetime.now(ZoneInfo("Europe/Moscow")).date())
            if OUTPUT.exists():
                existing = json.loads(OUTPUT.read_text(encoding="utf-8"))
                if date.fromisoformat(result["through"]) < date.fromisoformat(existing["through"]):
                    raise ValueError("Refusing to shorten confirmed coverage")
            break
        except (OSError, ValueError, ArithmeticError, KeyError, ElementTree.ParseError):
            if attempt == 2:
                raise
            sleep(3 * (attempt + 1))
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)


if __name__ == "__main__":
    main()
