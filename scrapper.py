"""
Tiket.com flight scraper — Playwright, network-interception approach.

HOW THIS WORKS (and why):
--------------------------------------------------------------------------
Tiket's flight results are loaded by the PAGE's own JavaScript, which:
  1. Calls an internal "search" endpoint to kick off the query.
  2. Polls/streams results from `.../tix-flight-search/v4/search/streaming`
     using short-lived, per-session, pre-encrypted request tokens that only
     the page's own JS can generate correctly.

Because those tokens are opaque and session-bound, we do NOT try to forge
or replay them. Instead we let a real (headless) browser load the actual
search page — which naturally generates valid cookies/tokens/tls fingerprint
— and we simply *listen* to the responses the page's own JS receives.
This is far more durable: it keeps working even when Tiket rotates their
token scheme, and it never trips "replayed stale session" bot signals.
--------------------------------------------------------------------------
"""

import asyncio
import json
import logging
import random
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from playwright.async_api import async_playwright, Response

import config
from config import SearchParams

# Ensure required directories exist BEFORE logging (and anything else) tries
# to write into them. This must happen first, or FileHandler below throws
# FileNotFoundError on a fresh checkout / new machine.
Path(config.LOG_DIR).mkdir(parents=True, exist_ok=True)
Path(config.OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
Path(config.USER_DATA_DIR).mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(Path(config.LOG_DIR) / "scraper.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("tiket_scraper")

STREAMING_URL_FRAGMENT = "tix-flight-search/v4/search/streaming"
SEARCH_INIT_FRAGMENT = "tix-flight-search"  # broad match to catch related calls too


def build_search_url(p: SearchParams) -> str:
    """Build the human-facing search URL — this is what we navigate to.
    Tiket's frontend reads these query params and drives its own API calls,
    so adjusting dates/routes here is safe and fully supported by the site
    itself (unlike editing the raw API payload)."""
    params = {
        "d": p.origin_code,
        "a": p.destination_code,
        "date": p.departure_date.isoformat(),
        "adult": p.adults,
        "child": p.children,
        "infant": p.infants,
        "class": p.cabin_class,
        "dType": "CITY",
        "aType": "CITY",
        "dLabel": p.origin_label,
        "aLabel": p.destination_label,
        "type": "round" if p.return_date else "depart",
    }
    if p.return_date:
        params["ret_date"] = p.return_date.isoformat()

    return f"https://www.tiket.com/id-id/flights/search?{urlencode(params)}"


def parse_flight_payload(raw_json: dict) -> list[dict]:
    """
    Normalize a streaming-response JSON blob into flat flight records.

    NOTE: Tiket's exact response schema was not directly observable from
    the captured curl alone (the *request* body was opaque tokens; we only
    know the *response* will contain fare/flight objects once decoded live).
    This parser is written defensively: it walks the likely nesting paths
    and falls back to dumping unrecognized structures to the raw log,
    so you can inspect real output on the first live run and I can help
    you adjust the field paths in five minutes rather than guessing blind.
    """
    records = []
    candidates = []

    if isinstance(raw_json, dict):
        for key in ("data", "result", "results", "flights", "items"):
            if key in raw_json and isinstance(raw_json[key], list):
                candidates = raw_json[key]
                break
        if not candidates and "data" in raw_json and isinstance(raw_json["data"], dict):
            inner = raw_json["data"]
            for key in ("flights", "items", "results"):
                if key in inner and isinstance(inner[key], list):
                    candidates = inner[key]
                    break

    for item in candidates:
        try:
            record = {
                "airline": _dig(item, ["airline", "name"]) or _dig(item, ["carrier", "name"]),
                "flight_number": _dig(item, ["flightNumber"]) or _dig(item, ["flight_number"]),
                "origin": _dig(item, ["origin", "code"]) or _dig(item, ["departureAirport"]),
                "destination": _dig(item, ["destination", "code"]) or _dig(item, ["arrivalAirport"]),
                "departure_time": _dig(item, ["departureTime"]) or _dig(item, ["departure_time"]),
                "arrival_time": _dig(item, ["arrivalTime"]) or _dig(item, ["arrival_time"]),
                "duration_minutes": _dig(item, ["duration"]),
                "stops": _dig(item, ["stops"]) or _dig(item, ["transitCount"]),
                "price": _dig(item, ["price", "amount"]) or _dig(item, ["fare", "amount"]),
                "currency": _dig(item, ["price", "currency"]) or "IDR",
                "cabin_class": _dig(item, ["cabinClass"]),
                "raw": item,  # keep raw for safety until schema is confirmed live
            }
            records.append(record)
        except Exception as e:
            log.warning(f"Failed to parse one flight item: {e}")

    if not candidates:
        log.warning(
            "Could not find a recognizable flight list in this response. "
            "Full raw payload has been saved for manual inspection."
        )

    return records


def _dig(d: dict, path: list[str]):
    cur = d
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


async def scrape_tiket(params: SearchParams) -> dict:
    url = build_search_url(params)
    log.info(f"Starting search: {params.origin_code} -> {params.destination_code} "
             f"on {params.departure_date} (return {params.return_date})")
    log.info(f"Navigating to: {url}")

    captured_payloads: list[dict] = []
    all_flights: list[dict] = []

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=config.USER_DATA_DIR,
            headless=config.HEADLESS,
            user_agent=config.USER_AGENT,
            viewport=config.VIEWPORT,
            locale=config.LOCALE,
            timezone_id=config.TIMEZONE_ID,
            args=[
                "--disable-blink-features=AutomationControlled",
            ],
        )

        page = await context.new_page()

        async def on_response(response: Response):
            if STREAMING_URL_FRAGMENT in response.url or (
                SEARCH_INIT_FRAGMENT in response.url and response.request.method == "POST"
            ):
                try:
                    body = await response.json()
                    captured_payloads.append({"url": response.url, "body": body})
                    log.info(f"Captured API response from: {response.url}")
                except Exception:
                    pass

        page.on("response", on_response)

        try:
            await page.goto(url, timeout=config.NAV_TIMEOUT_MS, wait_until="domcontentloaded")
        except Exception as e:
            log.error(f"Navigation failed: {e}")
            await context.close()
            raise

        await page.wait_for_timeout(config.POST_LOAD_WAIT_MS)

        # Small human-like scroll, sometimes triggers lazy-loaded results
        # and also isn't a "bot standing still" signal.
        try:
            await page.mouse.wheel(0, random.randint(300, 900))
            await page.wait_for_timeout(random.randint(1000, 2500))
        except Exception:
            pass

        await context.close()

    for payload in captured_payloads:
        all_flights.extend(parse_flight_payload(payload["body"]))

    result = {
        "search": {
            "origin": params.origin_code,
            "destination": params.destination_code,
            "departure_date": params.departure_date.isoformat(),
            "return_date": params.return_date.isoformat() if params.return_date else None,
            "adults": params.adults,
            "cabin_class": params.cabin_class,
        },
        "scraped_at": datetime.now().isoformat(),
        "num_api_responses_captured": len(captured_payloads),
        "num_flights_parsed": len(all_flights),
        "flights": all_flights,
    }

    return result, captured_payloads


async def run_with_retries(params: SearchParams):
    last_err = None
    for attempt in range(1, config.MAX_RETRIES + 2):
        try:
            result, raw_payloads = await scrape_tiket(params)

            if result["num_api_responses_captured"] == 0:
                raise RuntimeError(
                    "No matching API responses were captured — the site's "
                    "endpoint path or auth flow may have changed, or the page "
                    "was blocked/challenged before it could load results."
                )

            _save_output(params, result, raw_payloads)
            return result

        except Exception as e:
            last_err = e
            log.error(f"Attempt {attempt} failed: {e}")
            if attempt <= config.MAX_RETRIES:
                backoff = config.RETRY_BACKOFF_BASE_SEC * (2 ** (attempt - 1))
                jitter = random.uniform(0, backoff * 0.3)
                wait = backoff + jitter
                log.info(f"Retrying in {wait:.1f}s...")
                await asyncio.sleep(wait)

    log.error("All attempts failed.")
    raise last_err


def _save_output(params: SearchParams, result: dict, raw_payloads: list[dict]):
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    route = f"{params.origin_code}-{params.destination_code}_{params.departure_date.isoformat()}"

    clean_path = Path(config.OUTPUT_DIR) / f"tiket_{route}_{ts}.json"
    with open(clean_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    log.info(f"Saved parsed results -> {clean_path}")

    raw_path = Path(config.OUTPUT_DIR) / f"tiket_{route}_{ts}_raw.json"
    with open(raw_path, "w", encoding="utf-8") as f:
        json.dump(raw_payloads, f, indent=2, ensure_ascii=False)
    log.info(f"Saved raw API payloads for inspection -> {raw_path}")


if __name__ == "__main__":
    asyncio.run(run_with_retries(config.SEARCH_PARAMS))