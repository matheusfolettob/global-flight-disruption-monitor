"""Alert e-mails (B29): one e-mail when an alert opens and one when it is confirmed.

Three messages, each sent once per alert:

    possible    the engine estimates a diversion or a return to origin (trajectory only)
    holding     circling or a go-around near the planned destination (B27, no airport yet)
    confirmed   FR24 named another airport, or the aircraft was seen on the ground there

The decision compares the alert before and after one assessment, both read from the
database, so a restart never sends an e-mail twice. A possible alert that is confirmed in the
same assessment sends only the confirmed e-mail; a holding alert that later gets an estimated
airport sends the possible e-mail. Changes of the estimate, landings and closings send nothing.

Sending: Amazon SES (``sesv2``) with the EC2 machine's IAM role, so there is no key. Off
unless ``ALERT_EMAIL_TO`` and ``ALERT_EMAIL_FROM`` are set. A failed send is stored in the
run's errors (``email:<kind>``) and never stops the job.
"""

import html
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from app.config import Settings
from app.detection.geo import distance_nm
from app.detection.models import Basis, Closure, Event, Kind, State
from app.sources.models import AircraftState, Airport

logger = logging.getLogger("notify")

COLORS = {"possible": "#C29200", "holding": "#C29200", "confirmed": "#E0412B"}
BASIS_TEXT = {
    Basis.INFERRED: "estimated from the trajectory",
    Basis.OBSERVED: "aircraft seen on the ground there",
    Basis.PROVIDER: "Flightradar24",
}


@dataclass(frozen=True)
class Message:
    kind: str
    subject: str
    text: str
    html: str


Mailer = Callable[[Message], None]


def kind_to_send(before: Event | None, after: Event | None) -> str | None:
    """Which e-mail this change deserves, if any."""
    if after is None:
        return None
    if after.confirmed_at is not None:
        newly = before is None or before.confirmed_at is None
        return "confirmed" if newly and after.closure != Closure.DISMISSED else None
    if after.state != State.POSSIBLE:
        return None
    now_kind = "holding" if after.kind == Kind.HOLDING else "possible"
    if before is None:
        return now_kind
    if before.state == State.POSSIBLE and before.kind == Kind.HOLDING and now_kind == "possible":
        return "possible"
    return None


# --- the message -------------------------------------------------------------------------


def _code(icao: str | None, airports: dict[str, Airport]) -> str:
    a = airports.get(icao or "")
    return (a.iata if a and a.iata else icao) or "?"


def _name(icao: str | None, airports: dict[str, Airport]) -> str:
    a = airports.get(icao or "")
    if a is None:
        return icao or "unknown"
    return f"{a.name} ({a.iata or a.icao})" if a.name else (a.iata or a.icao or "unknown")


def _t(dt: datetime | None) -> str:
    return dt.strftime("%d %b %H:%M UTC") if dt else "–"


def fr24_link(flight_number: str | None, callsign: str | None, fr24_id: str | None) -> str:
    """The flight's page on flightradar24.com (its history; ``#id`` opens this very flight)."""
    number = (flight_number or callsign or "").replace(" ", "").lower()
    link = f"https://www.flightradar24.com/data/flights/{number}"
    return f"{link}#{fr24_id}" if fr24_id else link


def build(
    kind: str, event: Event, airports: dict[str, Airport], *, fr24_id: str | None = None,
    registration: str | None = None, last: AircraftState | None = None,
    dashboard_url: str = "", event_id: int | None = None,
) -> Message:  # fmt: skip
    flight = event.flight_number or event.callsign
    orig = _code(event.origin_icao, airports)
    dest = _code(event.planned_destination_icao, airports)
    to = _code(event.airport_icao, airports)
    title = {
        "possible": "Return to origin, possible" if event.kind == Kind.RETURN_TO_ORIGIN
        else "Possible diversion",
        "holding": "Alert: holding near destination",
        "confirmed": "Confirmed return to origin" if event.kind == Kind.RETURN_TO_ORIGIN
        else "Confirmed diversion",
    }[kind]  # fmt: skip
    if kind == "holding":
        subject = f"[GFDM] {title} · {flight} {orig}→{dest} circling near {dest}"
    elif kind == "possible":
        subject = f"[GFDM] {title} · {flight} {orig}→{dest}, estimated {to} ({event.band})"
    else:
        subject = f"[GFDM] {title} · {flight} {orig}→{dest} to {to}"

    rows: list[tuple[str, str]] = [
        ("Flight", f"{flight} ({event.callsign})" if flight != event.callsign else flight),
        ("Route", f"{_name(event.origin_icao, airports)} → "
                  f"{_name(event.planned_destination_icao, airports)}"),
    ]  # fmt: skip
    if kind != "holding":
        rows.append(("New airport", f"{_name(event.airport_icao, airports)}"))
        rows.append(("Source", BASIS_TEXT.get(event.basis, "–")))
    if kind != "confirmed":
        rows.append(("Confidence", f"{event.band} ({event.confidence:.0%})"))
    rows.append(("Opened", _t(event.opened_at)))
    if event.confirmed_at:
        rows.append(("Confirmed", _t(event.confirmed_at)))
    if event.landed_at:
        rows.append(("Landed", f"{_t(event.landed_at)} at {_name(event.landed_icao, airports)}"))
    if registration or event.icao24:
        rows.append(("Aircraft", " · ".join(x for x in (registration, event.icao24) if x)))
    if last is not None:
        where = f"{last.altitude_ft:,} ft" if last.altitude_ft is not None else "altitude ?"
        dest_ap = airports.get(event.planned_destination_icao or "")
        if dest_ap and dest_ap.latitude is not None:
            nm = distance_nm(last.latitude, last.longitude, dest_ap.latitude, dest_ap.longitude)
            where += f", {nm:.0f} nm from {dest}"
        rows.append(("Last position", f"{where} ({_t(last.observed_at)})"))
    why = [e.description for e in event.evidence]

    fr24 = fr24_link(event.flight_number, event.callsign, fr24_id)
    board = f"{dashboard_url.rstrip('/')}/#alert-{event_id}" if dashboard_url and event_id else ""
    note = ("Inferred from positions only: not confirmed by any provider yet."
            if kind != "confirmed" else "")  # fmt: skip

    text = "\n".join(
        [
            title,
            "",
            *(f"{k}: {v}" for k, v in rows),
            "",
            "Why:",
            *(f"- {w}" for w in why),
            "",
            *([note, ""] if note else []),
            f"Flightradar24: {fr24}",
            *([f"Dashboard: {board}"] if board else []),
        ]  # fmt: skip
    )

    e = html.escape
    head_to = {"holding": "", "possible": f" · estimated {e(to)}"}.get(kind, f" · now {e(to)}")
    color = COLORS[kind]
    table = "".join(
        f'<tr><td style="padding:4px 12px 4px 0;color:#55637C;white-space:nowrap">{e(k)}</td>'
        f'<td style="padding:4px 0;color:#0E1A2E">{e(v)}</td></tr>'
        for k, v in rows
    )
    reasons = "".join(f"<li>{e(w)}</li>" for w in why)
    button = (
        '<a href="{}" style="display:inline-block;background:{};color:#fff;text-decoration:none;'
        'padding:10px 16px;border-radius:6px;font-weight:600;margin:4px 8px 4px 0">{}</a>'
    )
    buttons = button.format(e(fr24), "#0B8FA3", "Open on Flightradar24")
    if board:
        buttons += button.format(e(board), "#0E1A2E", "Open in the dashboard")
    body = f"""<!DOCTYPE html><html><body style="margin:0;background:#EEF2F7;
font:14px/1.45 -apple-system,Segoe UI,Helvetica,Arial,sans-serif">
<div style="max-width:560px;margin:0 auto;padding:16px">
<div style="background:#fff;border-radius:10px;overflow:hidden;border:1px solid #DCE3EE">
<div style="background:{color};color:#fff;padding:14px 18px;font-size:18px;font-weight:700">
{e(title)}<div style="font-size:15px;font-weight:500;opacity:.95">{e(flight)} ·
{e(orig)} → {e(dest)}{head_to}</div></div>
<div style="padding:16px 18px">{buttons}
<table style="border-collapse:collapse;margin-top:12px">{table}</table>
<p style="margin:14px 0 4px;color:#55637C">Why</p><ul style="margin:0;padding-left:18px">
{reasons}</ul>{f'<p style="color:#55637C;font-size:13px">{e(note)}</p>' if note else ""}
</div></div>
<p style="color:#8794AA;font-size:12px;text-align:center">Global Flight Disruption Monitor</p>
</div></body></html>"""
    return Message(kind, subject, text, body)


# --- sending -----------------------------------------------------------------------------


def ses_mailer(settings: Settings) -> Mailer | None:
    """A sender through Amazon SES, or None when the e-mail settings are missing."""
    to = settings.alert_recipients
    sender = settings.alert_email_from.strip()
    if not to or not sender:
        return None
    import boto3  # only where e-mails are on

    client = boto3.client("sesv2", region_name=settings.aws_region)

    def send(msg: Message) -> None:
        client.send_email(
            FromEmailAddress=sender,
            Destination={"ToAddresses": to},
            Content={"Simple": {
                "Subject": {"Data": msg.subject, "Charset": "UTF-8"},
                "Body": {"Text": {"Data": msg.text, "Charset": "UTF-8"},
                         "Html": {"Data": msg.html, "Charset": "UTF-8"}},
            }},
        )  # fmt: skip

    return send


def deliver(mailer: Mailer | None, msg: Message, errors: dict) -> bool:
    if mailer is None:
        return False
    try:
        mailer(msg)
    except Exception as exc:  # an e-mail never stops a job
        errors[f"email:{msg.kind}"] = f"{type(exc).__name__}: {exc}"[:300]
        logger.warning("e-mail %s not sent: %s", msg.kind, exc)
        return False
    logger.info("e-mail sent: %s", msg.subject)
    return True


def sample(kind: str) -> tuple[Event, dict[str, Airport]]:
    """A made-up alert for the test e-mail (``python -m app.notify --test``)."""
    from datetime import UTC, timedelta

    from app.detection.models import Evidence

    now = datetime.now(UTC)
    airports = {
        "LEBL": Airport("LEBL", "BCN", "Barcelona", 41.297, 2.078),
        "LEPA": Airport("LEPA", "PMI", "Palma de Mallorca", 39.552, 2.739),
        "LEVC": Airport("LEVC", "VLC", "Valencia", 39.489, -0.482),
    }
    holding = kind == "holding"
    event = Event(
        callsign="VLG3000", flight_number="VY3000", origin_icao="LEBL",
        planned_destination_icao="LEPA", state=State.CONFIRMED if kind == "confirmed"
        else State.POSSIBLE, kind=Kind.HOLDING if holding else Kind.DIVERSION,
        opened_at=now - timedelta(minutes=6), last_data_at=now,
        airport_icao=None if holding else "LEVC",
        basis=Basis.PROVIDER if kind == "confirmed" else Basis.INFERRED,
        confidence=0.95 if kind == "confirmed" else 0.4 if holding else 0.65,
        icao24="3443d1", confirmed_at=now if kind == "confirmed" else None,
        evidence=(Evidence("test", now, "TEST e-mail: this alert is made up"),),
    )  # fmt: skip
    return event, airports


def main(argv: list[str] | None = None) -> None:
    """Sends the three alert e-mails with a made-up flight, to check SES end to end."""
    import argparse

    from app.config import get_settings

    parser = argparse.ArgumentParser(description="Alert e-mails (B29)")
    parser.add_argument("--test", action="store_true", help="send the three test e-mails")
    args = parser.parse_args(argv)
    if not args.test:
        parser.print_help()
        return
    settings = get_settings()
    mailer = ses_mailer(settings)
    if mailer is None:
        raise SystemExit("E-mails are off: ALERT_EMAIL_TO and ALERT_EMAIL_FROM are not set.")
    for kind in ("possible", "holding", "confirmed"):
        event, airports = sample(kind)
        msg = build(kind, event, airports, dashboard_url=settings.dashboard_url)
        msg = Message(msg.kind, "[TEST] " + msg.subject, msg.text, msg.html)
        errors: dict = {}
        ok = deliver(mailer, msg, errors)
        print(f"{kind:9} {'sent' if ok else 'FAILED: ' + next(iter(errors.values()))}")


if __name__ == "__main__":
    main()
