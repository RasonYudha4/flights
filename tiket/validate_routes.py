"""
tiket/validate_routes.py — run this before trusting Tiket routes in run_all.py.

Usage (from the project ROOT directory):
    python tiket/validate_routes.py
"""

import asyncio
import json
import logging
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from tiket_core import run_single_search, open_browser_context, SITE

config.log_dir().mkdir(parents=True, exist_ok=True)
config.output_dir(SITE).mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(config.log_dir() / f"validate_routes_{SITE}.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(f"validate_routes_{SITE}")


async def main():
    test_date = date.today() + timedelta(days=14)
    log.info(f"Validating {len(config.ROUTES)} {SITE} routes using test date {test_date}")

    pw, context = await open_browser_context()
    results = []

    try:
        for i, route in enumerate(config.ROUTES):
            origin_code, destination_code = config.get_site_codes(SITE, route)

            flights, raw_payloads = await run_single_search(
                context, origin_code, destination_code,
                route.origin_label, route.destination_label,
                test_date, None, config.ADULTS, config.CABIN_CLASS,
            )

            status = "OK" if flights else (
                "NO_FLIGHTS_PARSED_BUT_API_RESPONDED" if raw_payloads else "NO_API_RESPONSE"
            )

            results.append({
                "route": route.key, "origin_code": origin_code, "destination_code": destination_code,
                "status": status, "num_flights_found": len(flights),
                "num_raw_api_responses": len(raw_payloads),
            })

            log.info(f"[{route.key}] status={status} flights_found={len(flights)}")

            raw_path = config.output_dir(SITE) / f"validate_{route.key}.json"
            with open(raw_path, "w", encoding="utf-8") as f:
                json.dump(raw_payloads, f, indent=2, ensure_ascii=False)

            if i < len(config.ROUTES) - 1:
                wait = random.uniform(config.MIN_DELAY_BETWEEN_SEARCHES_SEC,
                                       config.MAX_DELAY_BETWEEN_SEARCHES_SEC)
                log.info(f"Waiting {wait:.0f}s before next route...")
                await asyncio.sleep(wait)
    finally:
        await context.close()
        await pw.stop()

    print("\n" + "=" * 60)
    print(f"{SITE.upper()} VALIDATION SUMMARY")
    print("=" * 60)
    ok_count = 0
    for r in results:
        marker = "✅" if r["status"] == "OK" else "❌"
        if r["status"] == "OK":
            ok_count += 1
        print(f"{marker} {r['route']:12s} ({r['origin_code']}->{r['destination_code']}): "
              f"{r['status']} — {r['num_flights_found']} flights")
    print("=" * 60)
    print(f"{ok_count}/{len(results)} routes validated OK.")

    bad = [r for r in results if r["status"] != "OK"]
    if bad:
        print(f"\n⚠️  Fix these in config.py's SITE_CODE_OVERRIDES['{SITE}'] before running run_all.py:")
        for r in bad:
            print(f"   - {r['route']}: check output/{SITE}/validate_{r['route']}.json")


if __name__ == "__main__":
    asyncio.run(main())