"""
traveloka/traveloka_core.py — Traveloka-specific search + parsing logic.

UNLIKE Tiket, Traveloka's captured endpoint (/api/v2/flight/search/initial)
appears to be a single synchronous call rather than a streaming/poll
pattern — good, means we don't need to worry about partial results the
way Tiket's `searchCompleted: false` required.

BUT: the response schema is COMPLETELY UNKNOWN. Your captured curl only
showed the *request* payload; we have never seen Traveloka's actual
response JSON. The parser below is a placeholder that saves everything
raw and returns an empty list until we get one real response to calibrate
against — exactly the same situation Tiket was in before you sent that
sample payload. Run validate_routes.py first; whatever it captures in
output/traveloka/validate_*.json is what we need to look at together to
write parse_flight_payload() for real.

Also unverified: Traveloka's bot mitigation (DataDome + AWS WAF) may be
more aggressive than Tiket's Cloudflare setup. Expect a higher chance of
challenge pages, especially on a brand-new browser_profile — this is
normal, not a bug, and the fix is patience (let the profile "age") rather
than tuning code.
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

SITE = "traveloka"
log = logging.getLogger(f"{SITE}_core")

# The endpoint your curl hit. We match on this fragment to catch the
# response regardless of exact host/path variations.
SEARCH_API_FRAGMENT = "flight/search/initial"


def build_search_url(origin_code: str, destination_code: str,
                      departure_date: date, return_date) -> str:
    """
    Builds the human-facing search URL, matching the pattern seen in your
    captured curl's `referer` header:
        .../flight/fulltwosearch?ap=JKTA.DPS&dt=13-7-2026.15-7-2026&ps=1.0.0&sc=ECONOMY

    For ONE-WAY (which is what we track — config.RETURN_TRIP = False),
    Traveloka's URL scheme for one-way searches is UNCONFIRMED — the only
    captured example was round-trip (fulltwosearch, two dates). This
    build assumes a plausible one-way equivalent based on the pattern;
    if it 404s or redirects unexpectedly on your first real run, we'll
    need to capture one real one-way search URL from a manual browser
    session and correct this function.
    """
    # Manual day-month-year formatting (no leading zeros), matching the
    # pattern in your captured curl (e.g. "13-7-2026"). Deliberately NOT
    # using strftime("%-d-%-m-%Y") here — that flag is Linux/glibc-only and
    # raises ValueError on Windows' C runtime.
    date_str = f"{departure_date.day}-{departure_date.month}-{departure_date.year}"

    if return_date:
        dt_param = f"{date_str}.{return_date.day}-{return_date.month}-{return_date.year}"
        path = "fulltwosearch"
    else:
        dt_param = date_str
        path = "fullsearch"  # UNCONFIRMED path name for one-way — verify on first run

    params = {
        "ap": f"{origin_code}.{destination_code}",
        "dt": dt_param,
        "ps": "1.0.0",
        "sc": "ECONOMY",
    }
    return f"https://www.traveloka.com/en-id/flight/{path}?{urlencode(params)}"


def parse_flight_payload(raw_json: dict) -> list[dict]:
    """
    PLACEHOLDER — Traveloka's response schema has not been observed yet.

    Once you run validate_routes.py and it captures a real response, send
    me the contents of output/traveloka/validate_<route>.json (trim it down
    like you did for Tiket — one or two flight entries is enough) and this
    function will be rewritten against the real field paths, the same way
    tiket_core.py's parser was corrected.
    """
    if not isinstance(raw_json, dict):
        return []

    log.info(
        "traveloka parse_flight_payload is still a placeholder — response "
        "was captured and saved to output/traveloka/, but not parsed into "
        "flight records yet. Share a sample so this can be completed."
    )
    return []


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

    # SEARCH_RESPONSE_TIMEOUT_MS: how long we're willing to actively wait
    # for the search API response before giving up on this search. This is
    # separate from (and larger than) the old fixed POST_LOAD_WAIT_MS sleep
    # — we observed the flight-list page sometimes sits on its skeleton
    # loader for well over 8s before real data arrives (server-side
    # variance, not necessarily blocking), so a fixed short sleep was
    # cutting the wait off before the response ever landed.
    search_timeout_ms = getattr(config, "TRAVELOKA_SEARCH_RESPONSE_TIMEOUT_MS", 25_000)

    try:
        log.info(f"Searching {origin_code}->{destination_code} on {departure_date} (url: {url})")
        await page.goto(url, timeout=config.NAV_TIMEOUT_MS, wait_until="domcontentloaded")

        try:
            # Actively wait for a response whose URL matches our fragment,
            # rather than sleeping blindly. Returns as soon as it arrives —
            # doesn't force the full timeout if the response is fast.
            await page.wait_for_event(
                "response",
                predicate=lambda r: SEARCH_API_FRAGMENT in r.url,
                timeout=search_timeout_ms,
            )
            # Small settle time in case multiple related responses land
            # in quick succession right after the first one.
            await page.wait_for_timeout(1500)
        except Exception:
            log.warning(
                f"[{origin_code}->{destination_code}] No matching API response "
                f"within {search_timeout_ms}ms — page may still be on its "
                f"skeleton loader (slow response) or was blocked. "
                f"Captured so far: {len(captured_payloads)} payload(s)."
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
    DataDome (used by Traveloka) is noticeably more aggressive than
    Cloudflare (Tiket) about detecting headless Chromium specifically —
    confirmed empirically: identical requests succeeded with HEADLESS=False
    and were blocked (blank page) with HEADLESS=True.

    This applies several hardening measures to make headless mode pass as
    a real browser. If this still gets blocked, the fallback is running
    Traveloka with HEADLESS=False (see config.py) — Tiket's context stays
    untouched since it was never affected.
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
        # Reduces a class of background-throttling behavior that differs
        # between real user sessions and automated ones.
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
    ]

    context = await pw.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir),
        headless=config.is_headless(SITE),
        channel="chromium",  # ensures Playwright uses the newer headless architecture where available
        user_agent=config.USER_AGENT,
        viewport=config.VIEWPORT,
        locale=config.LOCALE,
        timezone_id=config.TIMEZONE_ID,
        args=launch_args,
    )

    # Patch the most common automation "tells" before any page script runs.
    # add_init_script runs in every new page/frame in this context, prior
    # to the site's own JS executing — this is the standard way to make
    # these overrides invisible to detection scripts that check early.
    await context.add_init_script("""
        // navigator.webdriver is the single most common automation flag —
        // Playwright sets this true by default; real browsers have it undefined.
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });

        // Headless Chromium reports an empty plugins array; real Chrome
        // installs report several (PDF viewer, etc).
        Object.defineProperty(navigator, 'plugins', {
            get: () => [1, 2, 3, 4, 5].map(() => ({ name: 'Chrome PDF Plugin' }))
        });

        // Real Chrome reports a populated languages array matching locale.
        Object.defineProperty(navigator, 'languages', { get: () => ['id-ID', 'id', 'en-US', 'en'] });

        // window.chrome exists on real Chrome installs but is often
        // missing/malformed in headless contexts.
        window.chrome = window.chrome || { runtime: {} };

        // Permissions API fingerprint: headless Chromium's notification
        // permission query behaves differently from a real browser's.
        const originalQuery = window.navigator.permissions.query;
        window.navigator.permissions.query = (parameters) => (
            parameters.name === 'notifications'
                ? Promise.resolve({ state: Notification.permission })
                : originalQuery(parameters)
        );
    """)

    return pw, context