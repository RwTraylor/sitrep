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


def test_all_eight_replay_files_exist():
    names = sorted(os.path.basename(p) for p in glob.glob(
        os.path.join(FRONTEND, "replay-*.json")))
    assert names == [
        "replay-seed0-agents-bridge.json",
        "replay-seed0-agents-casualties.json",
        "replay-seed0-agents-weather.json",
        "replay-seed0-agents.json",
        "replay-seed0-baseline-bridge.json",
        "replay-seed0-baseline-casualties.json",
        "replay-seed0-baseline-weather.json",
        "replay-seed0-baseline.json",
    ]


def test_replay_doc_top_level_keys(replay_doc):
    name, doc = replay_doc
    assert set(doc) == DOC_KEYS, name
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
        assert set(tick) == TICK_KEYS, name
        assert len(tick["units"]) == 16
        for unit in tick["units"]:
            assert set(unit) == UNIT_KEYS, name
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
