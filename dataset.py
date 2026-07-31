"""
dataset.py — appends weekly price observations to dataset/price_history_<site>.csv.

Row grain: ONE ROW PER INDIVIDUAL FLIGHT, not aggregated across airlines.
If a route/date has 5 flights across 3 airlines, this writes 5 rows — one
per flight, each carrying its own airline, price, and timing. This is
intentional: it lets you compare prices ACROSS airlines for the same
route/date/week, and preserves full detail (e.g. two flights on the same
airline at different times of day both get their own row) rather than
collapsing everything into a single min/max/median that hides which
airline had which price.

The `site` column is included in every row so that, if you ever want to
combine all three CSVs, you can concatenate them directly without losing
which site each row came from.

NOTE: not every site's parser currently returns every field below (Tiket's
parser is fully built; Traveloka/Agoda's are still placeholders returning
no flights at all). Fields use .get() with blank fallbacks so the CSV
schema stays STABLE across sites even as each site's parser is completed
incrementally — you won't need to migrate the CSV format when Traveloka/
Agoda's parsers get filled in later.
"""

import csv
from datetime import date

import config

FIELDNAMES = [
    "site",
    "observed_on",
    "route_key",
    "origin_code",
    "destination_code",
    "target_departure_date",
    "days_before_departure",
    "flight_id",
    "airline",
    "airline_codes",
    "departure_time",
    "arrival_time",
    "duration_minutes",
    "stops",
    "transit_airports",
    "price",
    "price_before_discount",
    "currency",
]


def append_observation(site: str, route_key: str, origin_code: str, destination_code: str,
                        target_departure_date: date, flights: list[dict]):
    """
    Writes one row per flight in `flights`. If `flights` is empty (no
    results, or a site whose parser is still a placeholder), writes a
    single placeholder row with price/airline blank but num-context intact,
    so you can still see in the CSV that a search happened with zero
    results — rather than that observation silently vanishing.

    Returns the list of rows written (was previously a single dict —
    callers that log a single "min_price" summary need to adapt, see
    run_all.py).
    """
    path = config.dataset_file(site)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()

    today = date.today()
    base_fields = {
        "site": site,
        "observed_on": today.isoformat(),
        "route_key": route_key,
        "origin_code": origin_code,
        "destination_code": destination_code,
        "target_departure_date": target_departure_date.isoformat(),
        "days_before_departure": (target_departure_date - today).days,
    }

    rows = []
    if not flights:
        # Preserve the fact that a search happened with zero results —
        # useful for spotting "this route/date consistently has nothing"
        # vs a silent gap in the dataset that's hard to distinguish from
        # "we just didn't run that week."
        rows.append({
            **base_fields,
            "flight_id": "", "airline": "", "airline_codes": "",
            "departure_time": "", "arrival_time": "", "duration_minutes": "",
            "stops": "", "transit_airports": "", "price": "",
            "price_before_discount": "", "currency": "",
        })
    else:
        for f in flights:
            rows.append({
                **base_fields,
                "flight_id": f.get("flight_id", ""),
                "airline": f.get("airline", ""),
                "airline_codes": ",".join(f.get("airline_codes") or []) if isinstance(f.get("airline_codes"), list) else (f.get("airline_codes") or ""),
                "departure_time": f.get("departure_time", ""),
                "arrival_time": f.get("arrival_time", ""),
                "duration_minutes": f.get("duration_minutes", ""),
                "stops": f.get("stops", ""),
                "transit_airports": ",".join(f.get("transit_airports") or []) if isinstance(f.get("transit_airports"), list) else (f.get("transit_airports") or ""),
                "price": f.get("price", ""),
                "price_before_discount": f.get("price_before_discount", ""),
                "currency": f.get("currency", "IDR"),
            })

    with open(path, "a", newline="", encoding="utf-8") as f_out:
        writer = csv.DictWriter(f_out, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)

    return rows