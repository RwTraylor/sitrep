"""Tests: frontend replay-JSON contract + committed files.

The frontend is a static page: it reads its numbers from the replay JSONs
at load, so the JSONs ARE the interface. These tests pin the contract the
page depends on -- keys, tick shape, metrics consistency -- and check the
committed files actually satisfy it, including the Day 3 branch files.

Also pins the brand rule Ricket set Dec 3: the live mark is the v1
orbit-ring icon (spacelys-icon-v1.webp); the open-S file that reads as a
Z (spacelys-mark.png) is retired and must not exist in frontend/assets.
"""
import glob
import json
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
FRONTEND = os.path.join(ROOT, "frontend")
ASSETS = os.path.join(FRONTEND, "assets")

TICK_KEYS = {"t", "incidents", "units"}
INCIDENT_KEYS = {"id", "lat", "lon", "category", "severity", "status",
                 "response_s", "surveyed", "surveyed_by", "assigned_units"}
UNIT_KEYS = {"id", "kind", "lat", "lon", "status", "incident_id",
             "battery_s", "turnaround_until"}
DOC_KEYS = {"seed", "policy", "n_incidents", "ticks", "metrics",
            "events", "injected"}


def _load(name):
    with open(os.path.join(FRONTEND, name), encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module", params=sorted(
    os.path.basename(p) for p in glob.glob(
        os.path.join(FRONTEND, "replay-*.json"))))
def replay_doc(request):
    return request.param, _load(request.param)


def test_all_twelve_replay_files_exist():
    names = sorted(os.path.basename(p) for p in glob.glob(
        os.path.join(FRONTEND, "replay-*.json")))
    assert names == [
        "replay-seed0-agents-bridge.json",
        "replay-seed0-agents-casualties.json",
        "replay-seed0-agents-flock.json",
        "replay-seed0-agents-hitl.json",
        "replay-seed0-agents-weather.json",
        "replay-seed0-agents.json",
        "replay-seed0-baseline-bridge.json",
        "replay-seed0-baseline-casualties.json",
        "replay-seed0-baseline-flock.json",
        "replay-seed0-baseline-hitl.json",
        "replay-seed0-baseline-weather.json",
        "replay-seed0-baseline.json",
    ]


def test_replay_doc_top_level_keys(replay_doc):
    name, doc = replay_doc
    # Flock replays add exactly one optional key, "flock" (bool); HITL
    # replays add exactly one optional key, "hitl" (bool). Note the
    # "flock" key is emitted by record() on every fresh run (false when
    # off), while "hitl" is emitted only when on -- so presence alone
    # does not imply flock mode; the filename does.
    assert DOC_KEYS <= set(doc) <= DOC_KEYS | {"flock", "hitl"}, name
    if "-flock" in name:
        assert doc["flock"] is True, name
    if "-hitl" in name:
        assert doc["hitl"] is True, name
    assert doc["seed"] == 0
    assert doc["policy"] in ("AgentTeam", "GreedyBaseline")
    assert doc["n_incidents"] == 6


def test_replay_ticks_are_monotonic_five_second_steps(replay_doc):
    name, doc = replay_doc
    ticks = doc["ticks"]
    assert len(ticks) >= 360  # at least the 30-minute run
    ts = [t["t"] for t in ticks]
    assert ts == sorted(ts)
    assert all(b - a == 5 for a, b in zip(ts, ts[1:])), name


def test_replay_tick_shape(replay_doc):
    name, doc = replay_doc
    for tick in doc["ticks"][:5] + doc["ticks"][-2:]:
        # HITL replays add exactly one optional tick key, "queue" (the
        # pending-approval replan list); base replays carry no queue.
        assert set(tick) == TICK_KEYS or \
            set(tick) == TICK_KEYS | {"queue"}, name
        if "queue" in tick:
            assert isinstance(tick["queue"], list), name
            for entry in tick["queue"]:
                assert set(entry) == {"id", "unit_id", "incident_id",
                                      "action", "approve_at_tick"}, name
        assert len(tick["units"]) == 16
        for unit in tick["units"]:
            # Flocked drones add exactly one optional key, "flock_id".
            assert set(unit) == UNIT_KEYS or \
                set(unit) == UNIT_KEYS | {"flock_id"}, name
            if "flock_id" in unit:
                assert isinstance(unit["flock_id"], str), name
            assert unit["kind"] in ("engine", "medic", "drone")
        for inc in tick["incidents"]:
            assert set(inc) == INCIDENT_KEYS, name
            assert inc["status"] in (
                "open", "responding", "cleared", "uncovered")


def test_replay_metrics_are_consistent(replay_doc):
    name, doc = replay_doc
    m = doc["metrics"]
    assert m["incidents"] == doc["n_incidents"]
    assert m["responded"] <= m["incidents"]
    assert m["responded"] + m["uncovered"] <= m["incidents"]
    assert 0.0 <= m["coverage_300s"] <= 1.0
    assert 0.0 <= m["coverage_480s"] <= 1.0
    assert m["coverage_480s"] >= m["coverage_300s"]
    if m["mean_response_s"] is not None:
        assert m["mean_response_s"] > 0
        assert m["median_response_s"] <= m["p95_response_s"]
    assert m["drone_dispatches"] >= m["surveys_completed"]
    assert m["ticks"] == len(doc["ticks"])


def test_flock_files_carry_flock_flag_and_id():
    # Flock replays carry flock=true and shared flock_ids; base replays
    # have no flock key at all (flock-off replays are byte-identical).
    for policy in ("agents", "baseline"):
        flock_doc = _load(f"replay-seed0-{policy}-flock.json")
        assert flock_doc["flock"] is True
        flock_ticks = [t for t in flock_doc["ticks"]
                      if any("flock_id" in u for u in t["units"])]
        assert flock_ticks, policy
        ids = {u["flock_id"] for t in flock_ticks for u in t["units"]
               if "flock_id" in u}
        assert ids and all(i.startswith("FLK-") for i in ids), policy
        base_doc = _load(f"replay-seed0-{policy}.json")
        assert "flock" not in base_doc
        assert not any("flock_id" in u for t in base_doc["ticks"]
                       for u in t["units"])


def test_hitl_files_carry_hitl_flag_and_queue():
    # HITL replays carry hitl=true and a queue array on every tick; base
    # replays have no hitl key and no queue key at all.
    agents_doc = _load("replay-seed0-agents-hitl.json")
    assert agents_doc["hitl"] is True
    assert all("queue" in t for t in agents_doc["ticks"])
    queued = [t for t in agents_doc["ticks"] if t["queue"]]
    assert queued  # the coordinated team queues replans on seed 0
    approved = [e for e in agents_doc["events"]
                if e["kind"] == "replan_approved"]
    assert approved
    assert all(e["text"].startswith("Dispatcher approved replan ")
               for e in approved)
    # The baseline never replans (idle-only dispatch, no recalls), so
    # its HITL replay has the flag and empty queues but no approvals --
    # and its measured outcome is identical to the base baseline.
    baseline_doc = _load("replay-seed0-baseline-hitl.json")
    assert baseline_doc["hitl"] is True
    assert all("queue" in t for t in baseline_doc["ticks"])
    assert not any(t["queue"] for t in baseline_doc["ticks"])
    assert not any(e["kind"] == "replan_approved"
                   for e in baseline_doc["events"])
    base_baseline = _load("replay-seed0-baseline.json")
    assert baseline_doc["metrics"]["mean_response_s"] == \
        base_baseline["metrics"]["mean_response_s"]
    for policy in ("agents", "baseline"):
        base_doc = _load(f"replay-seed0-{policy}.json")
        assert "hitl" not in base_doc
        assert not any("queue" in t for t in base_doc["ticks"])


def test_seed0_base_agents_beat_baseline():
    # Day 2/3 measured seed-0 values, reproduced by the committed files.
    agents = _load("replay-seed0-agents.json")["metrics"]
    baseline = _load("replay-seed0-baseline.json")["metrics"]
    assert abs(agents["mean_response_s"] - 158.3) < 1.0
    assert abs(baseline["mean_response_s"] - 181.7) < 1.0
    assert agents["mean_response_s"] < baseline["mean_response_s"]
    assert agents["coverage_300s"] == 1.0
    assert agents["responded"] == 6 and baseline["responded"] == 6


def test_branch_files_carry_their_injection():
    for kind in ("bridge", "casualties", "weather"):
        for policy in ("agents", "baseline"):
            doc = _load(f"replay-seed0-{policy}-{kind}.json")
            assert len(doc["injected"]) == 1
            assert doc["injected"][0]["kind"] == kind
            assert doc["injected"][0]["tick"] == 60
            assert any(e["kind"] == "event" for e in doc["events"])


def test_base_files_have_no_injection():
    for policy in ("agents", "baseline"):
        doc = _load(f"replay-seed0-{policy}.json")
        assert doc["injected"] == []


def test_branch_prefix_matches_base_prefix():
    # Ticks 0..59 (before the tick-60 injection) are identical to base.
    for kind in ("bridge", "casualties"):
        for policy in ("agents", "baseline"):
            base = _load(f"replay-seed0-{policy}.json")["ticks"]
            branch = _load(f"replay-seed0-{policy}-{kind}.json")["ticks"]
            assert branch[:60] == base[:60]


def test_index_references_only_existing_replay_files():
    html = open(os.path.join(FRONTEND, "index.html"),
                encoding="utf-8").read()
    for name in re.findall(r"replay-[a-z0-9\-]+\.json", html):
        assert os.path.exists(os.path.join(FRONTEND, name)), name


def test_index_uses_the_v1_icon_not_the_z_mark():
    html = open(os.path.join(FRONTEND, "index.html"),
                encoding="utf-8").read()
    assert "spacelys-icon-v1.webp" in html
    assert "spacelys-mark.png" not in html


def test_brand_assets_v1_icon_present_z_mark_retired():
    assert os.path.exists(os.path.join(ASSETS, "spacelys-icon-v1.webp"))
    assert not os.path.exists(os.path.join(ASSETS, "spacelys-mark.png"))
    # The v1 icon is the byte-identical restore from the brand kit.
    with open(os.path.join(ASSETS, "spacelys-icon-v1.webp"), "rb") as fh:
        assert fh.read(12)[8:12] == b"WEBP"


def test_event_feed_entries_have_text():
    doc = _load("replay-seed0-agents-bridge.json")
    assert doc["events"]
    for entry in doc["events"]:
        assert set(entry) == {"t", "tick", "kind", "text"}
        assert entry["text"]
        assert entry["t"] == entry["tick"] * 5


# --- Polish pass (Dec 4, 2026): audit-gap fixes pinned here. ---

def _index_html():
    return open(os.path.join(FRONTEND, "index.html"), encoding="utf-8").read()


def _readme():
    return open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()


def test_results_panel_carries_50_seed_numbers():
    # Gap 1: the demo page must show the measured thesis, not just the
    # seed-0 replay. All five headline figures, verbatim.
    html = _index_html()
    assert "50 seeded runs" in html
    assert "197.2s vs 206.9s" in html
    assert "4.7% faster" in html
    assert "79.0% → 81.7%" in html
    assert "294 / 300" in html
    assert "253 tests passing" in html


def test_board_footnote_labels_seed0_as_demo_replay():
    # Gap 1: the EOC board footnote must not read as the measured claim.
    html = _index_html()
    assert "seed 0 of 50" in html
    assert "single-scenario demo replay" in html
    assert "Final measured outcome" not in html


def test_demo_page_links_to_proof():
    # Gap 2: a judge on the demo link must reach the repo, README, evals.
    html = _index_html()
    assert "https://github.com/RwTraylor/sitrep" in html
    assert "https://github.com/RwTraylor/sitrep/blob/master/README.md" in html
    assert "https://github.com/RwTraylor/sitrep/tree/master/evals" in html
    assert "https://github.com/RwTraylor/sitrep/blob/master/evals/day4-50.json" in html


def test_eval_jsons_linked_from_page_exist():
    # Gap 2: the eval links must resolve to files actually in the repo
    # (evals/ is gitignored, so these are force-added — see commit).
    html = _index_html()
    for name in re.findall(r"evals/([a-z0-9\-]+\.json)", html):
        assert os.path.exists(os.path.join(ROOT, "evals", name)), name


def test_no_developer_failure_copy_and_retry_button_present():
    # Gap 8: judge-facing failure copy + a retry button, no CLI command.
    html = _index_html()
    assert "python -m src.replay" not in html
    assert "couldn't be loaded" in html
    assert "Retry loading replay" in html
    assert 'id="retry-load"' in html


def test_drone_panel_has_standby_state():
    # Gap 4: the aerial view + LIVE wording exist only while a drone is
    # airborne; otherwise the panel is a standby card.
    html = _index_html()
    assert 'id="cam-wrap" class="standby"' in html
    assert 'id="cam-standby"' in html
    assert "STANDBY — NO DRONE AIRBORNE" in html
    assert "camStandby" in html


def test_no_drones_finding_on_page():
    # Gap 9: the sharpest architecture finding is visible on the demo.
    html = _index_html()
    assert "No-drones drill" in html
    assert "0.0%" in html
    assert "drone survey loop" in html


def test_loading_skeletons_and_leaflet_guard_present():
    # Gap 5: first paint never reads as blank; a dead Leaflet CDN gets a
    # clear message instead of a silent death.
    html = _index_html()
    assert html.count('class="map-skel"') == 3
    assert "Loading map…" in html
    assert "Loading replay…" in html
    assert 'typeof L === "undefined"' in html
    assert "map library failed to load" in html
    assert "<noscript>" in html


def test_mobile_reorder_puts_demo_before_wall():
    # Gap 3: on phone widths the map/controls/board come before the wall.
    html = _index_html()
    assert "#layout { order: 1; }" in html
    assert "#wall { order: 2; }" in html


def test_docs_cite_v1_icon_and_esri_tiles():
    # Gap 6: no retired mark, no wrong tile source, in shipped docs.
    readme = _readme()
    deploy = open(os.path.join(FRONTEND, "DEPLOY.md"), encoding="utf-8").read()
    assert "spacelys-icon-v1.webp" in readme
    assert "spacelys-mark.png" not in readme
    assert "spacelys-mark.png" not in deploy
    assert "Esri World Dark Gray Canvas" in readme
    assert "OSM standard" not in readme
    assert "tile.openstreetmap.org" not in deploy
    assert "Esri World Dark Gray Canvas" in deploy


def test_drills_names_station3_units_correctly():
    # Gap 6: Station 3 (2nd in STATIONS order) is ENG-02/MED-02.
    # The wrong string stays only inside the gitignored run record.
    src = open(os.path.join(ROOT, "src", "drills.py"),
               encoding="utf-8").read()
    assert "ENG-02 + MED-02" in src
    assert "ENG-03" not in src
    assert "MED-03" not in src


def test_camera_count_claim_is_reconciled():
    # Gap 7: 117 is the opencam.live total (verified Dec 4, 2026); the
    # per-road list is the busiest roads, not an exhaustive sum.
    html = _index_html()
    assert "117 live road cameras" in html
    assert "busiest roads I-35: 33, I-10: 29, I-37: 14" in html
    readme = _readme()
    assert "117 live road cameras" in readme
    assert "verified Dec 4, 2026" in readme
