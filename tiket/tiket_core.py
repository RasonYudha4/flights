"""
tiket/tiket_core.py — Tiket.com-specific search + parsing logic.

Network-interception approach: drive a real browser to the search page,
listen for the site's own internal API responses, parse them directly.
No cookie/token forging — see project README for the full rationale.

Confirmed response schema (validated against a real captured payload):
    data.searchList.departureFlights  -> list of flight card objects
    data.airlines                     -> {code: {displayName, ...}} lookup
    data.multiCurrency.currency       -> currency for all prices in payload

NOTE: only covers ONE-WAY (departureFlights). Round-trip would need a
`returnFlights`-equivalent key, unconfirmed since we track one-way only
(config.RETURN_TRIP = False).
"""

import logging
import random
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from playwright.async_api import async_playwright, Response, BrowserContext

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))  # allow importing root config.py
import config

SITE = "tiket"
log = logging.getLogger(f"{SITE}_core")

STREAMING_URL_FRAGMENT = "tix-flight-search/v4/search/streaming"
SEARCH_INIT_FRAGMENT = "tix-flight-search"


def build_search_url(origin_code: str, destination_code: str,
                      origin_label: str, destination_label: str,
                      departure_date: date, return_date, adults: int, cabin_class: str) -> str:
    params = {
        "d": origin_code,
        "a": destination_code,
        "date": departure_date.isoformat(),
        "adult": adults,
        "child": 0,
        "infant": 0,
        "class": cabin_class,
        "dType": "CITY",
        "aType": "CITY",
        "dLabel": origin_label,
        "aLabel": destination_label,
        "type": "round" if return_date else "depart",
    }
    if return_date:
        params["ret_date"] = return_date.isoformat()
    return f"https://www.tiket.com/id-id/flights/search?{urlencode(params)}"


def _dig(d: dict, path: list[str]):
    cur = d
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


def _resolve_airline_names(airline_codes, airlines_dict: dict):
    if not airline_codes:
        return None
    names = []
    for code in airline_codes:
        entry = airlines_dict.get(code)
        names.append(entry["displayName"] if entry else code)
    return " + ".join(names)


def parse_flight_payload(raw_json: dict) -> list[dict]:
    records = []
    if not isinstance(raw_json, dict):
        return records

    data = raw_json.get("data")
    if not isinstance(data, dict):
        return records

    airlines_dict = data.get("airlines", {}) or {}
    currency = _dig(data, ["multiCurrency", "currency"]) or "IDR"
    departure_flights = _dig(data, ["searchList", "departureFlights"]) or []

    for item in departure_flights:
        try:
            filter_props = item.get("filterProperties", {}) or {}
            tracker_props = item.get("trackerProperties", {}) or {}
            card = item.get("card", {}) or {}
            departure = card.get("departure", {}) or {}
            arrival = card.get("arrival", {}) or {}

            records.append({
                "flight_id": item.get("flightId") or item.get("flightIdGeneral"),
                "airline": _resolve_airline_names(filter_props.get("airlines"), airlines_dict),
                "airline_codes": filter_props.get("airlines"),
                "origin": departure.get("airportCode"),
                "origin_city": departure.get("city"),
                "destination": arrival.get("airportCode"),
                "destination_city": arrival.get("city"),
                "departure_date": departure.get("date"),
                "departure_time": departure.get("time"),
                "arrival_date": arrival.get("date"),
                "arrival_time": arrival.get("time"),
                "duration_minutes": item.get("totalTravelTimeInMinutes"),
                "stops": card.get("totalTransit"),
                "transit_airports": filter_props.get("transitAirports"),
                "price": tracker_props.get("price") or filter_props.get("price"),
                "price_before_discount": tracker_props.get("priceBeforeDiscount"),
                "currency": currency,
                "facilities": card.get("facilities"),
                "is_round_trip": item.get("roundTrip"),
                "raw": item,
            })
        except Exception as e:
            log.warning(f"Failed to parse one flight item: {e}")

    if not departure_flights:
        log.warning("No entries at data.searchList.departureFlights — check raw payload.")

    return records


async def run_single_search(context: BrowserContext, origin_code: str, destination_code: str,
                             origin_label: str, destination_label: str,
                             departure_date: date, return_date,
                             adults: int, cabin_class: str) -> tuple[list[dict], list[dict]]:
    url = build_search_url(origin_code, destination_code, origin_label,
                            destination_label, departure_date, return_date,
                            adults, cabin_class)

    captured_payloads: list[dict] = []
    page = await context.new_page()

    async def on_response(response: Response):
        if STREAMING_URL_FRAGMENT in response.url or (
            SEARCH_INIT_FRAGMENT in response.url and response.request.method == "POST"
        ):
            try:
                body = await response.json()
                captured_payloads.append({"url": response.url, "body": body})
            except Exception:
                pass

    page.on("response", on_response)

    try:
        log.info(f"Searching {origin_code}->{destination_code} on {departure_date}")
        await page.goto(url, timeout=config.NAV_TIMEOUT_MS, wait_until="domcontentloaded")
        await page.wait_for_timeout(config.POST_LOAD_WAIT_MS)
        try:
            await page.mouse.wheel(0, random.randint(300, 900))
            await page.wait_for_timeout(random.randint(1000, 2500))
        except Exception:
            pass
    finally:
        await page.close()

    flights = []
    for payload in captured_payloads:
        flights.extend(parse_flight_payload(payload["body"]))

    return flights, captured_payloads


async def open_browser_context():
    pw = await async_playwright().start()
    profile_dir = config.browser_profile_dir(SITE)
    profile_dir.mkdir(parents=True, exist_ok=True)
    context = await pw.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir),
        headless=config.is_headless(SITE),
        user_agent=config.USER_AGENT,
        viewport=config.VIEWPORT,
        locale=config.LOCALE,
        timezone_id=config.TIMEZONE_ID,
        args=["--disable-blink-features=AutomationControlled"],
    )
    return pw, context