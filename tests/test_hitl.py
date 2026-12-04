"""Tests: human-in-the-loop dispatcher approval mode.

Rules under test (see sim.py HITL constants):
- World defaults to HITL ON: that is the EOC default -- agencies do not
  let software replan units with no human in the loop.
- A REPLAN is any decide() outcome that changes an existing unit
  assignment (redirect, recall, re-match). The FIRST dispatch of an
  idle unit executes immediately -- the first truck out the door does
  not wait.
- With HITL ON, a replan goes into a pending-approval queue and executes
  once the clock reaches approve-at = now + 2 ticks (10 sim-seconds):
  a dispatcher glancing at the queue and tapping approve (a modeled
  assumption, not a measured dispatcher response time).
- With HITL OFF, replans execute exactly as they did before this mode
  existed; HITL-off replays are byte-identical to base replays.
- The queue is observable in the data: replay snapshots carry a
  `queue` array, and the `events` array carries the approval entries
  ("Dispatcher approved replan ...") when a queued replan executes.
- Automatic safety actions are NOT replans and are never queued: drone
  low-battery RTB (and the flock second-member recall) execute at once.
"""
import pytest

from conftest import add_inc, step_until

from src.agents import AgentTeam
from src.harness import run_eval, run_scenario
from src.policies import GreedyBaseline
from src.replay import event_feed, record, snapshot
from src.scenarios import build_fleet, generate_scenario
from src.sim import (
    HITL_APPROVE_DELAY_TICKS, UNIT_ENROUTE, UNIT_IDLE, UNIT_ON_SCENE,
    UNIT_RETURNING, World,
)


def _returning_medic(world):
    """Dispatch one medic to an incident and step until it finishes its
    on-scene work and is driving home. Returns (unit, incident)."""
    inc = add_inc(world)
    unit = world.available_units("medic")[0]
    assert world.dispatch(unit, inc) is True
    assert step_until(world, lambda: unit.status == UNIT_RETURNING,
                      max_ticks=3000)
    return unit, inc


def _redirect_setup(world):
    """Queue a redirect through team.decide(): the returning medic is
    the only medic available, so the coordinator must pick it for the
    new incident. Returns (unit, new_incident). Mirrors the
    test_agents.py redirect setup, under HITL."""
    team = AgentTeam()
    unit, _inc1 = _returning_medic(world)
    far = add_inc(world, lat=29.45, lon=-98.50)
    for u in world.available_units("medic"):
        world.dispatch(u, far)
    inc2 = add_inc(world, lat=29.44, lon=-98.47)
    team.decide(world)
    return unit, inc2


def test_hitl_default_is_on(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    assert world.hitl is True
    assert World(stub_router, build_fleet(), seed=0,
                 hitl=False).hitl is False
    assert HITL_APPROVE_DELAY_TICKS == 2


def test_initial_dispatch_executes_immediately_with_hitl_on(stub_router):
    world = World(stub_router, build_fleet(), seed=0)  # HITL on by default
    inc = add_inc(world)
    unit = world.available_units("medic")[0]
    assert world.dispatch(unit, inc) is True
    assert unit.status == UNIT_ENROUTE
    assert unit.incident_id == inc.id
    assert world.pending_replans() == []
    assert world.hitl_queued == 0


def test_redirect_queues_instead_of_executing(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    unit, inc2 = _redirect_setup(world)
    # The redirect did NOT execute: the unit is still driving home.
    assert unit.status == UNIT_RETURNING
    # (incident_id still names the old incident while returning -- the
    # release path only clears it on arrival home -- but it is NOT the
    # new incident: no retask has happened yet.)
    assert unit.incident_id != inc2.id
    queue = world.pending_replans()
    assert len(queue) == 1
    entry = queue[0]
    assert entry["id"].startswith("RPL-")
    assert entry["unit_id"] == unit.id
    assert entry["incident_id"] == inc2.id
    assert entry["action"] == "redirect"
    assert entry["approve_at_tick"] == world.tick + 2
    assert world.hitl_queued == 1
    assert any(e[1] == "replan_queued" for e in world.log)


def test_queued_redirect_executes_at_approve_at(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    unit, inc2 = _redirect_setup(world)
    entry = world.pending_replans()[0]
    approve_at = entry["approve_at_tick"]
    world.step()  # tick approve_at - 1: still waiting on the dispatcher
    assert world.tick == approve_at - 1
    assert unit.status == UNIT_RETURNING
    assert len(world.pending_replans()) == 1
    world.step()  # tick approve_at: the dispatcher taps approve
    assert world.tick == approve_at
    assert unit.status == UNIT_ENROUTE
    assert unit.incident_id == inc2.id
    assert world.pending_replans() == []
    assert world.hitl_approved == 1
    assert any(e[1] == "replan_approved" and e[2] == entry["id"]
               for e in world.log)
    feed = event_feed(world)
    approved = [e for e in feed if e["kind"] == "replan_approved"]
    assert len(approved) == 1
    assert approved[0]["text"].startswith(
        f"Dispatcher approved replan {entry['id']}: {unit.id} ")
    assert f"redirected -> {inc2.id}" in approved[0]["text"]


def test_recall_queues_and_executes(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    inc = add_inc(world)
    medic = world.available_units("medic")[0]
    engine = world.available_units("engine")[0]
    assert world.dispatch(medic, inc) is True
    assert world.dispatch(engine, inc) is True
    assert world.recall(medic) is True
    # Queued, not executed: the medic is still driving to the scene.
    assert medic.status == UNIT_ENROUTE
    assert medic.id in inc.assigned_units
    queue = world.pending_replans()
    assert len(queue) == 1
    assert queue[0]["action"] == "recall"
    assert queue[0]["incident_id"] == inc.id
    assert queue[0]["approve_at_tick"] == world.tick + 2
    world.step()
    assert medic.status == UNIT_ENROUTE  # one tick in: still waiting
    world.step()
    # Recalled at approve-at; the return leg is short, so the medic may
    # already be home (IDLE) by the end of that same tick.
    assert medic.status in (UNIT_RETURNING, UNIT_IDLE)
    assert medic.id not in inc.assigned_units
    assert inc.status == "responding"  # the engine is still committed
    assert world.hitl_approved == 1
    feed = event_feed(world)
    approved = [e for e in feed if e["kind"] == "replan_approved"]
    assert len(approved) == 1
    assert "recalled from" in approved[0]["text"]
    assert inc.id in approved[0]["text"]


def test_queue_visible_in_snapshots(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    unit, inc2 = _redirect_setup(world)
    snap = snapshot(world)
    assert set(snap["queue"][0]) == {"id", "unit_id", "incident_id",
                                     "action", "approve_at_tick"}
    assert snap["queue"] == world.pending_replans()
    assert snap["queue"][0]["incident_id"] == inc2.id
    # Once the replan executes, the snapshot queue is empty again.
    world.step()
    world.step()
    assert snapshot(world)["queue"] == []


def test_pending_unit_is_not_reoffered(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    team = AgentTeam()
    unit, inc2 = _redirect_setup(world)
    assert unit not in world.redirectable_units("medic")
    assert unit not in world.available_units("medic")
    # A second decide() does not queue a duplicate replan for it.
    team.decide(world)
    assert len(world.pending_replans()) == 1
    assert world.hitl_queued == 1


def test_queued_redirect_dropped_when_slot_filled(stub_router):
    world = World(stub_router, build_fleet(), seed=0)
    unit, inc = _returning_medic(world)
    inc2 = add_inc(world, lat=29.44, lon=-98.47)
    # Queue the redirect directly: the returning unit is retasked.
    assert world.dispatch(unit, inc2) is True
    assert unit.status == UNIT_RETURNING
    assert len(world.pending_replans()) == 1
    # Meanwhile an idle medic takes the slot the redirect was aimed at.
    other = world.available_units("medic")[0]
    assert world.dispatch(other, inc2) is True
    assert other.status == UNIT_ENROUTE
    world.step()
    world.step()
    # The queued redirect is dropped, never forced: the unit keeps
    # driving home and the incident stays served by the other medic.
    assert world.hitl_dropped == 1
    assert world.hitl_approved == 0
    assert unit.incident_id != inc2.id
    assert unit.status in (UNIT_RETURNING, UNIT_IDLE)
    assert other.incident_id == inc2.id
    assert any(e[1] == "replan_dropped" for e in world.log)


def test_safety_rtb_recall_is_never_queued(stub_router):
    # A drone ordered home on low battery is a safety action, not a
    # dispatcher decision: it executes at once, even with HITL on.
    world = World(stub_router, build_fleet(), seed=0)
    inc = add_inc(world, lat=29.45, lon=-98.50)  # far corner
    drone = world.available_units("drone")[0]
    assert world.dispatch(drone, inc) is True
    drone.battery_s = 100.0  # cannot cover the return leg + margin
    assert step_until(world, lambda: drone.status == UNIT_RETURNING,
                      max_ticks=3000)
    assert world.hitl_queued == 0
    assert not any(e[1] == "replan_queued" for e in world.log)
    assert world.drone_rtb >= 1


def test_hitl_off_redirect_executes_immediately(stub_router):
    world = World(stub_router, build_fleet(), seed=0, hitl=False)
    unit, inc2 = _redirect_setup(world)
    assert unit.status == UNIT_ENROUTE
    assert unit.incident_id == inc2.id
    assert world.pending_replans() == []
    assert world.hitl_queued == 0


def test_hitl_off_recall_executes_immediately(stub_router):
    world = World(stub_router, build_fleet(), seed=0, hitl=False)
    inc = add_inc(world)
    medic = world.available_units("medic")[0]
    engine = world.available_units("engine")[0]
    assert world.dispatch(medic, inc) is True
    assert world.dispatch(engine, inc) is True
    assert world.recall(medic) is True
    assert medic.status == UNIT_RETURNING
    assert medic.id not in inc.assigned_units
    assert inc.status == "responding"
    assert world.pending_replans() == []
    assert world.hitl_queued == 0


def test_hitl_off_replay_is_byte_identical(stub_router):
    # Same seed + policy, HITL off explicitly vs default: identical
    # replay docs, no HITL state anywhere.
    a = record(AgentTeam(), generate_scenario(3), stub_router)
    b = record(AgentTeam(), generate_scenario(3), stub_router, hitl=False)
    assert a == b
    assert "hitl" not in a
    assert not any("queue" in s for s in a["ticks"])
    assert not any(e["kind"] == "replan_approved" for e in a["events"])
    assert a["metrics"]["mean_response_s"] is not None


def test_hitl_on_replay_carries_flag_queue_and_approvals(stub_router):
    # Stub seed 0 under the coordinated team: the survey downgrades
    # queue recalls, so the run exercises the whole HITL path.
    doc = record(AgentTeam(), generate_scenario(0), stub_router, hitl=True)
    assert doc["hitl"] is True
    assert all("queue" in s for s in doc["ticks"])
    queued_ticks = [s for s in doc["ticks"] if s["queue"]]
    assert queued_ticks  # at least one tick shows a pending replan
    for snap in queued_ticks:
        for entry in snap["queue"]:
            assert set(entry) == {"id", "unit_id", "incident_id",
                                  "action", "approve_at_tick"}
            assert entry["id"].startswith("RPL-")
            assert entry["action"] in ("redirect", "recall")
    approved = [e for e in doc["events"]
                if e["kind"] == "replan_approved"]
    assert approved
    assert all(e["text"].startswith("Dispatcher approved replan ")
               for e in approved)
    # The HITL-on run differs from the base run (replans cost time).
    off = record(AgentTeam(), generate_scenario(0), stub_router)
    assert doc != off


def test_harness_run_scenario_hitl_flag(monkeypatch, stub_router):
    monkeypatch.setattr("src.harness.Router", lambda path: stub_router)
    m = run_scenario("ignored", generate_scenario(0), AgentTeam(),
                     hitl=True)
    assert m["hitl"] is True
    assert m["hitl_queued"] >= 1
    assert m["hitl_approved"] >= 1
    m_off = run_scenario("ignored", generate_scenario(0), AgentTeam())
    assert m_off["hitl"] is False
    assert "hitl_queued" not in m_off
    assert "hitl_approved" not in m_off


def test_run_eval_hitl_flag(monkeypatch, stub_router):
    monkeypatch.setattr("src.harness.Router", lambda path: stub_router)
    res = run_eval(n=2, seed_start=0,
                   policies=[GreedyBaseline(), AgentTeam()], hitl=True)
    assert res["hitl"] is True
    assert set(res["policies"]) == {"baseline-greedy",
                                    "agents-coordinated"}
    for data in res["policies"].values():
        assert all(r["hitl"] is True for r in data["runs"])
        assert all("hitl_queued" in r for r in data["runs"])
        assert data["aggregate"]["runs"] == 2
    # The baseline never replans, so it queues nothing even with HITL on.
    base_runs = res["policies"]["baseline-greedy"]["runs"]
    assert all(r["hitl_queued"] == 0 for r in base_runs)
    # Default (HITL off) records the flag as false and no counters.
    res_off = run_eval(n=2, seed_start=0,
                       policies=[GreedyBaseline(), AgentTeam()])
    assert res_off["hitl"] is False
    for data in res_off["policies"].values():
        assert all(r["hitl"] is False for r in data["runs"])
        assert all("hitl_queued" not in r for r in data["runs"])
