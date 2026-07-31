"""
agoda/agoda_core.py — Agoda-specific search + parsing logic.

Bot mitigation: Forter (fraud-detection platform, `forterToken` cookie) —
a different vendor than Tiket (Cloudflare) or Traveloka (DataDome). Forter
is more behavior/session-based than pure browser-fingerprint detection, so
it MAY be less sensitive to headless-specific tells than DataDome was —
but this is a hypothesis to test, not an assumption to build on. Following
the same lesson from Traveloka: validate headed first, only move to
headless once a working baseline is confirmed.

The captured request body's `"polling": {"count": 1}` field strongly
suggests a polling pattern similar to Tiket (first call count=1, later
calls increment) — meaning a single page load likely fires this endpoint
multiple times as results stream in. Our listener captures every matching
response, same approach as Tiket, so this should be handled naturally.

Response schema is UNKNOWN — same situation Tiket and Traveloka started
in. parse_flight_payload() is a placeholder until a real captured response
is available to calibrate against.
"""

import logging
import random
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from playwright.async_api import async_playwright, Response, BrowserContext

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))
import config

SITE = "agoda"
log = logging.getLogger(f"{SITE}_core")

# Matches the captured endpoint path regardless of exact host/query variations.
SEARCH_API_FRAGMENT = "flights-bff/search/v1/flights"


def build_search_url(origin_code: str, destination_code: str,
                      departure_date: date, return_date) -> str:
    """
    Builds the human-facing search URL, matching the pattern seen in your
    captured curl's `referer` header:
        .../flights/results?departureFrom=CGK&arrivalTo=DPS&departDate=2026-07-19
        &searchType=1&cabinType=Economy&adults=1&sort=8

    `cid` (client/affiliate id) and `departureFromType`/`arrivalToType` were
    present in the captured URL but appear to be tracking/type metadata
    rather than required search inputs — omitted here since we don't have
    an affiliate id to use legitimately, and `searchType=1` alone may be
    sufficient. UNCONFIRMED — if validate_routes.py shows no results or a
    redirect, this is the first thing to check against a real manual search.

    One-way vs round-trip: the captured example didn't include a return
    date param, so this one-way construction should already match Agoda's
    real one-way URL shape (unlike Traveloka, which needed a guessed
    separate path name).
    """
    params = {
        "departureFrom": origin_code,
        "departureFromType": "1",
        "arrivalTo": destination_code,
        "arrivalToType": "1",
        "departDate": departure_date.isoformat(),
        "searchType": "1",
        "cabinType": "Economy",
        "adults": "1",
        "sort": "8",
    }
    if return_date:
        params["returnDate"] = return_date.isoformat()
        params["searchType"] = "2"  # guessed: round-trip search type, UNCONFIRMED

    return f"https://www.agoda.com/flights/results?{urlencode(params)}"


def _dig(d: dict, path: list[str]):
    cur = d
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


def parse_flight_payload(raw_json: dict) -> list[dict]:
    """
    Normalize an Agoda flights-bff response into flat flight records.

    Confirmed real schema (validated against a real captured payload):
        data.polling.completed          -> bool, false means more results still streaming
        data.response.content.items[]   -> list of itinerary/flight card objects
        item.slice.segments[]           -> per-leg detail (multi-entry for connections)
        item.slice.airline               -> primary/display airline for the itinerary
        item.slice.allAirlines[]         -> full airline list (multi-carrier itineraries)
        item.analyticsContext.itinerary_price -> price as a clean float (PREFERRED over
                                                   the formatted string in price.priceAfterDiscount.amount,
                                                   which uses Indonesian dot-thousands-separators
                                                   e.g. "1.664.727" and would need locale-aware parsing)

    NOTE: the sample response used to build this only contained DIRECT
    (single-segment) flights. Multi-segment/connecting itineraries are
    handled defensively (join airlines; times come from first/last
    segment) but this is UNTESTED against a real connecting-flight
    example. If a route consistently returns 0 flights parsed despite
    API_RESPONDED in the validator, a multi-segment itinerary is the
    first thing to check in that route's raw output.
    """
    records = []
    if not isinstance(raw_json, dict):
        return records

    data = raw_json.get("data")
    if not isinstance(data, dict):
        return records

    items = _dig(data, ["response", "content", "items"]) or []

    for item in items:
        try:
            slice_ = item.get("slice", {}) or {}
            segments = slice_.get("segments", []) or []
            analytics = item.get("analyticsContext", {}) or {}
            price_block = item.get("price", {}) or {}

            if not segments:
                continue

            first_seg = segments[0]
            last_seg = segments[-1]

            departure = first_seg.get("departure", {}) or {}
            arrival = last_seg.get("arrival", {}) or {}

            all_airlines = slice_.get("allAirlines", []) or []
            airline_codes = [a.get("code") for a in all_airlines if a.get("code")]
            airline_names = [a.get("name") for a in all_airlines if a.get("name")]

            # Price: prefer the clean float from analyticsContext; fall back
            # to parsing the formatted string (Indonesian dot-separators)
            # only if analytics is somehow missing.
            price = analytics.get("itinerary_price")
            if price is None:
                raw_amount = _dig(price_block, ["priceAfterDiscount", "amount"])
                if raw_amount:
                    try:
                        price = float(raw_amount.replace(".", ""))
                    except (ValueError, AttributeError):
                        price = None

            price_before_discount = analytics.get("flights_crossout_amount")
            if price_before_discount is None:
                raw_before = _dig(price_block, ["priceBeforeDiscount", "amount"])
                if raw_before:
                    try:
                        price_before_discount = float(raw_before.replace(".", ""))
                    except (ValueError, AttributeError):
                        price_before_discount = None

            records.append({
                "flight_id": item.get("bundleRefId") or _dig(item, ["itineraryInfo", "itineraryId"]),
                "airline": " + ".join(airline_names) if airline_names else _dig(slice_, ["airline", "name"]),
                "airline_codes": airline_codes,
                "origin": _dig(departure, ["airport", "code"]),
                "origin_city": _dig(departure, ["airport", "city"]),
                "destination": _dig(arrival, ["airport", "code"]),
                "destination_city": _dig(arrival, ["airport", "city"]),
                "departure_date": departure.get("rawDate", "").split("T")[0] if departure.get("rawDate") else None,
                "departure_time": departure.get("time"),
                "arrival_date": arrival.get("rawDate", "").split("T")[0] if arrival.get("rawDate") else None,
                "arrival_time": arrival.get("time"),
                "duration_minutes": None,  # not directly provided as int; slice.duration is a
                                            # formatted string like "2j 10m" (Indonesian h/m) —
                                            # left as None rather than parsing a string that could
                                            # vary in format; flag if this matters for your analysis.
                "duration_display": slice_.get("duration"),
                "stops": len(segments) - 1,
                "transit_airports": [
                    seg.get("arrival", {}).get("airport", {}).get("code")
                    for seg in segments[:-1]
                ] if len(segments) > 1 else [],
                "flight_number": first_seg.get("flightNumber"),
                "price": price,
                "price_before_discount": price_before_discount,
                "currency": "IDR",  # confirmed via currencySymbol "Rp" in every sample entry
                "is_round_trip": None,  # not observable from one-way sample; see build_search_url note
                "raw": item,
            })
        except Exception as e:
            log.warning(f"Failed to parse one flight item: {e}")

    if not items:
        log.warning("No entries at data.response.content.items — check raw payload.")

    polling = data.get("polling", {}) or {}
    if polling.get("completed") is False:
        log.info(f"Agoda polling not yet completed (count={polling.get('count')}) — "
                  f"more results may still be streaming in a subsequent response.")

    return records


async def run_single_search(context: BrowserContext, origin_code: str, destination_code: str,
                             origin_label: str, destination_label: str,
                             departure_date: date, return_date,
                             adults: int, cabin_class: str) -> tuple[list[dict], list[dict]]:
    url = build_search_url(origin_code, destination_code, departure_date, return_date)

    captured_payloads: list[dict] = []
    page = await context.new_page()

    async def on_response(response: Response):
        if SEARCH_API_FRAGMENT in response.url:
            try:
                body = await response.json()
                captured_payloads.append({"url": response.url, "body": body})
            except Exception:
                pass

    page.on("response", on_response)

    # Same active-wait lesson learned from Traveloka: don't rely on a fixed
    # sleep, actively wait for the matching response (or the polling
    # sequence's first response, which is likely enough to inspect schema
    # from even before searchCompleted-equivalent is true).
    search_timeout_ms = getattr(config, "AGODA_SEARCH_RESPONSE_TIMEOUT_MS", 25_000)

    try:
        log.info(f"Searching {origin_code}->{destination_code} on {departure_date} (url: {url})")
        await page.goto(url, timeout=config.NAV_TIMEOUT_MS, wait_until="domcontentloaded")

        try:
            await page.wait_for_event(
                "response",
                predicate=lambda r: SEARCH_API_FRAGMENT in r.url,
                timeout=search_timeout_ms,
            )
            # Small settle window in case this is a polling pattern and
            # more responses follow shortly after the first.
            await page.wait_for_timeout(3000)
        except Exception:
            log.warning(
                f"[{origin_code}->{destination_code}] No matching API response "
                f"within {search_timeout_ms}ms. Captured so far: "
                f"{len(captured_payloads)} payload(s)."
            )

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
    """
    Starting headed (config.HEADLESS_BY_SITE['agoda'] should be False for
    initial Agoda validation, per plan) to establish a working baseline before testing
    whether headless survives Forter's detection. Hardening args are
    included from the start regardless — no reason to omit them even in
    headed mode, and they'll already be in place when testing headless later.
    """
    pw = await async_playwright().start()
    profile_dir = config.browser_profile_dir(SITE)
    profile_dir.mkdir(parents=True, exist_ok=True)

    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--disable-infobars",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
    ]

    context = await pw.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir),
        headless=config.is_headless(SITE),
        channel="chromium",
        user_agent=config.USER_AGENT,
        viewport=config.VIEWPORT,
        locale=config.LOCALE,
        timezone_id=config.TIMEZONE_ID,
        args=launch_args,
    )

    await context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        Object.defineProperty(navigator, 'plugins', {
            get: () => [1, 2, 3, 4, 5].map(() => ({ name: 'Chrome PDF Plugin' }))
        });
        Object.defineProperty(navigator, 'languages', { get: () => ['id-ID', 'id', 'en-US', 'en'] });
        window.chrome = window.chrome || { runtime: {} };
        const originalQuery = window.navigator.permissions.query;
        window.navigator.permissions.query = (parameters) => (
            parameters.name === 'notifications'
                ? Promise.resolve({ state: Notification.permission })
                : originalQuery(parameters)
        );
    """)

    return pw, context