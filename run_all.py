"""
run_all.py — THE MAIN ENTRY POINT. This is what Windows Task Scheduler runs.

For each site enabled in config.SITES_ENABLED:
  1. Load/update that site's tracked-dates state (retire past dates, refill).
  2. Run a search for every (route x active target date) combination.
  3. Append each result to dataset/price_history_<site>.csv.
  4. Save raw API responses to output/<site>/ for audit.

Sites run one after another, with an extra randomized pause between sites
(on top of the per-search pause within a site) — see config.py's
MIN/MAX_DELAY_BETWEEN_SITES_SEC.

Run tiket/validate_routes.py and traveloka/validate_routes.py at least
once before the first real run of this script.
"""

import asyncio
import importlib
import json
import logging
import random
import sys
from datetime import date
from pathlib import Path

import config
import state as state_mod
import dataset

config.log_dir().mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(config.log_dir() / "run_all.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("run_all")

# Maps site name -> (subfolder to add to sys.path, module name to import)
SITE_MODULES = {
    "tiket": ("tiket", "tiket_core"),
    "traveloka": ("traveloka", "traveloka_core"),
    "agoda": ("agoda", "agoda_core"),
}


def _load_site_module(site: str):
    subfolder, module_name = SITE_MODULES[site]
    subfolder_path = str(Path(__file__).parent / subfolder)
    if subfolder_path not in sys.path:
        sys.path.insert(0, subfolder_path)
    return importlib.import_module(module_name)


async def run_site(site: str):
    log.info("=" * 60)
    log.info(f"Starting site: {site}")
    log.info("=" * 60)

    try:
        site_module = _load_site_module(site)
    except Exception as e:
        log.error(f"Could not load module for site '{site}': {e}. Skipping this site.")
        return {"site": site, "completed": 0, "failed": 0, "total": 0, "skipped": True}

    config.output_dir(site).mkdir(parents=True, exist_ok=True)

    current_state = state_mod.load_state(site)
    current_state, changes = state_mod.retire_and_refill(site, current_state)
    for msg in changes:
        log.info(msg)
    state_mod.save_state(site, current_state)

    jobs = []
    for route in config.ROUTES:
        active_dates = state_mod.get_active_dates(current_state, route.key)
        for d in active_dates:
            jobs.append((route, d))
    random.shuffle(jobs)

    log.info(f"[{site}] Total searches this run: {len(jobs)}")

    pw, context = await site_module.open_browser_context()
    completed = 0
    failed = 0

    try:
        for i, (route, target_date) in enumerate(jobs):
            origin_code, destination_code = config.get_site_codes(site, route)
            try:
                flights, raw_payloads = await site_module.run_single_search(
                    context, origin_code, destination_code,
                    route.origin_label, route.destination_label,
                    target_date, None, config.ADULTS, config.CABIN_CLASS,
                )

                if not raw_payloads:
                    log.warning(f"[{site}/{route.key} / {target_date}] No API response captured.")
                    failed += 1
                else:
                    rows = dataset.append_observation(
                        site, route.key, origin_code, destination_code, target_date, flights,
                    )
                    prices = [r["price"] for r in rows if isinstance(r.get("price"), (int, float))]
                    cheapest = min(prices) if prices else "N/A"
                    log.info(f"[{site}/{route.key} / {target_date}] {len(flights)} flights "
                              f"written as {len(rows)} row(s), cheapest={cheapest}")
                    completed += 1

                    raw_path = config.output_dir(site) / (
                        f"{route.key}_{target_date.isoformat()}_{date.today().isoformat()}_raw.json"
                    )
                    with open(raw_path, "w", encoding="utf-8") as f:
                        json.dump(raw_payloads, f, indent=2, ensure_ascii=False)

            except Exception as e:
                log.error(f"[{site}/{route.key} / {target_date}] search failed: {e}")
                failed += 1

            if i < len(jobs) - 1:
                wait = random.uniform(config.MIN_DELAY_BETWEEN_SEARCHES_SEC,
                                       config.MAX_DELAY_BETWEEN_SEARCHES_SEC)
                log.info(f"[{site}] Waiting {wait:.0f}s before next search "
                          f"({i + 1}/{len(jobs)} done)...")
                await asyncio.sleep(wait)
    finally:
        await context.close()
        await pw.stop()

    log.info(f"[{site}] Done: {completed} succeeded, {failed} failed/skipped "
              f"out of {len(jobs)} total.")

    if jobs and failed > len(jobs) * 0.3:
        log.warning(
            f"[{site}] More than 30% of searches failed this run. If this "
            f"persists across runs, check output/{site}/ for challenge/CAPTCHA "
            f"pages — slow down (increase delays) rather than retry harder."
        )

    return {"site": site, "completed": completed, "failed": failed, "total": len(jobs), "skipped": False}


async def main():
    log.info("#" * 60)
    log.info(f"MULTI-SITE RUN START: {date.today().isoformat()}")
    log.info("#" * 60)

    sites_to_run = [s for s, enabled in config.SITES_ENABLED.items() if enabled]
    log.info(f"Enabled sites this run: {sites_to_run}")

    summaries = []
    for i, site in enumerate(sites_to_run):
        summary = await run_site(site)
        summaries.append(summary)

        if i < len(sites_to_run) - 1:
            wait = random.uniform(config.MIN_DELAY_BETWEEN_SITES_SEC,
                                   config.MAX_DELAY_BETWEEN_SITES_SEC)
            log.info(f"Waiting {wait:.0f}s before moving to next site...")
            await asyncio.sleep(wait)

    log.info("#" * 60)
    log.info("MULTI-SITE RUN COMPLETE")
    for s in summaries:
        if s["skipped"]:
            log.info(f"  {s['site']}: SKIPPED (module load failed)")
        else:
            log.info(f"  {s['site']}: {s['completed']}/{s['total']} succeeded")
    log.info("#" * 60)


if __name__ == "__main__":
    asyncio.run(main())