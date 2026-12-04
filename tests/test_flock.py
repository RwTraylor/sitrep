"""Tests: flock mode -- both drone units as one tasked group.

Rules under test (see sim.py flock constants + policies.dispatch_flock):
- Flock mode is operator-toggleable and DEFAULT OFF; with it off, a
  flock dispatch refuses and single-drone behaviour is byte-identical.
- A flock dispatch groups both drones to one incident under one flock_id.
- A flocked survey hovers 30 s per member (parallel survey halves the
  60 s single-drone hover); the survey completes on the first member's
  hover and the other member is recalled home at once.
- Flock RTB uses the LOWER of the two drones' batteries: both return
  together when either cannot cover its own return leg + 120 s margin.
- The greedy baseline flies the flock too but never acts on surveys
  (parity, same as the single-drone rule).
- Replay snapshots carry flock_id on flocked drone units, and the replay
  doc carries a top-level "flock" boolean. Flock-off replays are
  unchanged (no flock_id keys anywhere).
"""
import pytest

from conftest import add_inc, step_until

from src.agents import AgentTeam, ScoutAgent
from src.policies import GreedyBaseline, dispatch_nearest_drone
from src.replay import record
from src.scenarios import build_fleet, generate_scenario
from src.sim import (
    UNIT_ENROUTE, UNIT_IDLE, UNIT_ON_SCENE, UNIT_RETURNING, World,
)


@pytest.fixture
def flock_world(stub_router):
    return World(stub_router, build_fleet(), seed=0, flock_mode=True)


def _drones(world):
    return (world.units["DRONE-01"], world.units["DRONE-02"])


def _survey_ticks(world, inc):
    """Ticks from first flock drone on scene to survey complete."""
    d1, d2 = _drones(world)
    arrived_at = None
    for _ in range(3000):
        world.step()
        if arrived_at is None and (d1.status == UNIT_ON_SCENE
                                   or d2.status == UNIT_ON_SCENE):
            arrived_at = world.tick
        if inc.surveyed:
            return (world.tick - arrived_at) * 5
    raise AssertionError("survey never completed")


def test_flock_dispatch_groups_both_drones(flock_world):
    inc = add_inc(flock_world)
    sent = flock_world.dispatch_flock(inc)
    assert sent is not None and len(sent) == 2
    d1, d2 = _drones(flock_world)
    assert {d.id for d in sent} == {"DRONE-01", "DRONE-02"}
    assert d1.status == d2.status == UNIT_ENROUTE
    assert d1.incident_id == d2.incident_id == inc.id
    assert d1.flock_id is not None and d1.flock_id == d2.flock_id
    assert d1.flock_id.startswith("FLK-")
    assert set(inc.assigned_units) == {"DRONE-01", "DRONE-02"}
    assert flock_world.flock_dispatches == 1
    assert flock_world.drone_dispatches == 2
    # A flock never flips the incident to RESPONDING (a drone is not a
    # response) and never sets response time.
    assert inc.status == "open"
    assert inc.response_s is None


def test_flock_dispatch_refused_when_mode_off(world):
    inc = add_inc(world)
    assert world.flock_mode is False
    assert world.dispatch_flock(inc) is None
    d1, d2 = _drones(world)
    assert d1.status == d2.status == UNIT_IDLE
    assert d1.flock_id is None and d2.flock_id is None
    assert world.flock_dispatches == 0


def test_flock_survey_hover_is_30s(flock_world, world):
    inc = add_inc(flock_world)
    assert flock_world.dispatch_flock(inc) is not None
    assert _survey_ticks(flock_world, inc) == 30
    assert inc.surveyed_by in ("DRONE-01", "DRONE-02")
    assert flock_world.flock_surveys == 1
    # Control: the same incident surveyed by one drone takes 60 s.
    inc2 = add_inc(world)
    d1 = world.units["DRONE-01"]
    assert world.dispatch(d1, inc2) is True
    arrived_at = None
    for _ in range(3000):
        world.step()
        if arrived_at is None and d1.status == UNIT_ON_SCENE:
            arrived_at = world.tick
        if inc2.surveyed:
            break
    assert (world.tick - arrived_at) * 5 == 60
    assert world.flock_surveys == 0


def test_flock_survey_recalls_second_member(flock_world):
    inc = add_inc(flock_world, lat=29.45, lon=-98.50)  # far corner
    flock_world.dispatch_flock(inc)
    assert step_until(flock_world, lambda: inc.surveyed, max_ticks=3000)
    d1, d2 = _drones(flock_world)
    # Surveyor heads home; the other member was recalled the moment the
    # survey completed -- neither is left hovering or enroute.
    assert d1.status in (UNIT_RETURNING, UNIT_IDLE)
    assert d2.status in (UNIT_RETURNING, UNIT_IDLE)
    assert d1.flock_id is None and d2.flock_id is None
    assert flock_world.surveys_completed == 1  # counted once, not twice


def test_flock_rtb_fires_on_lower_battery(flock_world):
    inc = add_inc(flock_world, lat=29.45, lon=-98.50)  # far corner
    assert flock_world.dispatch_flock(inc) is not None
    d1, d2 = _drones(flock_world)
    # Burn the SECOND drone's battery down; the first still has a full
    # charge and could cover its own return leg many times over.
    d2.battery_s = 100.0
    assert step_until(
        flock_world,
        lambda: d1.status == UNIT_RETURNING
        and d2.status == UNIT_RETURNING,
        max_ticks=3000)
    assert d1.battery_s > 1000  # returned on the shared budget, not its own
    assert any(e[1] == "flock_rtb_low_battery" for e in flock_world.log)
    assert flock_world.flock_rtb == 1
    # Both still make it home (the margin covered the return legs).
    assert step_until(flock_world,
                      lambda: d1.status == UNIT_IDLE
                      and d2.status == UNIT_IDLE,
                      max_ticks=3000)
    assert (d1.lat, d1.lon) == d1.home
    assert (d2.lat, d2.lon) == d2.home


def test_flock_dispatch_refused_when_one_drone_low_battery(flock_world):
    inc = add_inc(flock_world)
    d1, d2 = _drones(flock_world)
    d2.battery_s = 10.0  # far below outbound + hover + return + margin
    # All-or-nothing: no half-flock launches.
    assert flock_world.dispatch_flock(inc) is None
    assert d1.status == d2.status == UNIT_IDLE
    assert d1.flock_id is None and d2.flock_id is None
    assert flock_world.flock_dispatches == 0
    assert any(e[1] == "flock_dispatch_refused_battery"
               for e in flock_world.log)
    # Fallback still works: the healthy drone flies solo.
    assert dispatch_nearest_drone(flock_world, inc) is d1
    assert d1.flock_id is None


def test_flock_fallback_to_single_drone_when_one_busy(flock_world):
    inc1 = add_inc(flock_world, lat=29.43, lon=-98.48)
    d1, d2 = _drones(flock_world)
    assert flock_world.dispatch(d1, inc1) is True  # DRONE-01 busy solo
    inc2 = add_inc(flock_world, lat=29.44, lon=-98.47)
    scout = ScoutAgent()
    sent = scout.dispatch_drones(flock_world)
    # No flock can form (one drone busy) -- the free drone still flies,
    # solo, to the second incident.
    assert sent == ["DRONE-02"]
    assert d2.incident_id == inc2.id
    assert d2.flock_id is None
    assert flock_world.flock_dispatches == 0


def test_scout_prefers_flock_when_both_free(flock_world):
    inc = add_inc(flock_world)
    sent = ScoutAgent().dispatch_drones(flock_world)
    assert set(sent) == {"DRONE-01", "DRONE-02"}
    d1, d2 = _drones(flock_world)
    assert d1.flock_id == d2.flock_id is not None
    assert flock_world.flock_dispatches == 1


def test_flock_survey_downgrade_applies_like_single(flock_world):
    # A crash scene surveyed by a flock downgrades exactly as a
    # single-drone survey does: the second unit (medic) is released.
    inc = add_inc(flock_world, category="crash",
                  units_needed=["engine", "medic"])
    team = AgentTeam()
    downgraded = False
    for _ in range(3000):
        team.decide(flock_world)
        flock_world.step()
        if any(e[1] == "survey_downgrade" for e in flock_world.log):
            downgraded = True
            break
    assert downgraded
    assert inc.units_needed == ["engine"]
    assert inc.surveyed is True


def _drive_until(world, policy, inc, max_ticks=3000):
    """Drive decide()+step() until the incident is surveyed; return True
    when the survey landed (the downgrade check runs on later decides)."""
    for _ in range(max_ticks):
        policy.decide(world)
        world.step()
        if inc.surveyed:
            # One more decide so the scout can act on the survey.
            policy.decide(world)
            world.step()
            return True
    return False


def test_baseline_flock_parity_never_downgrades(flock_world):
    # The baseline flies the flock but never acts on what it sees.
    inc = add_inc(flock_world, category="crash",
                  units_needed=["engine", "medic"])
    baseline = GreedyBaseline()
    assert _drive_until(flock_world, baseline, inc)
    assert inc.surveyed is True
    assert any(e[1] == "flock_dispatch" for e in flock_world.log)
    assert not any(e[1] == "survey_downgrade" for e in flock_world.log)
    assert inc.units_needed == ["engine", "medic"]
    # Both ground units are still committed to the scene.
    ground = [uid for uid in inc.assigned_units
              if flock_world.units[uid].kind != "drone"]
    assert len(ground) == 2


def test_flock_off_is_byte_identical(stub_router):
    # Same seed + policy, flock off explicitly vs default: identical
    # replay docs, no flock state anywhere, zero flock counters.
    a = record(AgentTeam(), generate_scenario(3), stub_router)
    b = record(AgentTeam(), generate_scenario(3), stub_router, flock=False)
    assert a == b
    assert a["flock"] is False
    assert a["metrics"]["flock_dispatches"] == 0
    assert a["metrics"]["flock_surveys"] == 0
    assert not any("flock_id" in u for s in a["ticks"]
                   for u in s["units"])
    assert not any(e["kind"].startswith("flock_") for e in a["events"])


def test_replay_snapshots_carry_flock_id(stub_router):
    doc = record(AgentTeam(), generate_scenario(0), stub_router, flock=True)
    assert doc["flock"] is True
    assert doc["metrics"]["flock_dispatches"] >= 1
    flocked = [(s["t"], u) for s in doc["ticks"] for u in s["units"]
               if "flock_id" in u]
    assert flocked  # at least one snapshot shows a flock in flight
    assert all(u["flock_id"].startswith("FLK-") for _, u in flocked)
    assert all(u["kind"] == "drone" for _, u in flocked)
    # Both members share one flock_id per tasked group in every tick
    # where a flock is airborne.
    by_tick = {}
    for t, u in flocked:
        by_tick.setdefault(t, set()).add(u["flock_id"])
    shared = [t for t, ids in by_tick.items() if len(ids) == 1]
    assert shared  # at least one tick shows both drones under one id
    # Flock-off replays carry no flock_id keys at all.
    off = record(AgentTeam(), generate_scenario(0), stub_router)
    assert off["flock"] is False
    assert not any("flock_id" in u for s in off["ticks"]
                   for u in s["units"])


def test_harness_run_scenario_flock_flag(monkeypatch, stub_router):
    monkeypatch.setattr("src.harness.Router", lambda path: stub_router)
    from src.harness import run_scenario
    m = run_scenario("ignored", generate_scenario(0), AgentTeam(),
                     flock=True)
    assert m["flock"] is True
    assert m["flock_dispatches"] >= 1
    m_off = run_scenario("ignored", generate_scenario(0), AgentTeam())
    assert m_off["flock"] is False
    assert m_off["flock_dispatches"] == 0


def test_run_eval_flock_flag(monkeypatch, stub_router):
    monkeypatch.setattr("src.harness.Router", lambda path: stub_router)
    from src.harness import run_eval
    res = run_eval(n=2, seed_start=0,
                   policies=[GreedyBaseline(), AgentTeam()], flock=True)
    assert res["flock"] is True
    assert set(res["policies"]) == {"baseline-greedy",
                                    "agents-coordinated"}
    for data in res["policies"].values():
        assert all(r["flock"] is True for r in data["runs"])
        assert data["aggregate"]["runs"] == 2
