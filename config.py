"""
Shared configuration for the multi-site flight price tracker.

Routes and tracking-window settings are shared across all sites (Tiket,
Traveloka, Agoda) so their datasets are directly comparable. Paths are
templated per-site via helper functions at the bottom — each site gets its
own state file, dataset file, browser profile, and output/log subfolder,
so cookies/sessions never cross-contaminate between sites and datasets
stay easy to tell apart.
"""

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Route:
    key: str              # short id used in filenames/state, e.g. "JKT-DPS"
    origin_code: str       # SITE-SPECIFIC code — see note below
    destination_code: str
    origin_label: str
    destination_label: str


# ---------------------------------------------------------------------
# IMPORTANT: origin_code / destination_code below are TIKET's codes
# (confirmed working from the Tiket tracker). Traveloka and Agoda use
# DIFFERENT internal code systems (e.g. Traveloka's captured curl used
# "JKTA" for Jakarta and "DPS" for Denpasar — not "JKTC"/"DPSC").
#
# Each site module is responsible for translating a Route's city LABEL
# into that site's own code where needed, OR config defines a per-site
# override dict below. We use the override-dict approach: cleaner than
# guessing a universal code scheme across 3 unrelated APIs.
# ---------------------------------------------------------------------

ROUTES: list[Route] = [
    Route("JKT-DPS", "JKTC", "DPSC", "Jakarta", "Denpasar-Bali"),
    Route("JKT-SUB", "JKTC", "SUBC", "Jakarta", "Surabaya"),
    Route("JKT-JOG", "JKTC", "JOGC", "Jakarta", "Yogyakarta"),
    Route("JKT-MES", "JKTC", "MESC", "Jakarta", "Medan"),
    Route("JKT-UPG", "JKTC", "UPGC", "Jakarta", "Makassar"),
    Route("DPS-SUB", "DPSC", "SUBC", "Denpasar-Bali", "Surabaya"),
    Route("JKT-BPN", "JKTC", "BPNC", "Jakarta", "Balikpapan"),
    Route("JKT-PDG", "JKTC", "PDGC", "Jakarta", "Padang"),
]

# Per-site code overrides, keyed by Route.key. Only needed where a site's
# code differs from the Tiket default above. Fill these in as each site's
# codes get confirmed (via that site's validate_routes.py).
#
# Format: SITE_CODE_OVERRIDES["traveloka"]["JKT-DPS"] = ("JKTA", "DPS")
SITE_CODE_OVERRIDES: dict[str, dict[str, tuple[str, str]]] = {
    "tiket": {},
    "traveloka": {
        # Confirmed from your captured curl example:
        "JKT-DPS": ("JKTA", "DPS"),
        # The rest are UNVERIFIED GUESSES using the same JKTA-style pattern
        # seen in the one confirmed example — validate_routes.py for
        # Traveloka must confirm/correct every one of these before trusting them.
        "JKT-SUB": ("JKTA", "SUB"),
        "JKT-JOG": ("JKTA", "JOG"),
        "JKT-MES": ("JKTA", "MES"),
        "JKT-UPG": ("JKTA", "UPG"),
        "DPS-SUB": ("DPS", "SUB"),
        "JKT-BPN": ("JKTA", "BPN"),
        "JKT-PDG": ("JKTA", "PDG"),
    },
    "agoda": {
        # Agoda's captured curl used plain IATA airport codes (CGK, DPS) —
        # different scheme again. Unverified beyond the CGK/DPS pattern implied.
        "JKT-DPS": ("CGK", "DPS"),
        "JKT-SUB": ("CGK", "SUB"),
        "JKT-JOG": ("CGK", "JOG"),
        "JKT-MES": ("CGK", "MES"),
        "JKT-UPG": ("CGK", "UPG"),
        "DPS-SUB": ("DPS", "SUB"),
        "JKT-BPN": ("CGK", "BPN"),
        "JKT-PDG": ("CGK", "PDG"),
    },
}


def get_site_codes(site: str, route: Route) -> tuple[str, str]:
    """Return (origin_code, destination_code) for a route, using a site's
    override if present, otherwise falling back to the Tiket default codes
    on the Route object itself."""
    overrides = SITE_CODE_OVERRIDES.get(site, {})
    if route.key in overrides:
        return overrides[route.key]
    return route.origin_code, route.destination_code


# --- Which sites are active this run -------------------------------------
# Toggle sites on/off without deleting their code — useful while a new
# site is still being validated/tuned.
SITES_ENABLED: dict[str, bool] = {
    "tiket": True,
    "traveloka": False,  # disabled: parser still placeholder, and DataDome CAPTCHA
                          # blocks a nontrivial fraction of requests even headed.
                          # Revisit once parser is finished and/or a mitigation
                          # strategy for the CAPTCHA rate is decided.
    "agoda": True,        # parser now complete (see agoda_core.py)
}

# --- Tracking window settings (shared across all sites) ------------------
DATES_PER_ROUTE = 6
MAX_DAYS_AHEAD = 90
RETURN_TRIP = False   # one-way tracking across all sites, for comparability
CABIN_CLASS = "economy"
ADULTS = 1

# --- Safety / anti-ban behavior (shared defaults; sites may override) -----
# HEADLESS is per-site: Tiket runs fine headless. Traveloka needed headed
# mode as a partial mitigation (though ultimately hit a DataDome CAPTCHA
# wall regardless). Agoda is starting headed to establish a working
# baseline before testing whether headless survives Forter's detection —
# see agoda/validate_routes.py.
HEADLESS_BY_SITE: dict[str, bool] = {
    "tiket": False,
    "traveloka": False,
    "agoda": False,
}


def is_headless(site: str) -> bool:
    return HEADLESS_BY_SITE.get(site, True)


NAV_TIMEOUT_MS = 45_000
POST_LOAD_WAIT_MS = 8_000   # bumped from 6s->8s per the streaming/polling note

# Traveloka-specific: the search results page can sit on a skeleton loader
# for well over 8s before its API response actually lands (server-side
# variance, not necessarily bot-blocking — confirmed by direct observation).
# traveloka_core.py actively waits for the matching response event (up to
# this many ms) rather than sleeping a fixed duration, so most searches
# finish much faster than this ceiling — it only gets used as a true worst-case.
TRAVELOKA_SEARCH_RESPONSE_TIMEOUT_MS = 25_000
MAX_RETRIES = 2
RETRY_BACKOFF_BASE_SEC = 8

MIN_DELAY_BETWEEN_SEARCHES_SEC = 20
MAX_DELAY_BETWEEN_SEARCHES_SEC = 90
# Extra pause between finishing one SITE entirely and starting the next,
# on top of the per-search delay above — sites are unrelated companies,
# but no reason to hit them back-to-back with zero gap either.
MIN_DELAY_BETWEEN_SITES_SEC = 60
MAX_DELAY_BETWEEN_SITES_SEC = 180

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)
VIEWPORT = {"width": 1366, "height": 768}
LOCALE = "id-ID"
TIMEZONE_ID = "Asia/Jakarta"

# --- Path helpers (per-site) ----------------------------------------------
ROOT_DIR = Path(__file__).parent


def state_file(site: str) -> Path:
    return ROOT_DIR / "state" / f"state_{site}.json"


def dataset_file(site: str) -> Path:
    return ROOT_DIR / "dataset" / f"price_history_{site}.csv"


def output_dir(site: str) -> Path:
    return ROOT_DIR / "output" / site


def browser_profile_dir(site: str) -> Path:
    return ROOT_DIR / "browser_profile" / site


def log_dir() -> Path:
    return ROOT_DIR / "logs"