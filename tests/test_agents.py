"""Tests: the four role agents + orchestrator.

Rules under test:
- Coordinator: global min-cost matching within a severity tier; a unit is
  never dispatched twice in one decide() call (regression: the free set
  used to reset per tier); returning units are redirectable.
- Scout: drones to unsurveyed incidents; survey downgrade releases the
  second unit at crash scenes only -- never medical/fire.
- Medic: re-triage tops up half-served responses while units are still
  arriving; once everyone is on scene it leaves the crew alone.
- Baseline: dispatches drones (parity) but never downgrades.
- AgentTeam vs GreedyBaseline on identical stub scenarios: coordinated
  mean response is no worse than the baseline's.
"""
from conftest import add_inc, step_until

from src.agents import AgentTeam, assign_ground, unmet_kinds
from src.policies import GreedyBaseline
from src.scenarios import generate_scenario
from src.sim import (
    INCIDENT_RESPONDING, UNIT_ENROUTE, UNIT_IDLE, UNIT_ON_SCENE,
    UNIT_RETURNING, Event, World,
)
from src.scenarios import build_fleet


def _run_policy(router, scenario, policy):
    """Mirror of harness.run_scenario with a stub router: inject the
    scenario's incidents, call decide() on version bumps, run to clear.
    HITL off, like the eval harness -- this pins the pre-HITL comparison."""
    world = World(router, build_fleet(), seed=scenario.seed, hitl=False)
    last = -1
    for spec in scenario.incidents:
        spec = dict(spec)
        tick = spec.pop("tick")
        world.inject(Event(tick, "incident", spec))
    for _ in range(scenario.duration_ticks):
        if world.version != last:
            policy.decide(world)
            last = world.version
        world.step()
    extra = 0
    while world._active_incidents() and extra < 720:
        if world.version != last:
            policy.decide(world)
            last = world.version
        world.step()
        extra += 1
    return world.metrics()


def test_coordinator_assigns_open_incidents(world):
    team = AgentTeam()
    inc = add_inc(world)
    team.decide(world)
    assert inc.status == INCIDENT_RESPONDING
    # Two ground units (the scout's drone is also in assigned_units).
    ground = [u for u in inc.assigned_units
              if world.units[u].kind != "drone"]
    assert len(ground) == 2
    kinds = sorted(world.units[u].kind for u in ground)
    assert kinds == ["engine", "medic"]


def test_coordinator_never_double_dispatches_across_tiers(world):
    # Exhaust all medics but one: send six of them far away.
    far = add_inc(world, lat=29.45, lon=-98.50)
    for u in world.available_units("medic")[:6]:
        world.dispatch(u, far)
    team = AgentTeam()
    sev1 = add_inc(world, lat=29.42, lon=-98.48, category="medical",
                   units_needed=["medic", "engine"], severity=1)
    sev2 = add_inc(world, lat=29.43, lon=-98.47, category="crash",
                   units_needed=["engine", "medic"], severity=2)
    team.decide(world)
    # The one free medic went to the severity-1 incident only, once.
    medics = [u for u in world.units.values()
              if u.kind == "medic" and u.incident_id in (sev1.id, sev2.id)]
    assert len(medics) == 1
    assert medics[0].incident_id == sev1.id
    assert medics[0].id in sev1.assigned_units
    assert medics[0].id not in sev2.assigned_units


def test_coordinator_redirects_returning_unit(world):
    team = AgentTeam()
    inc1 = add_inc(world)
    unit = world.available_units("medic")[0]
    world.dispatch(unit, inc1)
    assert step_until(world, lambda: unit.status == UNIT_RETURNING,
                      max_ticks=3000)
    # Make the returning unit the only medic available, so the matching
    # has to pick it (otherwise a nearer idle medic legitimately wins).
    far = add_inc(world, lat=29.45, lon=-98.50)
    for u in world.available_units("medic"):
        world.dispatch(u, far)
    inc2 = add_inc(world, lat=29.44, lon=-98.47)
    team.decide(world)
    assert unit.status == UNIT_ENROUTE
    assert unit.incident_id == inc2.id


def test_scout_dispatches_drone_to_unsurveyed_incident(world):
    team = AgentTeam()
    inc = add_inc(world)
    team.decide(world)
    drones = [u for u in world.units.values()
              if u.kind == "drone" and u.incident_id == inc.id]
    assert len(drones) == 1
    assert world.drone_dispatches == 1


def test_scout_downgrades_surveyed_crash(world):
    team = AgentTeam()
    inc = add_inc(world, category="crash", units_needed=["engine", "medic"],
                  on_scene_s=1200, severity=2)
    team.decide(world)
    assert step_until(world, lambda: inc.surveyed, max_ticks=3000)
    team.decide(world)
    # The medic (second-listed kind for crash) was released; engine stays.
    assert inc.units_needed == ["engine"]
    medics = [u for u in world.units.values()
              if u.kind == "medic" and u.id in inc.assigned_units]
    assert medics == []
    assert any(e[1] == "survey_downgrade" for e in world.log)


def test_scout_never_downgrades_medical_or_fire(world):
    team = AgentTeam()
    for category in ("medical", "fire"):
        w = World(world.router, build_fleet(), seed=0)
        units = ["medic", "engine"] if category == "medical" else ["engine", "engine"]
        inc = add_inc(w, category=category, units_needed=units,
                      on_scene_s=600, severity=1)
        team.decide(w)
        assert step_until(w, lambda: inc.surveyed, max_ticks=3000)
        team.decide(w)
        assert inc.units_needed == units
        assert len(inc.assigned_units) == 2


def test_medic_retriage_tops_up_half_served_response(world):
    team = AgentTeam()
    inc = add_inc(world)
    engine = world.available_units("engine")[0]
    world.dispatch(engine, inc)  # engine enroute, medic still needed
    assert inc.status == INCIDENT_RESPONDING
    assert unmet_kinds(world, inc) == ["medic"]
    team.medic.retriage(world)
    medics = [u for u in world.units.values()
              if u.kind == "medic" and u.incident_id == inc.id]
    assert len(medics) == 1


def test_medic_retriage_leaves_on_scene_crew_alone(world):
    team = AgentTeam()
    inc = add_inc(world)
    engine = world.available_units("engine")[0]
    world.dispatch(engine, inc)
    assert step_until(world, lambda: engine.status == UNIT_ON_SCENE)
    # Engine on scene, medic unmet, nobody enroute: no top-up.
    team.medic.retriage(world)
    medics = [u for u in world.units.values()
              if u.kind == "medic" and u.incident_id == inc.id]
    assert medics == []


def test_baseline_dispatches_drones_but_never_downgrades(world):
    baseline = GreedyBaseline()
    inc = add_inc(world, category="crash", units_needed=["engine", "medic"],
                  on_scene_s=1200, severity=2)
    baseline.decide(world)
    assert world.drone_dispatches == 1  # parity: baseline flies drones too
    assert step_until(world, lambda: inc.surveyed, max_ticks=3000)
    baseline.decide(world)
    # Survey done, baseline takes no action on it: both units stay.
    assert inc.units_needed == ["engine", "medic"]
    assert len([u for u in inc.assigned_units
                if world.units[u].kind in ("engine", "medic")]) == 2


def test_agents_no_worse_than_baseline_on_stub_scenarios(stub_router):
    means_b, means_a, cov_b, cov_a = [], [], [], []
    for seed in (0, 1, 2):
        sc = generate_scenario(seed)
        mb = _run_policy(stub_router, sc, GreedyBaseline())
        ma = _run_policy(stub_router, sc, AgentTeam())
        means_b.append(mb["mean_response_s"])
        means_a.append(ma["mean_response_s"])
        cov_b.append(mb["coverage_300s"])
        cov_a.append(ma["coverage_300s"])
    avg_b = sum(means_b) / len(means_b)
    avg_a = sum(means_a) / len(means_a)
    assert avg_a <= avg_b
    assert sum(cov_a) / len(cov_a) >= sum(cov_b) / len(cov_b)


def test_agent_team_deterministic(stub_router):
    sc = generate_scenario(7)
    a = _run_policy(stub_router, sc, AgentTeam())
    b = _run_policy(stub_router, sc, AgentTeam())
    assert a == b


def test_logistics_fleet_status_shape(world):
    team = AgentTeam()
    inc = add_inc(world)
    team.decide(world)
    status = team.logistics.fleet_status(world)
    assert status["ground"]["medic"]["enroute"] >= 1
    assert status["ground"]["engine"]["enroute"] >= 1
    assert set(status["drones"]) == {"DRONE-01", "DRONE-02"}
    assert status["drones"]["DRONE-01"]["battery_s"] is not None
    assert status["incidents"]["responding"] == 1
    assert status["incidents"]["surveyed"] == 0


def test_assign_ground_skips_incidents_with_no_route(stub_router):
    # A router that refuses everything: assignment dispatches nothing and
    # does not crash.
    class NoRoute:
        def distances_from(self, lat, lon):
            raise RuntimeError("no graph")
        def travel_seconds_cached(self, lengths, src, lat, lon):
            return None
        def route(self, *a):
            raise RuntimeError("no route")
    w = World(NoRoute(), build_fleet(), seed=0)
    inc = add_inc(w)
    assert assign_ground(w, [inc]) == []
    assert inc.assigned_units == []


# --- Day 4 additions: names, ordering, scout guards, logistics totals ---


def test_agent_team_name():
    assert AgentTeam.name == "agents-coordinated"
    assert AgentTeam().name == "agents-coordinated"


def test_agent_team_decide_on_empty_world(world):
    team = AgentTeam()
    team.decide(world)  # no incidents: no error, no dispatches
    assert world.drone_dispatches == 0
    assert all(u.status == UNIT_IDLE for u in world.units.values())


def test_agent_team_decide_is_idempotent_without_new_state(world):
    team = AgentTeam()
    inc = add_inc(world)
    team.decide(world)
    assigned = list(inc.assigned_units)
    team.decide(world)  # nothing changed: no second dispatch
    assert inc.assigned_units == assigned


def test_coordinator_serves_severity_1_before_severity_3(world):
    # One free medic; two medical incidents, severities 1 and 3.
    far = add_inc(world, lat=29.45, lon=-98.50)
    for u in world.available_units("medic")[:6]:
        world.dispatch(u, far)
    team = AgentTeam()
    sev1 = add_inc(world, lat=29.42, lon=-98.48, category="medical",
                   units_needed=["medic"], severity=1)
    sev3 = add_inc(world, lat=29.43, lon=-98.47, category="medical",
                   units_needed=["medic"], severity=3)
    team.decide(world)
    free_medics = [u for u in world.units.values()
                   if u.kind == "medic" and u.incident_id in (sev1.id, sev3.id)]
    assert len(free_medics) == 1
    assert free_medics[0].incident_id == sev1.id


def test_unmet_kinds_tracks_assignment(world):
    inc = add_inc(world)
    assert unmet_kinds(world, inc) == ["medic", "engine"]
    engine = world.available_units("engine")[0]
    world.dispatch(engine, inc)
    assert unmet_kinds(world, inc) == ["medic"]
    medic = world.available_units("medic")[0]
    world.dispatch(medic, inc)
    assert unmet_kinds(world, inc) == []


def test_assign_ground_returns_dispatched_ids(world):
    inc = add_inc(world)
    dispatched = assign_ground(world, [inc])
    assert len(dispatched) == 2
    assert set(dispatched) == set(
        u for u in inc.assigned_units
        if world.units[u].kind != "drone")


def test_assign_ground_fills_two_engine_slots_for_fire(world):
    inc = add_inc(world, category="fire", units_needed=["engine", "engine"],
                  on_scene_s=1800, severity=1)
    dispatched = assign_ground(world, [inc])
    engines = [u for u in dispatched
               if world.units[u].kind == "engine"]
    assert len(engines) == 2  # slots counted, not one per (incident, kind)


def test_scout_no_dispatch_when_all_surveyed(world):
    team = AgentTeam()
    inc = add_inc(world)
    inc.surveyed = True
    team.decide(world)
    assert world.drone_dispatches == 0


def test_scout_no_dispatch_when_batteries_dead(world):
    team = AgentTeam()
    for d in world.available_units("drone"):
        d.battery_s = 10.0
    inc = add_inc(world)
    team.decide(world)
    assert world.drone_dispatches == 0
    assert inc.status == INCIDENT_RESPONDING  # ground still dispatched


def test_logistics_counts_sum_to_fleet(world):
    team = AgentTeam()
    inc = add_inc(world)
    team.decide(world)
    status = team.logistics.fleet_status(world)
    ground_total = sum(sum(counts.values())
                       for counts in status["ground"].values())
    assert ground_total == 14
    assert set(status["drones"]) == {"DRONE-01", "DRONE-02"}
    for d in status["drones"].values():
        assert "battery_s" in d and "turnaround_s" in d
    inc_total = sum(status["incidents"].values())
    assert inc_total == 1


def test_medic_retriage_ignores_open_incidents(world):
    team = AgentTeam()
    inc = add_inc(world)  # OPEN with unmet kinds
    assert unmet_kinds(world, inc) == ["medic", "engine"]
    team.medic.retriage(world)
    assert inc.assigned_units == []
