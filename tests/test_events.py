"""Tests: Day 3 event injection -- branch events, version bumps, and the
pre-computed branch replays the frontend injects at T+5:00.

The branch docs are recorded once (module scope, ~10 s per full run) and
shared: base + bridge + casualties + weather under the agents policy.
"""
import json
import os

import pytest

from src.replay import (
    INJECT_TICK, POLICIES, branch_events, bridge_edges, record,
)
from src.routing import Router
from src.scenarios import STATIONS, build_fleet, generate_scenario
from src.sim import Event, World

DATA = os.path.join(os.path.dirname(__file__), "..", "data", "osm_downtown.json")
FRONTEND = os.path.join(os.path.dirname(__file__), "..", "frontend")
TICK_S = 5


@pytest.fixture(scope="module")
def real_router():
    return Router(DATA)


@pytest.fixture(scope="module")
def branch_docs():
    """Base + 3 branch replay docs, agents policy, seed 0.

    A FRESH Router per run: the bridge branch closes edges on the router,
    and a shared router would leak the closure into the later runs
    (casualties/weather would inherit a closed bridge -- the CLI is safe
    because it is one run per process)."""
    scenario = generate_scenario(0)
    docs = {"base": record(POLICIES["agents"](), scenario, Router(DATA))}
    for kind in ("bridge", "casualties", "weather"):
        events, injected = branch_events(0, kind, INJECT_TICK, DATA)
        docs[kind] = record(POLICIES["agents"](), scenario, Router(DATA),
                            events=events, injected=injected)
    return docs


def _committed(name):
    with open(os.path.join(FRONTEND, name), encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- version
def test_road_closure_event_bumps_version(real_router):
    w = World(real_router, build_fleet(), seed=0)
    assert w.version == 0
    w.inject(Event(0, "road_closure", {"edges": [(1, 2), (2, 1)]}))
    w.step()
    assert w.version == 1


def test_weather_event_bumps_version(real_router):
    w = World(real_router, build_fleet(), seed=0)
    assert w.version == 0
    w.inject(Event(0, "weather", {"speed_factor": 0.6}))
    w.step()
    assert w.version == 1
    assert w.speed_factor == 0.6


def test_casualties_event_bumps_version(real_router):
    w = World(real_router, build_fleet(), seed=0)
    inc = w.add_incident("medical", 29.4257, -98.4861, "Shooting In Progress",
                         21, ["medic", "engine"], 600, 1)
    before = w.version
    assert before >= 1  # incident creation itself bumps the version
    w.inject(Event(w.tick, "casualties",
                   {"incident_id": inc.id,
                    "units_needed": ["medic", "engine", "medic"],
                    "on_scene_s": 900}))
    w.step()
    assert w.version == before + 1


def test_incident_event_bumps_version(real_router):
    w = World(real_router, build_fleet(), seed=0)
    assert w.version == 0
    w.inject(Event(0, "incident",
                   {"category": "crash", "lat": 29.4257, "lon": -98.4861,
                    "sapd_problem": "Accident Major", "hour": 14,
                    "units_needed": ["engine"], "on_scene_s": 600,
                    "severity": 2}))
    w.step()
    assert w.version == 1
    assert len(w.incidents) == 1


# ------------------------------------------------------------ branch_events
def test_branch_events_deterministic():
    for kind in ("bridge", "casualties", "weather"):
        ev1, inj1 = branch_events(0, kind, INJECT_TICK, DATA)
        ev2, inj2 = branch_events(0, kind, INJECT_TICK, DATA)
        assert [(e.tick, e.kind, e.payload) for e in ev1] == \
               [(e.tick, e.kind, e.payload) for e in ev2]
        assert inj1 == inj2


def test_branch_events_inject_at_tick_60():
    for kind in ("bridge", "casualties", "weather"):
        events, injected = branch_events(0, kind, INJECT_TICK, DATA)
        assert all(e.tick == 60 for e in events)
        assert injected[0]["tick"] == 60
        assert injected[0]["t"] == 300


def test_branch_events_unknown_kind_raises():
    with pytest.raises(ValueError, match="unknown branch event kind"):
        branch_events(0, "meteor_strike", INJECT_TICK, DATA)


def test_bridge_edges_are_ten_directed_edges_with_polyline():
    edges, polyline = bridge_edges(DATA)
    assert len(edges) == 10
    assert all(isinstance(e, tuple) and len(e) == 2 for e in edges)
    # Both directions of every segment are present.
    assert all((b, a) in edges for (a, b) in edges)
    assert len(polyline) >= 2
    for lat, lon in polyline:
        assert 29.40 <= lat <= 29.46
        assert -98.53 <= lon <= -98.45


def test_casualties_branch_targets_worst_active_incident():
    scenario = generate_scenario(0)
    spec = scenario.incidents[1]  # INC-0001, medical sev 1
    events, injected = branch_events(0, "casualties", INJECT_TICK, DATA)
    assert len(events) == 1
    ev = events[0]
    assert ev.kind == "casualties"
    assert ev.payload["incident_id"] == "INC-0001"
    assert ev.payload["units_needed"] == list(spec["units_needed"]) + ["medic"]
    assert ev.payload["on_scene_s"] == spec["on_scene_s"] + 300
    assert injected[0]["incident_id"] == "INC-0001"


def test_weather_branch_is_heavy_rain():
    events, injected = branch_events(0, "weather", INJECT_TICK, DATA)
    assert events[0].kind == "weather"
    assert events[0].payload["speed_factor"] == 0.6
    assert "heavy rain" in injected[0]["label"].lower()


# ------------------------------------------------------- bridge connectivity
def test_bridge_closure_keeps_every_station_routed():
    """Closing the N New Braunfels Ave bridge must not strand anyone:
    all 7 stations still route to all 6 seed-0 incident locations."""
    router = Router(DATA)
    scenario = generate_scenario(0)
    edges, _ = bridge_edges(DATA)
    for u, v in edges:
        router.close_edge(u, v)
    for name, slat, slon in STATIONS:
        for spec in scenario.incidents:
            route = router.route(slat, slon,
                                 spec["lat"], spec["lon"])
            assert route is not None, f"{name} -> {spec}"
            assert route["seconds"] > 0


# ------------------------------------------------------------- branch docs
def test_branch_doc_contract(branch_docs):
    for kind in ("bridge", "casualties", "weather"):
        doc = branch_docs[kind]
        assert doc["seed"] == 0
        assert doc["policy"] == "AgentTeam"
        assert doc["n_incidents"] == 6
        assert len(doc["ticks"]) > 0
        # The frontend event feed.
        assert isinstance(doc["events"], list) and len(doc["events"]) > 0
        for entry in doc["events"]:
            assert {"t", "tick", "kind", "text"} <= set(entry)
        # The branch marker the frontend shows.
        assert len(doc["injected"]) == 1
        inj = doc["injected"][0]
        assert inj["kind"] == kind
        assert inj["tick"] == 60
        assert inj["label"] and inj["detail"]
    assert branch_docs["bridge"]["injected"][0]["bridge_polyline"]


def test_branch_prefix_identical_to_base(branch_docs):
    """Ticks before the injection (t < 300 s) are the same run."""
    base = branch_docs["base"]["ticks"]
    for kind in ("bridge", "casualties", "weather"):
        ticks = branch_docs[kind]["ticks"]
        # Branches may run LONGER than base (slower travel / reroutes take
        # more ticks to clear); only the pre-injection prefix must match.
        assert len(ticks) >= 59
        for i in range(59):  # indices 0..58 == ticks 1..59, t = 5..295 s
            assert ticks[i] == base[i], f"{kind} diverges at index {i}"


def test_bridge_and_casualties_prefix_includes_injection_tick(branch_docs):
    """Bridge/casualties change nothing at the injection tick itself --
    only later ticks show the replan. (Weather diverges at tick 60:
    the slowdown applies during that tick's movement.)"""
    base = branch_docs["base"]["ticks"]
    for kind in ("bridge", "casualties"):
        assert branch_docs[kind]["ticks"][59] == base[59], kind


def test_branch_feed_records_the_injection(branch_docs):
    kinds = {"bridge": "roads_closed", "casualties": "casualties_updated",
             "weather": "weather"}
    for kind, feed_kind in kinds.items():
        feed = branch_docs[kind]["events"]
        assert any(e["kind"] == "event" and e["tick"] == 60 for e in feed), kind
        assert any(e["kind"] == feed_kind and e["tick"] == 60 for e in feed), kind


def test_branch_metrics_differ_from_base(branch_docs):
    base = branch_docs["base"]["metrics"]
    assert base["mean_response_s"] == pytest.approx(158.3, abs=0.5)
    assert base["coverage_300s"] == pytest.approx(1.0)
    bridge = branch_docs["bridge"]["metrics"]
    assert bridge["mean_response_s"] == pytest.approx(165.0, abs=0.5)
    assert bridge["coverage_300s"] == pytest.approx(0.833, abs=0.01)
    casualties = branch_docs["casualties"]["metrics"]
    assert casualties["mean_response_s"] < base["mean_response_s"]
    weather = branch_docs["weather"]["metrics"]
    assert weather["mean_response_s"] > base["mean_response_s"] + 50
    assert weather["coverage_300s"] < base["coverage_300s"]


def test_bridge_branch_delays_inc0005_first_response(branch_docs):
    """The tick-235 dispatch to INC-0005 crosses the bridge; closing it
    pushes first response 300 s -> 340 s."""
    def response(doc, inc_id):
        last = doc["ticks"][-1]["incidents"]
        return next(i["response_s"] for i in last if i["id"] == inc_id)
    assert response(branch_docs["base"], "INC-0005") == pytest.approx(300, abs=5)
    assert response(branch_docs["bridge"], "INC-0005") == pytest.approx(340, abs=5)


def test_casualties_branch_retasks_a_medic_to_inc0001(branch_docs):
    """The retriage dispatches MED-01 to INC-0001 (ETA 146.3s).

    It shows in the snapshot AFTER the injection tick: the event bumps
    world.version during step 60, and policy.decide() re-runs at the top
    of the next iteration -- a one-tick decide lag, by design."""
    snap = branch_docs["casualties"]["ticks"][60]  # t = 305 s
    med01 = next(u for u in snap["units"] if u["id"] == "MED-01")
    assert med01["status"] == "enroute"
    assert med01["incident_id"] == "INC-0001"
    # And it was still idle at the injection tick itself.
    before = branch_docs["casualties"]["ticks"][59]["units"]
    assert next(u for u in before if u["id"] == "MED-01")["incident_id"] is None


def test_committed_branch_files_match_fresh_run(branch_docs):
    """The JSONs the frontend actually serves carry the same measured
    outcomes as a fresh run of this code -- no stale files on Pages."""
    files = {"base": "replay-seed0-agents.json",
             "bridge": "replay-seed0-agents-bridge.json",
             "casualties": "replay-seed0-agents-casualties.json",
             "weather": "replay-seed0-agents-weather.json"}
    for kind, name in files.items():
        committed = _committed(name)
        fresh = branch_docs[kind]
        assert len(committed["ticks"]) == len(fresh["ticks"]), name
        for key in ("mean_response_s", "coverage_300s", "coverage_480s"):
            assert committed["metrics"][key] == pytest.approx(
                fresh["metrics"][key], abs=0.01), (name, key)
        assert committed["metrics"]["responded"] == fresh["metrics"]["responded"]
