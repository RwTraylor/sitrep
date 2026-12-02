"""Tests: replay snapshots (shape + determinism)."""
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
