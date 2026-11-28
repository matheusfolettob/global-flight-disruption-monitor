"""One day of real Vueling operation from Flightradar24, to look for real diversions.

Uses the historical flight summary light (2 credits per flight up to 30 days old). It first
asks FR24 how many flights match (count query, about 1 credit per window) and shows the
estimated cost before spending anything.

Usage (with FR24_API_TOKEN for production in .env):
    docker compose run --rm worker python -m app.providers.fr24.day_report --date 2026-11-27
    ... --to BCN          # only flights planned to Barcelona (IATA or ICAO)
    ... --yes             # skip the confirmation

A diversion here is a flight whose actual destination (dest_icao_actual) differs from the
planned one (dest_icao). Nothing is written to the database.
"""

import argparse
import sys
from datetime import UTC, date, datetime, time, timedelta

from app.core.config import get_settings
from app.providers.base import ProviderError
from app.providers.fr24.client import FR24Client

CREDITS_PER_HISTORIC_FLIGHT = 2


def _windows(day: date, hours: int) -> list[tuple[datetime, datetime]]:
    start = datetime.combine(day, time.min, tzinfo=UTC)
    return [
        (start + timedelta(hours=h), start + timedelta(hours=h + hours))
        for h in range(0, 24, hours)
    ]


def _params(airline: str, frm: datetime, to: datetime, dest: str | None) -> dict:
    fmt = "%Y-%m-%dT%H:%M:%S"
    params = {
        "operating_as": airline,
        "flight_datetime_from": frm.strftime(fmt),
        "flight_datetime_to": (to - timedelta(seconds=1)).strftime(fmt),
    }
    if dest:
        params["airports"] = f"inbound:{dest}"
    return params


def _iata(icao: str | None) -> str:
    """IATA code from the airport list in the database, when available (decision: IATA)."""
    if not icao:
        return "?"
    try:
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from app.repositories import models as m
        from app.repositories.db import get_engine

        with Session(get_engine()) as session:
            code = session.scalar(select(m.Airport.iata_code).where(m.Airport.icao_code == icao))
        return code or icao
    except Exception:
        return icao


def _credits_today(client: FR24Client) -> int | None:
    try:
        return sum(int(r.get("credits", 0)) for r in client.usage("24h"))
    except ProviderError:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", type=date.fromisoformat, default=date.today() - timedelta(1))
    parser.add_argument("--airline", default="VLG", help="ICAO airline code (VLG = Vueling)")
    parser.add_argument("--to", dest="dest", help="Only flights planned to this airport")
    parser.add_argument("--hours", type=int, default=2, help="Window size per query, in hours")
    parser.add_argument("--yes", action="store_true", help="Do not ask before spending credits")
    args = parser.parse_args(argv)

    settings = get_settings()
    token = settings.fr24_api_token.get_secret_value() if settings.fr24_api_token else ""
    if not token:
        print("FR24_API_TOKEN is empty in .env.")
        return 1
    if (date.today() - args.date).days > 30:
        print("Explorer only has the last 30 days of history.")
        return 1
    client = FR24Client(token)
    windows = _windows(args.date, args.hours)
    target = f" planned to {args.dest}" if args.dest else ""
    print(f"{args.airline} on {args.date}{target} ({settings.fr24_env} token)")

    try:
        before = _credits_today(client)
        counts = [client.summary_count(_params(args.airline, a, b, args.dest)) for a, b in windows]
    except ProviderError as exc:
        print(f"Failed: {exc}")
        return 1
    total = sum(counts)
    estimate = total * CREDITS_PER_HISTORIC_FLIGHT + sum(1 for c in counts if c == 0)
    print(f"Flights found: {total}. Estimated cost: about {estimate} credits.")
    if total == 0:
        return 0
    if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
        print("Nothing spent beyond the count queries.")
        return 0

    rows: list[dict] = []
    seen: set[str] = set()
    try:
        for (a, b), count in zip(windows, counts, strict=True):
            if count == 0:
                continue
            for row in client.summary_light(_params(args.airline, a, b, args.dest)):
                if row.get("fr24_id") not in seen:
                    seen.add(row.get("fr24_id"))
                    rows.append(row)
    except ProviderError as exc:
        print(f"Failed: {exc}")
        return 1

    if len(rows) < total:
        print(
            f"Warning: {total} flights counted but {len(rows)} returned. The plan may cap results "
            "per query; try a smaller --hours."
        )
    diverted = [
        r
        for r in rows
        if r.get("dest_icao_actual")
        and r.get("dest_icao")
        and r["dest_icao_actual"] != r["dest_icao"]
    ]
    ended = sum(1 for r in rows if r.get("flight_ended"))
    print(f"Flights read: {len(rows)} ({ended} ended). Diversions: {len(diverted)}.")
    for r in diverted:
        print(
            f"- {r.get('flight') or r.get('callsign')} {_iata(r.get('orig_icao'))} -> "
            f"{_iata(r.get('dest_icao'))}, landed at {_iata(r.get('dest_icao_actual'))} "
            f"(took off {r.get('datetime_takeoff')}, landed {r.get('datetime_landed')}, "
            f"fr24_id {r.get('fr24_id')})"
        )
    after = _credits_today(client)
    if before is not None and after is not None:
        print(f"Credits spent per FR24 /usage: {after - before} (the counter may lag a little).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
