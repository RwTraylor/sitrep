"""Tests: replay snapshots (shape + determinism)."""
import pytest

from conftest import StubRouter

from src.agents import AgentTeam
from src.policies import GreedyBaseline
from src.replay import record
from src.scenarios import generate_scenario


def test_snapshot_shape(stub_router):
    doc = record(AgentTeam(), generate_scenario(0), stub_router)
    assert doc["seed"] == 0
    assert doc["policy"] == "AgentTeam"
    assert doc["n_incidents"] == len(generate_scenario(0).incidents)
    assert len(doc["ticks"]) > 0
    first = doc["ticks"][0]
    assert first["t"] == 5  # one 5-second tick
    assert set(first) == {"t", "incidents", "units"}
    unit = first["units"][0]
    assert set(unit) == {"id", "kind", "lat", "lon", "status",
                         "incident_id", "battery_s", "turnaround_until"}
    drone = [u for u in first["units"] if u["kind"] == "drone"][0]
    assert drone["battery_s"] == 1500.0
    inc_tick = next(s for s in doc["ticks"] if s["incidents"])
    inc = inc_tick["incidents"][0]
    assert set(inc) == {"id", "lat", "lon", "category", "severity",
                        "status", "response_s", "surveyed", "surveyed_by",
                        "assigned_units"}


def test_replay_deterministic(stub_router):
    a = record(AgentTeam(), generate_scenario(3), stub_router)
    b = record(AgentTeam(), generate_scenario(3), stub_router)
    assert a == b


def test_replay_metrics_match_live_run(stub_router):
    # The replay's final metrics are the world's metrics at the end.
    doc = record(GreedyBaseline(), generate_scenario(1), stub_router)
    m = doc["metrics"]
    assert m["responded"] + m["uncovered"] == doc["n_incidents"]
    assert m["mean_response_s"] is not None
    # Ticks are 5 s apart and monotonic.
    times = [s["t"] for s in doc["ticks"]]
    assert times == sorted(times)
    assert all(b - a == 5 for a, b in zip(times, times[1:]))


def test_replay_captures_drone_survey(stub_router):
    doc = record(AgentTeam(), generate_scenario(0), stub_router)
    surveyed = [i for s in doc["ticks"] for i in s["incidents"]
                if i["surveyed"]]
    assert surveyed  # at least one incident got surveyed during the run
    assert surveyed[0]["surveyed_by"] in ("DRONE-01", "DRONE-02")


# --- Day 4 additions: branch contracts, feed formatting, record options ---

from src.replay import (
    BRANCH_EVENTS, EVENT_FEED_KINDS, POLICIES, branch_events, bridge_edges,
    event_feed, format_log_entry, snapshot,
)
from src.scenarios import build_fleet
from src.sim import Event, World


def test_branch_events_weather_payload():
    events, injected = branch_events(0, "weather")
    assert len(events) == 1
    assert events[0].kind == "weather"
    assert events[0].tick == 60
    assert events[0].payload == {"speed_factor": 0.6}
    assert "rain" in injected[0]["label"].lower()


def test_branch_events_bridge_contract():
    events, injected = branch_events(0, "bridge")
    assert len(events) == 1
    assert events[0].kind == "road_closure"
    assert len(events[0].payload["edges"]) == 10
    assert "10 directed edges" in injected[0]["detail"]
    assert injected[0]["bridge_polyline"]


def test_branch_events_casualties_targets_worst_active():
    scenario = generate_scenario(0)
    events, injected = branch_events(0, "casualties")
    assert len(events) == 1
    created = [(i, s) for i, s in enumerate(scenario.incidents)
               if s["tick"] <= 60]
    idx, spec = min(created,
                    key=lambda p: (p[1]["severity"], p[1]["tick"], p[0]))
    event = events[0]
    assert event.kind == "casualties"
    assert event.payload["incident_id"] == f"INC-{idx:04d}"
    assert event.payload["units_needed"] == list(spec["units_needed"]) + ["medic"]
    assert event.payload["on_scene_s"] == spec["on_scene_s"] + 300
    assert injected[0]["incident_id"] == f"INC-{idx:04d}"


def test_branch_events_casualties_no_active_incident_raises():
    with pytest.raises(ValueError):
        branch_events(0, "casualties", tick=-1)


def test_branch_event_kinds_are_exactly_three():
    assert BRANCH_EVENTS == ("bridge", "casualties", "weather")


def test_format_log_entry_all_feed_kinds():
    cases = {
        "incident_created": (10, "incident_created", "INC-0000", "medical"),
        "event": (10, "event", "bridge"),
        "roads_closed": (10, "roads_closed", 10),
        "weather": (10, "weather", 0.6),
        "casualties_updated": (10, "casualties_updated", "INC-0000"),
        "dispatch": (10, "dispatch", "ENG-01", "INC-0000", 123.4),
        "recall": (10, "recall", "ENG-01", "INC-0000"),
        "survey_downgrade": (10, "survey_downgrade", "INC-0000", "MED-01",
                             "medic"),
        "first_arrival": (10, "first_arrival", "INC-0000", 123.4),
        "incident_cleared": (10, "incident_cleared", "INC-0000"),
        "survey_complete": (10, "survey_complete", "INC-0000", "DRONE-01",
                            123.4),
        "no_route": (10, "no_route", "ENG-01", "INC-0000", "no path"),
        "drone_rtb_low_battery": (10, "drone_rtb_low_battery", "DRONE-01",
                                  "INC-0000", 45.6),
        "drone_dispatch_refused_battery": (
            10, "drone_dispatch_refused_battery", "DRONE-01", "INC-0000"),
        "drone_dispatch_refused_turnaround": (
            10, "drone_dispatch_refused_turnaround", "DRONE-01", "INC-0000"),
        "replan_approved": (
            10, "replan_approved", "RPL-000", "ENG-01", "INC-0000",
            "redirect"),
    }
    assert set(cases) == EVENT_FEED_KINDS
    for kind, entry in cases.items():
        item = format_log_entry(10, entry)
        assert item is not None, kind
        assert item["t"] == 50 and item["tick"] == 10
        assert item["kind"] == kind
        assert item["text"]


def test_format_log_entry_skips_noise_and_unknown():
    assert format_log_entry(10, (10, "arrived", "ENG-01", "INC-0000")) is None
    assert format_log_entry(10, (10, "returned_home", "ENG-01")) is None
    assert format_log_entry(10, (10, "not-a-kind", "x")) is None


def test_event_feed_filters_noise_keeps_decisions(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    world.log.append((5, "arrived", "ENG-01", "INC-0000"))
    world.log.append((5, "dispatch", "ENG-01", "INC-0000", 123.4))
    world.log.append((6, "returned_home", "ENG-01"))
    feed = event_feed(world)
    assert [e["kind"] for e in feed] == ["dispatch"]
    assert feed[0]["t"] == 25


def test_snapshot_drone_fields(stub_router):
    from conftest import add_inc
    world = World(stub_router, build_fleet(), seed=0)
    inc = add_inc(world)
    drone = world.available_units("drone")[0]
    assert world.dispatch(drone, inc) is True
    snap = snapshot(world)
    snap_drone = [u for u in snap["units"] if u["id"] == drone.id][0]
    assert snap_drone["battery_s"] == 1500.0
    assert snap_drone["turnaround_until"] is None
    assert snap_drone["status"] == "enroute"


def test_record_with_weather_event_slows_response(stub_router):
    base = record(AgentTeam(), generate_scenario(0), stub_router)
    events, _ = branch_events(0, "weather")
    wet = record(AgentTeam(), generate_scenario(0), stub_router,
                 events=events)
    assert (wet["metrics"]["mean_response_s"]
            > base["metrics"]["mean_response_s"])


def test_record_injected_metadata(stub_router):
    base = record(AgentTeam(), generate_scenario(0), stub_router)
    assert base["injected"] == []
    events, injected = branch_events(0, "bridge")
    doc = record(AgentTeam(), generate_scenario(0), stub_router,
                 events=events, injected=injected)
    assert doc["injected"][0]["kind"] == "bridge"
    assert doc["injected"][0]["tick"] == 60


def test_record_with_casualties_event_shows_in_feed(stub_router):
    events, injected = branch_events(0, "casualties")
    doc = record(AgentTeam(), generate_scenario(0), stub_router,
                 events=events, injected=injected)
    assert any(e["kind"] == "casualties_updated" for e in doc["events"])
    assert any(e["kind"] == "event" for e in doc["events"])


def test_record_tick_count_covers_the_run(stub_router):
    doc = record(AgentTeam(), generate_scenario(0), stub_router)
    assert len(doc["ticks"]) >= 360  # 30-minute scenario, 5 s ticks


def test_policies_map_has_both_policies():
    assert set(POLICIES) == {"baseline", "agents"}
    assert POLICIES["agents"] is AgentTeam
    assert POLICIES["baseline"] is GreedyBaseline


def test_bridge_edges_polyline_is_in_bbox():
    edges, polyline = bridge_edges()
    assert len(edges) == 10
    assert all(isinstance(a, int) and isinstance(b, int) for a, b in edges)
    assert polyline
    for lat, lon in polyline:
        assert 29.40 <= lat <= 29.46
        assert -98.53 <= lon <= -98.45


def test_event_feed_order_is_tick_order(stub_router):
    doc = record(AgentTeam(), generate_scenario(0), stub_router)
    ticks = [e["tick"] for e in doc["events"]]
    assert ticks == sorted(ticks)
