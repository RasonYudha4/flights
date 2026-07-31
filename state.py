"""
state.py — manages per-site state_<site>.json, the persisted list of fixed
target departure dates being tracked per route.

Same logic as the original Tiket-only version, but every function now
takes a `site` parameter so Tiket/Traveloka/Agoda each get their own
independent tracked-dates state (they may drift out of sync over time as
each site retires/refills dates on its own schedule, which is fine —
they're independent datasets).
"""

import json
from dataclasses import dataclass, asdict
from datetime import date, timedelta

import config


@dataclass
class TrackedDate:
    target_date: str
    first_tracked_on: str


def _default_dates_for_route() -> list[TrackedDate]:
    today = date.today()
    n = config.DATES_PER_ROUTE
    max_days = config.MAX_DAYS_AHEAD
    step = max_days / n
    dates = []
    for i in range(1, n + 1):
        d = today + timedelta(days=round(step * i))
        dates.append(TrackedDate(target_date=d.isoformat(), first_tracked_on=today.isoformat()))
    return dates


def load_state(site: str) -> dict:
    """Load state_<site>.json, creating fresh state for any route not yet present."""
    path = config.state_file(site)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
    else:
        state = {}

    changed = False
    for route in config.ROUTES:
        if route.key not in state:
            state[route.key] = [asdict(d) for d in _default_dates_for_route()]
            changed = True

    if changed:
        save_state(site, state)

    return state


def save_state(site: str, state: dict):
    path = config.state_file(site)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def retire_and_refill(site: str, state: dict) -> tuple[dict, list[str]]:
    """Remove past target dates, append new ones at the far end to keep
    the per-route tracked count stable. Returns (updated_state, messages)."""
    today = date.today()
    messages = []

    for route in config.ROUTES:
        tracked = state.get(route.key, [])
        active = [t for t in tracked if date.fromisoformat(t["target_date"]) >= today]
        num_retired = len(tracked) - len(active)

        if num_retired > 0:
            messages.append(f"[{site}/{route.key}] retired {num_retired} past date(s)")

            existing_dates = {date.fromisoformat(t["target_date"]) for t in active}
            furthest = max(existing_dates) if existing_dates else today
            for _ in range(num_retired):
                candidate = max(furthest, today) + timedelta(
                    days=round(config.MAX_DAYS_AHEAD / config.DATES_PER_ROUTE)
                )
                while candidate in existing_dates:
                    candidate += timedelta(days=1)
                active.append(TrackedDate(
                    target_date=candidate.isoformat(),
                    first_tracked_on=today.isoformat(),
                ).__dict__)
                existing_dates.add(candidate)
                furthest = candidate
                messages.append(f"[{site}/{route.key}] added new tracked date {candidate.isoformat()}")

        state[route.key] = active

    return state, messages


def get_active_dates(state: dict, route_key: str) -> list[date]:
    return sorted(date.fromisoformat(t["target_date"]) for t in state.get(route_key, []))