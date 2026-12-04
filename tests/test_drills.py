"""Tests: Day 4 failure drills -- degraded-condition evals.

Rules under test:
- Drill definitions are exactly the three bounded drills, each with a
  description, fleet config, drone availability, and event kind.
- Fleet exclusion removes only the named station's ground units; unit IDs
  stay per-station (no renumbering); drones are unaffected.
- The bridge-out drill injects the same 10 directed edges as the Day 3
  seed-0 branch, at tick 60, in every scenario.
- Drills run both policies over the same seeds and record drill metadata;
  the no-drones drill never dispatches a drone under either policy.
- Real-router drill runs are kept to n=1 (each run is ~8 s); the full
  50-seed drill numbers live in evals/drill-*-50.json, not in the suite.
"""
import json
import os

import pytest

from src.agents import AgentTeam
from src.drills import (
    BRIDGE_TICK, CLOSED_STATION, DRILLS, drill_extra_events, run_drill,
)
from src.harness import run_scenario
from src.policies import GreedyBaseline
from src.scenarios import STATIONS, build_fleet, generate_scenario
from src.sim import Event

DATA = os.path.join(os.path.dirname(__file__), "..", "data", "osm_downtown.json")


def test_drills_are_exactly_the_three_bounded_drills():
    assert set(DRILLS) == {"station-closed", "no-drones", "bridge-out"}
    for name, definition in DRILLS.items():
        assert definition["description"]
        assert set(definition) == {
            "description", "fleet_kwargs", "with_drones",
            "extra_events_kind",
        }


def test_closed_station_is_central_and_not_a_drone_base():
    assert CLOSED_STATION == "SAFD Station 3"
    assert CLOSED_STATION in [s[0] for s in STATIONS]
    assert CLOSED_STATION not in ("SAFD Station 1", "SAFD Station 6")


def test_fleet_exclusion_removes_only_that_station():
    fleet = build_fleet(exclude_stations=(CLOSED_STATION,))
    assert len(fleet) == 14  # 12 ground + 2 drones
    ids = {u.id for u in fleet}
    assert "ENG-02" not in ids and "MED-02" not in ids  # Station 3's units
    assert "ENG-03" in ids  # Station 4 keeps its units (IDs are positional)
    assert "ENG-04" in ids and "MED-04" in ids  # no renumbering
    assert "DRONE-01" in ids and "DRONE-02" in ids  # drones unaffected
    assert all(u.home_name != CLOSED_STATION for u in fleet
               if u.kind != "drone")


def test_fleet_exclusion_unknown_name_changes_nothing():
    assert len(build_fleet(exclude_stations=("No Such Station",))) == 16


def test_fleet_exclusion_all_stations_leaves_only_drones():
    names = tuple(s[0] for s in STATIONS)
    fleet = build_fleet(exclude_stations=names)
    assert len(fleet) == 2
    assert all(u.kind == "drone" for u in fleet)


def test_drill_extra_events_none_is_empty():
    assert drill_extra_events(None, DATA) == []


def test_drill_extra_events_bridge_is_the_day3_closure():
    events = drill_extra_events("bridge", DATA)
    assert len(events) == 1
    event = events[0]
    assert isinstance(event, Event)
    assert event.kind == "road_closure"
    assert event.tick == BRIDGE_TICK == 60
    assert len(event.payload["edges"]) == 10


def test_drill_extra_events_unknown_kind_raises():
    with pytest.raises(ValueError):
        drill_extra_events("meteor-strike", DATA)


def test_run_drill_unknown_name_raises():
    with pytest.raises(ValueError):
        run_drill("alien-invasion", n=1)


def test_run_drill_station_closed_n1(tmp_path):
    out = tmp_path / "drill.json"
    res = run_drill("station-closed", n=1, out_path=str(out))
    assert res["drill"] == "station-closed"
    assert CLOSED_STATION in res["drill_description"]
    assert res["fleet_kwargs"] == {"exclude_stations": (CLOSED_STATION,)}
    assert res["with_drones"] is True
    assert set(res["policies"]) == {"baseline-greedy", "agents-coordinated"}
    for data in res["policies"].values():
        assert data["aggregate"]["runs"] == 1
        assert data["aggregate"]["incidents"] == 6
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["drill"] == "station-closed"
    # JSON turns the tuple into a list; the fleet config survives the trip.
    assert saved["fleet_kwargs"] == {"exclude_stations": [CLOSED_STATION]}


def test_run_drill_no_drones_never_dispatches_a_drone():
    res = run_drill("no-drones", n=1)
    assert res["with_drones"] is False
    assert res["extra_events"] == []
    for data in res["policies"].values():
        for run in data["runs"]:
            assert run["drone_dispatches"] == 0
            assert run["surveyed"] == 0
            assert run["surveys_completed"] == 0


def test_run_drill_bridge_out_records_the_closure():
    res = run_drill("bridge-out", n=1)
    assert res["with_drones"] is True
    assert res["extra_events"] == [{"kind": "road_closure", "tick": 60}]
    for data in res["policies"].values():
        assert data["aggregate"]["runs"] == 1


def test_run_drill_is_deterministic():
    a = run_drill("station-closed", n=1)
    b = run_drill("station-closed", n=1)
    assert a["policies"] == b["policies"]


def test_run_scenario_honours_fleet_kwargs():
    scenario = generate_scenario(0, n_incidents=2, duration_min=10)
    m = run_scenario(DATA, scenario, GreedyBaseline(),
                     fleet_kwargs={"exclude_stations": (CLOSED_STATION,)})
    assert m["incidents"] == 2
    assert m["policy"] == "baseline-greedy"


def test_run_scenario_honours_extra_events():
    scenario = generate_scenario(0, n_incidents=2, duration_min=10)
    events = drill_extra_events("bridge", DATA)
    m = run_scenario(DATA, scenario, GreedyBaseline(), extra_events=events)
    assert m["incidents"] == 2
    assert m["policy"] == "baseline-greedy"
