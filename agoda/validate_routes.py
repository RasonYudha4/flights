"""
agoda/validate_routes.py — run this before trusting Agoda in run_all.py.

Per the plan: run this FIRST with config.HEADLESS_BY_SITE['agoda'] = False
to establish a
working baseline (confirms URL pattern + codes work at all under best-case
conditions), before testing whether headless survives Forter's detection.

Usage (from the project ROOT directory):
    python agoda/validate_routes.py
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
from agoda_core import run_single_search, open_browser_context, SITE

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

            status = "API_RESPONDED" if raw_payloads else "NO_API_RESPONSE"

            results.append({
                "route": route.key, "origin_code": origin_code, "destination_code": destination_code,
                "status": status, "num_raw_api_responses": len(raw_payloads),
            })

            log.info(f"[{route.key}] status={status} raw_responses={len(raw_payloads)}")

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
        marker = "✅" if r["status"] == "API_RESPONDED" else "❌"
        if r["status"] == "API_RESPONDED":
            ok_count += 1
        print(f"{marker} {r['route']:12s} ({r['origin_code']}->{r['destination_code']}): {r['status']}")
    print("=" * 60)
    print(f"{ok_count}/{len(results)} routes got an API response.")
    print(f"\nNext: share output/{SITE}/validate_<route>.json (trimmed) so "
          f"parse_flight_payload() in agoda_core.py can be completed.")

    bad = [r for r in results if r["status"] != "API_RESPONDED"]
    if bad:
        print(f"\n⚠️  These got no response — check for a CAPTCHA/challenge "
              f"screen (screenshot it if you see one), wrong code, or wrong "
              f"URL params:")
        for r in bad:
            print(f"   - {r['route']} ({r['origin_code']}->{r['destination_code']})")


if __name__ == "__main__":
    asyncio.run(main())