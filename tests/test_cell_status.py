"""B13 phases 2-3: testing cells with Wingbits, validating, and collecting where it adds."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app import cycle
from app.config import Settings
from app.coverage import grid, plan, status
from app.coverage.footprint import ScopeCell
from app.sources.factory import build_sources
from app.sources.models import AircraftState
from app.storage import db
from app.storage.tables import CellStatusRow, CycleRow
from tests.test_cycle import env, vector  # noqa: F401  (fixture)
from tests.test_detection import BCN, fly
from tests.test_opensky import TOKEN_PATH

T = datetime(2026, 11, 29, 18, 0, tzinfo=UTC)
CAXIAS = (-29.2, -51.18)
CELL = grid.cell_of(*CAXIAS)


def s(hexid, callsign, lat=CAXIAS[0], lon=CAXIAS[1], alt=20000, src="opensky"):
    return AircraftState(src, hexid, callsign, lat, lon, T, alt == 0, altitude_ft=alt)


def test_classify_the_three_answers_and_the_quiet_hour():
    os_ = [s("a", "TAM3154")]
    wb = [s("a", "TAM3154", src="wingbits"), s("b", "AZU2732", alt=0, src="wingbits")]
    r = status.classify(CELL, os_, wb, ["AZU", "TAM"], 50)
    assert r.candidate == "wingbits_adds" and r.monitored_only_wingbits == 1
    assert r.low_only_wingbits == 1
    r = status.classify(CELL, os_, [s("a", "TAM3154", src="wingbits")], ["AZU"], 50)
    assert r.candidate == "opensky_covers"
    assert status.classify(CELL, [], [], ["AZU"], 50).candidate is None  # quiet hour
    assert status.classify(CELL, [], [], ["AZU"], 0).candidate == "unseen"
    far = [s("z", "AZU1", lat=10, lon=10, src="wingbits")]  # outside the cell: ignored
    assert status.classify(CELL, [], far, ["AZU"], 0).candidate == "unseen"


def test_three_agreeing_tests_change_the_status_and_set_the_next_test():
    st = status.CellState()
    adds = status.TestResult("wingbits_adds", 1, 2, 1, 0, 1, 0, 1, 1, 0)
    covers = status.TestResult("opensky_covers", 2, 2, 2, 0, 0, 0, 0, 2, 0)
    st, nxt = status.apply(st, adds, T)
    st, nxt = status.apply(st, adds, T)
    assert st.status == "unknown" and nxt == T + timedelta(minutes=10)
    st, nxt = status.apply(st, adds, T)
    assert st.status == "wingbits_adds" and nxt == T + timedelta(hours=24)
    st, _ = status.apply(st, covers, T)  # one different answer does not flip it
    st, _ = status.apply(st, status.TestResult(None, 0, 0, 0, 0, 0, 0, 0, 0, 0), T)
    assert st.status == "wingbits_adds" and st.streak == 1 and st.tests == 5


def row(cell, routes=20, seen=0.0):
    return ScopeCell(cell, routes, seen, (), ("AZU",), "planned")


class St:
    def __init__(self, status, candidate=None, next_at=None):
        self.status, self.candidate, self.next_test_at = status, candidate, next_at


def test_plan_collects_validated_cells_and_probes_the_most_suspicious_first():
    a, b, c, d = "r1c1", "r1c2", "r1c3", "r1c4"
    rows = [row(a), row(b, seen=40), row(c), row(d)]
    stats = {
        a: St("wingbits_adds", "wingbits_adds", T + timedelta(hours=5)),
        b: St("wingbits_adds", "wingbits_adds", T + timedelta(hours=5)),
        c: St("opensky_covers", "opensky_covers", T - timedelta(minutes=1)),
    }
    assert plan.collect_cells(rows, stats) == [b, a]  # most flights first
    assert plan.probe_cells(rows, stats, {c: {"lost_low": 3}}, T) == [d, c]  # never tested first
    assert plan.learning(rows, stats)
    assert plan.pace(15000, 30000, datetime(2026, 11, 16, tzinfo=UTC)) == 1.0


def test_the_cycle_tests_cells_and_after_three_agreeing_answers_collects_them(env, api):  # noqa: F811
    p = fly((41.45, -0.2), BCN, 1)[0]
    bcn = grid.cell_of(p.latitude, p.longitude)
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    api.add("GET", "/api/states/all", {"states": [vector(p)]})
    api.add("GET", "/v1/account/usage", {"monthlyUsed": 0, "monthlyLimit": 30000,
                                         "features": {"geoQueryMaxNm": 150}})  # fmt: skip
    # Wingbits sees a Vueling flight OpenSky does not, in the same cell.
    api.add("POST", "/v1/flights", [{"alias": bcn, "data": [
        {"h": "e4a1b2", "f": "VLG9", "la": p.latitude + 0.01, "lo": p.longitude, "ab": 5000,
         "ra": p.observed_at.isoformat(), "og": False}]}])  # fmt: skip
    settings = Settings(_env_file=None, run_mode="live", opensky_client_id="id",
                        opensky_client_secret="s", wingbits_api_key="w",
                        scope_min_routes=1)  # fmt: skip
    sources = build_sources(settings, transport=api.transport)
    state = cycle.CycleState()
    for i in range(4):  # a cell is tested again 10 minutes after an unconfirmed answer
        cycle.run_once(settings, sources, state, p.observed_at + timedelta(minutes=10 * i))

    with db.session_scope() as ses:
        st = ses.get(CellStatusRow, bcn)
        assert st.status == "wingbits_adds" and st.tests >= 3
        last = ses.scalars(select(CycleRow).order_by(CycleRow.started_at.desc())).first()
        assert last.coverage["collect"] >= 1  # now collected every 2 minutes
    posts = [r for r in api.requests if r.url.path == "/v1/flights"]
    assert all(len(api.body(api.requests.index(r))) <= 80 for r in posts)
    assert all(
        b["w"] <= 150 and b["h"] <= 150 for r in posts for b in api.body(api.requests.index(r))
    )
