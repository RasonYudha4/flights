"""
Configuration for the Tiket.com flight scraper.

Edit SEARCH_PARAMS for each run. Everything else is safety/behavior tuning —
change only if you understand the tradeoff (see comments).
"""

from dataclasses import dataclass, field
from datetime import date


@dataclass
class SearchParams:
    origin_code: str        # Tiket airport-group code, e.g. "JKTC" (Jakarta - all airports)
    destination_code: str   # e.g. "DPSC" (Denpasar - all airports)
    origin_label: str       # human label used in the URL, e.g. "Jakarta"
    destination_label: str  # e.g. "Denpasar-Bali"
    departure_date: date
    return_date: date | None = None   # None => one-way
    adults: int = 1
    children: int = 0
    infants: int = 0
    cabin_class: str = "economy"      # economy | premium_economy | business | first


# ---- EDIT THIS FOR EACH RUN --------------------------------------------
SEARCH_PARAMS = SearchParams(
    origin_code="JKTC",
    destination_code="DPSC",
    origin_label="Jakarta",
    destination_label="Denpasar-Bali",
    departure_date=date(2026, 7, 20),
    return_date=date(2026, 7, 23),   # set to None for one-way
    adults=1,
    cabin_class="economy",
)
# -------------------------------------------------------------------------


# ---- Safety / anti-ban behavior ----------------------------------------
# These exist so repeated runs look like a real, patient human rather than
# a script hammering the site. Long-run survivability > speed.

HEADLESS = True                 # False lets you *watch* it while debugging
NAV_TIMEOUT_MS = 45_000         # generous timeout; flight search pages are slow
POST_LOAD_WAIT_MS = 6_000       # let streaming/polling calls finish arriving
MAX_RETRIES = 2                 # retries on failure, with backoff (see main.py)
RETRY_BACKOFF_BASE_SEC = 8      # exponential backoff base
MIN_DELAY_BETWEEN_RUNS_SEC = 45 # if you ever loop multiple searches, wait this long between them

# Persistent browser profile: reusing a real profile directory (cookies,
# local storage, TLS session tickets) across runs makes traffic look like
# a returning visitor instead of a fresh bot every time.
USER_DATA_DIR = "./browser_profile"

# A realistic, current desktop UA. Keep this in sync with whatever chromium
# version Playwright actually installs (playwright installs its own bundled
# chromium build; mismatched UA-vs-real-engine strings are themselves a
# minor fingerprinting signal).
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)
VIEWPORT = {"width": 1366, "height": 768}
LOCALE = "id-ID"
TIMEZONE_ID = "Asia/Jakarta"

OUTPUT_DIR = "./output"
LOG_DIR = "./logs"