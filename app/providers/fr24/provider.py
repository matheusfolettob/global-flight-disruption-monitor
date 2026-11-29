"""Adapter do Flightradar24 para o modelo canônico (pacote 5, D1).

O Flightradar24 não tem um aviso explícito de diversão. O sinal vem do destino: o resumo do
voo traz o destino planejado (``dest_icao``) e o destino real (``dest_icao_actual``). Quando
os dois diferem, o motor trata como diversão informada pelo provedor (D9).

Two collection modes (``FR24_COLLECTION``):

- ``summary`` (default): flight summary light, 1 credit per flight per cycle. One query finds
  the airline's flights in a recent time window; flights already known and not ended are then
  followed by id. No live positions: detection relies on the destination FR24 reports, and the
  full track (40 credits) is only fetched for flights with an open event.
- ``positions``: live positions full (8 credits per flight) plus summaries full (2 per flight).
  Much more expensive; kept for short tests.

Before each cycle the provider checks the credits spent in the last 24 h (FR24 ``/api/usage``,
or the client's own estimate if that is higher) and stops collecting at
``FR24_DAILY_CREDIT_CAP``.
"""

import logging
import re
from datetime import UTC, datetime, timedelta

from app.domain.models import ExternalFlightRef, FlightKey, FlightPosition, FlightSnapshot
from app.providers.base import FlightDataProvider, ProviderError
from app.providers.fr24.client import FR24Client

logger = logging.getLogger(__name__)

FOLLOW_AFTER_LIVE = timedelta(hours=3)
"""Por quanto tempo um voo que saiu da lista ao vivo ainda é consultado no resumo."""

ON_GROUND_MAX_SPEED_KT = 50

FIRST_DISCOVERY_WINDOW = timedelta(hours=4)
"""On the first cycle, look further back to pick up flights already in the air."""

MAX_FLIGHT_AGE = timedelta(hours=8)
"""A flight not reported as ended is dropped this long after it first appeared."""

TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


def parse_time(value: str | None) -> datetime | None:
    """Horários do FR24 vêm em ISO 8601, às vezes sem fuso: nesse caso são UTC."""
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def flight_number(row: dict, airline: str) -> str | None:
    """Número do voo a partir de ``flight`` (ex.: VY1234) ou do callsign (ex.: VLG1234)."""
    flight = (row.get("flight") or "").upper()
    match = re.match(r"^[A-Z0-9]{2}(\d{1,4}[A-Z]?)$", flight)
    if match:
        return match.group(1)
    callsign = (row.get("callsign") or "").upper()
    if callsign.startswith(airline) and len(callsign) > len(airline):
        return callsign[len(airline) :][:8]
    return None


def position_from(row: dict) -> FlightPosition | None:
    if row.get("lat") is None or row.get("lon") is None or not row.get("timestamp"):
        return None
    alt = row.get("alt")
    speed = row.get("gspeed")
    track = row.get("track")
    return FlightPosition(
        observed_at=parse_time(row["timestamp"]),
        latitude=row["lat"],
        longitude=row["lon"],
        altitude_ft=alt,
        ground_speed_kt=max(speed, 0) if speed is not None else None,
        heading_deg=track % 360 if track is not None else None,
        vertical_rate_fpm=row.get("vspeed"),
        on_ground=(alt is not None and alt <= 0)
        or (speed is not None and speed < ON_GROUND_MAX_SPEED_KT and (alt or 0) < 100),
    )


class Flightradar24Provider(FlightDataProvider):
    code = "flightradar24"
    track_on_demand = True
    """Trilha custa créditos: o ciclo só pede quando há suspeita ou evento aberto."""

    def __init__(
        self,
        client: FR24Client,
        airlines: list[str],
        collection: str = "summary",
        daily_credit_cap: int = 0,
        interval_minutes: int = 15,
        follow: str = "all",
        fetch_tracks: bool = True,
        positions_detail: str = "full",
    ):
        self.client = client
        self.positions_detail = positions_detail
        self.airlines = [a.strip().upper() for a in airlines if a.strip()]
        self.collection = collection
        self.daily_credit_cap = daily_credit_cap
        self.interval = timedelta(minutes=interval_minutes)
        self.credits_24h: int | None = None
        self.last_reported: int | None = None
        """Last FR24 /usage total (24 h); the worker seeds it from the database on restart."""
        self.reported_fresh = False
        """Last known credits spent in 24 h (shown in the logs and checked against the cap)."""
        self.follow = follow
        self.watch: set[str] = set()
        """fr24_ids with an open event, set by the worker before each cycle."""
        self.callsigns: dict[str, FlightKey] = {}
        """Callsign (e.g. VLG24CL) -> flight, so OpenSky positions can be matched."""
        self.fetch_tracks = fetch_tracks
        self._rows: dict[str, dict] = {}
        """Last summary row of each flight still being tracked (no credit to reuse)."""
        self._first_seen: dict[str, datetime] = {}
        self._last_live: dict[str, datetime] = {}
        self._live_cache: dict[str, dict] = {}
        self._summaries: dict[str, dict] = {}
        self._estimate_at_report = 0
        self.fast_ids: set[str] = set()
        """Set by the worker for a 1-minute follow-up cycle of only these flights."""
        self.extra_airlines: list[str] = []
        """Set by the worker for an extra search of airlines just turned on."""
        self.last_counts: dict[str, int] = {}
        """Flights in the air per airline in the last positions search."""
        self._airline_of: dict[str, str] = {}
        self._last_window_end: datetime | None = None
        self._resume_ids: set[str] = set()

    def fetch_snapshots(self, now: datetime) -> list[FlightSnapshot]:
        if self.fast_ids:
            return self.fetch_fast(now, self.fast_ids)
        if not self.airlines and not self.extra_airlines:
            return []  # every airline turned off in the dashboard: nothing to search
        self._check_credit_cap()
        if self.extra_airlines:
            return self._from_positions(now, self.extra_airlines)
        if self.collection == "summary":
            return self._from_summaries(now)
        return self._from_positions(now)

    def _check_credit_cap(self, remote: bool = True) -> None:
        estimate = self.client.estimated_credits_24h()
        try:
            if not remote:
                # 1-minute follow-up: FR24 allows 10 requests a minute, so the cap uses the
                # last /usage total plus what this process spent since (below).
                raise ProviderError("skipped")
            reported = self.client.credits_used_24h()
            self.last_reported = reported
            self._estimate_at_report = estimate
            self.reported_fresh = True
        except ProviderError as exc:
            # E.g. a 429 right after a restart: keep the last known total (saved in the
            # database by the worker) instead of trusting a local estimate that starts at 0.
            if remote:
                logger.warning("FR24 /usage failed (%s); using the last known total", exc)
            reported = (self.last_reported or 0) + (estimate - self._estimate_at_report)
            self.reported_fresh = False
        self.credits_24h = max(reported, estimate)
        logger.info(
            "FR24 credits in the last 24 h: %s (cap %s)",
            self.credits_24h,
            self.daily_credit_cap or "none",
        )
        if self.daily_credit_cap and self.credits_24h >= self.daily_credit_cap:
            raise ProviderError(
                f"FR24 daily credit cap reached ({self.credits_24h}/{self.daily_credit_cap}); "
                "collection paused until the 24 h total drops"
            )

    def drain_raw(self) -> list[dict]:
        """FR24 answers since the last call, for provider_raw_records."""
        raw, self.client.raw_log = self.client.raw_log, []
        return raw

    @property
    def credits_spent_total(self) -> int:
        """Estimated FR24 credits spent by this process; a cycle stores the difference."""
        return self.client.total_spent

    def resume(self, window_end: datetime, flying_ids: set[str]) -> None:
        """Pick up after a restart without the 4-hour first look-back.

        The look-back returns flights that already landed, which FR24 bills as historical
        (2 credits each). Instead, discovery starts where the last run stopped and the flights
        that were flying then are read again by id.
        """
        if self._last_window_end is None:
            self._last_window_end = window_end
            self._resume_ids = set(flying_ids)

    @property
    def last_window_end(self) -> datetime | None:
        return self._last_window_end

    def _from_summaries(self, now: datetime) -> list[FlightSnapshot]:
        # The time filter uses first_seen: each flight shows up once, when it first appears.
        start = self._last_window_end or now - FIRST_DISCOVERY_WINDOW
        start = min(start, now - self.interval) - timedelta(minutes=5)
        found = []
        for airline in self.airlines:  # one call per airline, as for live positions
            found += self.client.summary_light(
                {
                    "operating_as": airline,
                    "flight_datetime_from": start.astimezone(UTC).strftime(TIME_FORMAT),
                    "flight_datetime_to": now.astimezone(UTC).strftime(TIME_FORMAT),
                }
            )
        self._last_window_end = now
        fresh = {r["fr24_id"]: r for r in found if r.get("fr24_id")}
        for fid in fresh:
            self._first_seen.setdefault(fid, now)
        # Flights to read again: all known flights ("all"), or only the ones with an open
        # event ("suspects", used together with OpenSky positions).
        known = [fid for fid in self._rows if fid not in fresh]
        known += [fid for fid in self._resume_ids if fid not in fresh and fid not in self._rows]
        self._resume_ids = set()
        follow = known if self.follow == "all" else [f for f in known if f in self.watch]
        if follow:
            fresh.update({r["fr24_id"]: r for r in self.client.summary_light_by_ids(follow)})
            for fid in fresh:
                self._first_seen.setdefault(fid, now)
        self._rows.update(fresh)

        snapshots = []
        for fid, row in list(self._rows.items()):
            snapshot = self._snapshot(fid, None, row, now)
            if snapshot is not None:
                snapshots.append(snapshot)
                callsign = (row.get("callsign") or "").strip().upper()
                if callsign:
                    self.callsigns[callsign] = snapshot.key
            if row.get("flight_ended") or now - self._first_seen.get(fid, now) > MAX_FLIGHT_AGE:
                self._rows.pop(fid, None)
                self._first_seen.pop(fid, None)
        return snapshots

    def _from_positions(
        self, now: datetime, airlines: list[str] | None = None
    ) -> list[FlightSnapshot]:
        """Full search: live positions full of every flight of the airline (8 credits each).

        Positions every cycle put every plane on the map and feed trajectory detection. The
        flight summary light (1 credit live, 2 once ended) is read once per new flight (for
        the operational date), for flights that left the live feed (landing) and for flights
        with an open event (``watch``), to catch FR24's reported destination.
        """
        airlines = airlines or self.airlines
        rows = self.client.live_positions(airlines, self.positions_detail)
        live = {r["fr24_id"]: r for r in rows if r.get("fr24_id")}
        counts = dict.fromkeys(airlines, 0)
        for fid, row in live.items():
            airline = (row.get("operating_as") or row.get("painted_as") or "").upper()
            self._airline_of[fid] = airline
            if airline in counts:
                counts[airline] += 1
        self.last_counts.update(counts)
        # Per-airline count of every search, to check FR24 against what the map shows.
        logger.info(
            "FR24 positions: %s rows; %s",
            len(rows),
            ", ".join(f"{icao} {n}" for icao, n in counts.items()),
        )
        self._live_cache.update(live)
        for fid in live:
            self._last_live[fid] = now
        # Flights of the searched airlines that left the live feed (landing or lost coverage).
        gone = [
            fid
            for fid in self._last_live
            if fid not in live
            and self._airline_of.get(fid, airlines[0]) in counts
            and not (self._summaries.get(fid) or {}).get("flight_ended")
        ]
        new = [fid for fid in live if fid not in self._summaries]
        watched = [
            fid
            for fid in self.watch
            if fid in self._last_live and self._airline_of.get(fid, airlines[0]) in counts
        ]
        ask = list(dict.fromkeys(new + gone + watched))
        if ask:
            self._summaries.update(
                {r["fr24_id"]: r for r in self.client.summary_light_by_ids(ask) if r.get("fr24_id")}
            )
        return self._snapshots(list(dict.fromkeys(list(live) + gone + watched)), live, now)

    def _snapshots(self, fids: list[str], live: dict, now: datetime) -> list[FlightSnapshot]:
        snapshots = []
        for fid in fids:
            summary = self._summaries.get(fid)
            snapshot = self._snapshot(fid, live.get(fid), summary, now)
            if snapshot is not None:
                snapshots.append(snapshot)
                row = summary or self._live_cache.get(fid) or {}
                callsign = (row.get("callsign") or "").strip().upper()
                if callsign:
                    self.callsigns[callsign] = snapshot.key
            ended = (summary or {}).get("flight_ended")
            if (ended and fid not in live) or now - self._last_live.get(
                fid, now
            ) > FOLLOW_AFTER_LIVE:
                for cache in (self._last_live, self._live_cache, self._summaries, self._airline_of):
                    cache.pop(fid, None)
        return snapshots

    def fetch_fast(self, now: datetime, fids: set[str]) -> list[FlightSnapshot]:
        """Every minute, only flights with an open event: live positions light by callsign
        (6 credits each) plus their flight summary light (1 credit while live)."""
        self._check_credit_cap(remote=False)
        known = [fid for fid in fids if fid in self._last_live or fid in self._summaries]
        callsigns = {
            (
                (self._live_cache.get(fid) or {}).get("callsign")
                or (self._summaries.get(fid) or {}).get("callsign")
                or ""
            )
            .strip()
            .upper(): fid
            for fid in known
        }
        callsigns.pop("", None)
        live = {}
        for row in self.client.live_positions_light(list(callsigns)):
            fid = row.get("fr24_id") or callsigns.get((row.get("callsign") or "").strip().upper())
            if fid in known:
                live[fid] = {**self._live_cache.get(fid, {}), **row}
                self._live_cache[fid] = live[fid]
                self._last_live[fid] = now
        if known:
            self._summaries.update(
                {
                    r["fr24_id"]: r
                    for r in self.client.summary_light_by_ids(known)
                    if r.get("fr24_id")
                }
            )
        return self._snapshots(known, live, now)

    def fetch_track(self, external_id: str, now: datetime) -> list[FlightPosition]:
        if not self.fetch_tracks:
            return []  # positions come from OpenSky; a FR24 track would cost 40 credits
        points = self.client.flight_track(external_id)
        return [p for p in (position_from(row) for row in points) if p and p.observed_at <= now]

    def _snapshot(
        self, fr24_id: str, live: dict | None, summary: dict | None, now: datetime
    ) -> FlightSnapshot | None:
        merged = {**(summary or {}), **(live or {})}
        airline = (merged.get("operating_as") or merged.get("painted_as") or "").upper()
        origin = (merged.get("orig_icao") or "").upper()
        number = flight_number(merged, airline) if airline else None
        if not airline or not origin or not number:
            logger.debug("FR24 %s sem companhia, origem ou número; ignorado", fr24_id)
            return None

        takeoff = parse_time((summary or {}).get("datetime_takeoff"))
        first_seen = parse_time((summary or {}).get("first_seen"))
        operational = (takeoff or first_seen or now).date()
        planned = ((summary or {}).get("dest_icao") or (live or {}).get("dest_icao") or "").upper()
        actual = ((summary or {}).get("dest_icao_actual") or "").upper() or None
        live_dest = ((live or {}).get("dest_icao") or "").upper() or None
        landed_at = parse_time((summary or {}).get("datetime_landed"))
        position = position_from(live) if live else None
        observed = (
            position.observed_at
            if position
            else parse_time((summary or {}).get("last_seen")) or now
        )

        return FlightSnapshot(
            key=FlightKey(
                airline_code=airline,
                flight_number=number,
                operational_date=operational,
                origin_icao=origin,
            ),
            external_ref=ExternalFlightRef(provider=self.code, external_id=fr24_id),
            observed_at=min(observed, now),
            received_at=now,
            planned_destination_icao=planned or None,
            # Destino que o FR24 mostra agora: o real, se já houver, ou o do voo ao vivo.
            reported_destination_icao=actual or live_dest or planned or None,
            provider_status_raw="ended"
            if (summary or {}).get("flight_ended")
            else "live"
            if live
            else None,
            provider_reports_diversion=None,  # o FR24 não tem esse aviso
            actual_departure_at=takeoff,
            estimated_arrival_at=parse_time((live or {}).get("eta")),
            actual_arrival_at=landed_at,
            actual_arrival_icao=actual if landed_at else None,
            position=position,
            callsign=_text(merged.get("callsign"), 12),
            registration=_text(merged.get("reg"), 12),
            aircraft_type=_text(merged.get("type"), 8),
            squawk=_text((live or {}).get("squawk"), 4),
        )


def _text(value, size: int) -> str | None:
    """A provider string, trimmed and upper-cased; None when empty or too long to be real."""
    text = str(value or "").strip().upper()
    return text if text and len(text) <= size else None
