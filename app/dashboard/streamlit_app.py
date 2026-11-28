"""Painel do monitor (Streamlit). Consome a API; nunca acessa o banco diretamente.

Telas (Q16 a Q21): contador de voos acompanhados, lista de alertas ativos com mapa ao lado,
detalhe com a trilha no mapa e a linha do tempo, e histórico com filtro por data e companhia.
Atualiza sozinho a cada 1 minuto. Horários em UTC (D23).
"""

from datetime import UTC, date, datetime, timedelta

import httpx
import pandas as pd
import pydeck as pdk
import streamlit as st

from app.core.config import get_settings

STALE_AFTER_MIN = 30  # Q18: destaca o alerta sem dado novo há mais de 30 min

STATE = {
    "possible": "Possível",
    "confirmed": "Confirmada",
    "landed": "Pouso detectado",
    "closed": "Encerrada",
}
TYPE = {"diversion": "Diversão", "return_to_origin": "Retorno à origem"}
BAND = {"baixa": "baixa", "media": "média", "alta": "alta"}
CLOSURE = {
    "post_landing_window_elapsed": "30 min após o pouso",
    "dismissed": "Descartado",
    "no_landing_reported": "Sem pouso informado",
}
EVIDENCE = {
    "provider_diversion_status": "Provedor marcou diversão",
    "provider_destination_change": "Provedor mudou o destino",
    "trajectory_heading": "Trajetória",
    "approach_to_airport": "No solo junto ao aeroporto",
    "holding_pattern": "Espera",
    "flight_plan_alternate": "Alternado do plano de voo",
    "landing_reported": "Pouso informado pelo provedor",
}

COLOR_CONFIRMED = [200, 60, 40]
COLOR_ESTIMATED = [230, 150, 20]
COLOR_PLANNED = [70, 110, 160]
COLOR_TRACK = [40, 90, 200]

st.set_page_config(page_title="Monitor de diversões", page_icon="✈️", layout="wide")
API = get_settings().api_base_url


# --- Acesso à API -----------------------------------------------------------------------


def api_get(path: str, **params):
    response = httpx.get(f"{API}{path}", params=params, timeout=10)
    response.raise_for_status()
    return response.json()


# --- Formatação ----------------------------------------------------------------------------


def parse_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def hhmm(value: str | None) -> str:
    dt = parse_dt(value)
    return dt.astimezone(UTC).strftime("%d/%m %H:%M") if dt else "—"


def minutes_ago(value: str | None, now: datetime) -> int | None:
    dt = parse_dt(value)
    return int((now - dt).total_seconds() // 60) if dt else None


def airport_label(a: dict | None) -> str:
    if not a:
        return "—"
    return f"{a['icao']} ({a['iata']})" if a.get("iata") else a["icao"]


def candidate_label(alert: dict) -> str:
    """Nunca apresenta um aeroporto estimado como confirmado."""
    if not alert["candidate_airport"]:
        return "—"
    tag = "confirmado" if alert["candidate_confirmed"] else "estimado"
    return f"{airport_label(alert['candidate_airport'])} · {tag}"


def confidence_label(alert: dict) -> str:
    if alert["candidate_confirmed"]:
        return "—"
    band = BAND.get(alert["confidence_band"] or "", "—")
    return f"{band} ({alert['confidence']:.2f})" if alert["confidence"] is not None else band


def short(a: dict | None) -> str:
    return (a.get("iata") or a["icao"]) if a else "—"


def flight_label(alert: dict) -> str:
    return f"{alert['airline_code']} {alert['flight_number']}"


# --- Mapas -----------------------------------------------------------------------------------


def deck(layers: list, points: list[tuple[float, float]]) -> pdk.Deck:
    if points:
        lat = sum(p[0] for p in points) / len(points)
        lon = sum(p[1] for p in points) / len(points)
        spread = max(
            max(p[0] for p in points) - min(p[0] for p in points),
            max(p[1] for p in points) - min(p[1] for p in points),
        )
        zoom = 7 if spread < 2 else 6 if spread < 5 else 4 if spread < 15 else 2
    else:
        lat, lon, zoom = 41.3, 2.1, 5
    return pdk.Deck(
        layers=layers,
        initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=zoom),
        map_provider="carto",
        map_style=pdk.map_styles.CARTO_LIGHT,
        tooltip={"text": "{label}"},
    )


def airport_points(alerts: list[dict]) -> list[dict]:
    rows = []
    for a in alerts:
        if a["candidate_airport"]:
            c = a["candidate_airport"]
            rows.append(
                {
                    "lat": c["latitude"],
                    "lon": c["longitude"],
                    "color": COLOR_CONFIRMED if a["candidate_confirmed"] else COLOR_ESTIMATED,
                    "label": f"{flight_label(a)} → {candidate_label(a)}",
                }
            )
        if a["planned_destination"]:
            p = a["planned_destination"]
            rows.append(
                {
                    "lat": p["latitude"],
                    "lon": p["longitude"],
                    "color": COLOR_PLANNED,
                    "label": f"{flight_label(a)}: destino planejado {airport_label(p)}",
                }
            )
    return rows


def overview_map(alerts: list[dict]) -> pdk.Deck:
    planes = [
        {
            "lat": a["position"]["latitude"],
            "lon": a["position"]["longitude"],
            "label": f"{flight_label(a)} · {STATE[a['state']]}",
        }
        for a in alerts
        if a["position"]
    ]
    lines = [
        {
            "from": [a["position"]["longitude"], a["position"]["latitude"]],
            "to": [a["candidate_airport"]["longitude"], a["candidate_airport"]["latitude"]],
            "color": COLOR_CONFIRMED if a["candidate_confirmed"] else COLOR_ESTIMATED,
            "label": f"{flight_label(a)} → {candidate_label(a)}",
        }
        for a in alerts
        if a["position"] and a["candidate_airport"]
    ]
    airports = airport_points(alerts)
    layers = [
        pdk.Layer(
            "LineLayer",
            lines,
            get_source_position="from",
            get_target_position="to",
            get_color="color",
            get_width=2,
            pickable=True,
        ),
        pdk.Layer(
            "ScatterplotLayer",
            airports,
            get_position="[lon, lat]",
            get_fill_color="color",
            get_radius=6000,
            radius_min_pixels=5,
            pickable=True,
        ),
        pdk.Layer(
            "ScatterplotLayer",
            planes,
            get_position="[lon, lat]",
            get_fill_color=[20, 20, 20],
            get_radius=3000,
            radius_min_pixels=4,
            pickable=True,
        ),
    ]
    points = [(p["lat"], p["lon"]) for p in planes + airports]
    return deck(layers, points)


def detail_map(detail: dict) -> pdk.Deck:
    path = [[p["longitude"], p["latitude"]] for p in detail["track"]]
    airports = airport_points([detail])
    o = detail["origin"]
    airports.append(
        {
            "lat": o["latitude"],
            "lon": o["longitude"],
            "color": [120, 120, 120],
            "label": f"Origem {airport_label(o)}",
        }
    )
    layers = [
        pdk.Layer(
            "PathLayer",
            [{"path": path, "label": f"Trilha de {flight_label(detail)}"}],
            get_path="path",
            get_color=COLOR_TRACK,
            width_min_pixels=3,
            pickable=True,
        ),
        pdk.Layer(
            "ScatterplotLayer",
            airports,
            get_position="[lon, lat]",
            get_fill_color="color",
            get_radius=5000,
            radius_min_pixels=6,
            pickable=True,
        ),
    ]
    points = [(p[1], p[0]) for p in path] + [(a["lat"], a["lon"]) for a in airports]
    return deck(layers, points)


# --- Telas --------------------------------------------------------------------------------


def header(summary: dict, now: datetime) -> None:
    c1, c2, c3 = st.columns(3)
    c1.metric("Voos acompanhados", summary["flights_tracked"])
    c2.metric("Alertas ativos", summary["active_alerts"])
    ago = minutes_ago(summary["last_cycle_at"], now)
    c3.metric(
        "Último ciclo",
        f"há {ago} min" if ago is not None else "nenhum ainda",
        help=f"{hhmm(summary['last_cycle_at'])} UTC" if summary["last_cycle_at"] else None,
    )


def active_table(alerts: list[dict], now: datetime) -> pd.DataFrame:
    rows = []
    for a in alerts:
        ago = minutes_ago(a["last_data_at"], now)
        rows.append(
            {
                "Voo": flight_label(a),
                "Rota": f"{short(a['origin'])} → {short(a['planned_destination'])}",
                "Estado": STATE[a["state"]],
                "Indo para": candidate_label(a),
                "Confiança": confidence_label(a),
                "Atualizado": f"há {ago} min" if ago is not None else "—",
                "_stale": ago is not None and ago > STALE_AFTER_MIN,
            }
        )
    return pd.DataFrame(rows)


def show_detail(alert_id: str, now: datetime) -> None:
    detail = api_get(f"/alerts/{alert_id}")
    st.subheader(f"{flight_label(detail)} · {STATE[detail['state']]}")
    ago = minutes_ago(detail["last_data_at"], now)
    if ago is not None and ago > STALE_AFTER_MIN and detail["status"] == "active":
        st.warning(f"Atualizado há {ago} min: o dado deste voo pode estar velho.")
    left, right = st.columns([3, 2])
    with left:
        st.pydeck_chart(detail_map(detail), height=420)
        st.caption(
            "Azul: trilha. Vermelho: aeroporto confirmado. Laranja: aeroporto estimado. "
            "Azul-escuro: destino planejado. Cinza: origem."
        )
    with right:
        st.markdown(
            f"**Rota planejada:** {airport_label(detail['origin'])} → "
            f"{airport_label(detail['planned_destination'])}  \n"
            f"**Indo para:** {candidate_label(detail)}  \n"
            f"**Confiança:** {confidence_label(detail)}  \n"
            f"**Detectado:** {hhmm(detail['detected_at'])} UTC  \n"
            f"**Pouso:** {airport_label(detail['actual_landing_airport'])} "
            f"{hhmm(detail['actual_landing_at']) + ' UTC' if detail['actual_landing_at'] else ''}"
            f"  \n**Sai da lista:** "
            f"{hhmm(detail['closes_at']) + ' UTC' if detail['closes_at'] else 'após o pouso'}"
        )
        st.markdown("**Linha do tempo**")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Quando (UTC)": hhmm(c["changed_at"]),
                        "Estado": STATE[c["to_state"]],
                        "Aeroporto": (
                            f"{c['candidate_icao']} · "
                            f"{'confirmado' if c['candidate_confirmed'] else 'estimado'}"
                            if c["candidate_icao"]
                            else "—"
                        ),
                        "Motivo": c["reason"],
                    }
                    for c in detail["timeline"]
                ]
            ),
            hide_index=True,
            width="stretch",
        )
        with st.expander("Evidências"):
            for e in detail["evidence"]:
                st.markdown(
                    f"- {hhmm(e['observed_at'])} · {EVIDENCE.get(e['kind'], e['kind'])}: "
                    f"{e['description']}"
                )


@st.fragment(run_every="60s")
def live_view() -> None:
    now = datetime.now(UTC)
    try:
        summary = api_get("/summary")
        active = api_get("/alerts", status="active")
    except httpx.HTTPError as exc:
        st.error(f"Não consegui falar com a API em {API}: {exc}")
        return
    header(summary, now)
    st.divider()
    if not active:
        st.info("Nenhum alerta ativo agora. O painel atualiza sozinho a cada 1 minuto.")
        return
    left, right = st.columns([3, 2])
    table = active_table(active, now)
    with left:
        styled = table.drop(columns="_stale").style.apply(
            lambda row: [
                "background-color: #fde2c8; font-weight: 600"
                if table.loc[row.name, "_stale"] and col == "Atualizado"
                else ""
                for col in row.index
            ],
            axis=1,
        )
        picked = st.dataframe(
            styled,
            hide_index=True,
            width="stretch",
            on_select="rerun",
            selection_mode="single-row",
            key="active_table",
        )
        st.caption(
            "Clique numa linha para ver o detalhe. Laranja: sem dado novo há mais de 30 min."
        )
    with right:
        st.pydeck_chart(overview_map(active), height=360)
    rows = picked.selection.rows if picked else []
    if rows:
        st.divider()
        show_detail(active[rows[0]]["id"], now)


def history_view() -> None:
    c1, c2, c3 = st.columns(3)
    today = date.today()
    start = c1.date_input("De", today - timedelta(days=30), format="DD/MM/YYYY")
    end = c2.date_input("Até", today, format="DD/MM/YYYY")
    airline = c3.text_input("Companhia (código ICAO)", "", placeholder="VLG")
    try:
        closed = api_get(
            "/alerts",
            status="closed",
            date_from=start.isoformat(),
            date_to=end.isoformat(),
            **({"airline": airline} if airline else {}),
        )
    except httpx.HTTPError as exc:
        st.error(f"Não consegui falar com a API em {API}: {exc}")
        return
    if not closed:
        st.info("Nenhum alerta encerrado nesse período.")
        return
    table = pd.DataFrame(
        [
            {
                "Voo": flight_label(a),
                "Data": a["operational_date"],
                "Rota planejada": f"{airport_label(a['origin'])} → "
                f"{airport_label(a['planned_destination'])}",
                "Tipo": TYPE.get(a["event_type"], a["event_type"]),
                "Pousou em": airport_label(a["actual_landing_airport"]),
                "Último aeroporto": candidate_label(a),
                "Aberto (UTC)": hhmm(a["opened_at"]),
                "Encerrado (UTC)": hhmm(a["closed_at"]),
                "Motivo": CLOSURE.get(a["closure_reason"] or "", a["closure_reason"]),
            }
            for a in closed
        ]
    )
    picked = st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
        key="history_table",
    )
    st.caption(f"{len(closed)} alertas encerrados. Clique numa linha para ver o detalhe.")
    rows = picked.selection.rows if picked else []
    if rows:
        st.divider()
        show_detail(closed[rows[0]]["id"], datetime.now(UTC))


st.title("✈️ Monitor de diversões")
tab_active, tab_history = st.tabs(["Alertas ativos", "Histórico"])
with tab_active:
    live_view()
with tab_history:
    history_view()
