# SITREP deployment — GitHub Pages

Live page: https://rwtraylor.github.io/sitrep/frontend/

Repo: https://github.com/RwTraylor/sitrep (public). No other repo exists
for this project — do not create one.

## What is already done (Dec 3, 2026)

- Repo `RwTraylor/sitrep` exists; local remote `origin` points at it.
- GitHub Pages is enabled on **master, root** (repo Settings → Pages →
  Deploy from a branch → master → / (root)).
- The playable page is `frontend/index.html` plus its replay JSONs
  (`frontend/replay-seed0-*.json`, 8 files) and the Spacelys mark
  (`frontend/assets/spacelys-icon-v1.webp`).
- `frontend/.nojekyll` is present so Pages serves the underscore-free
  static files as-is (no Jekyll processing).

## How a deploy works

There is no build step. The frontend loads its replay JSONs with
relative `fetch()` calls, so it deploys as-is:

```bash
cd ~/workspace/goals/zyrelyx-global-ai-hackathon-verdict-entry/sitrep
# regenerate replay data after sim changes:
.venv/bin/python -m src.replay --seed 0 --policy agents \
  --out frontend/replay-seed0-agents.json
.venv/bin/python -m src.replay --seed 0 --policy baseline \
  --out frontend/replay-seed0-baseline.json
for ev in bridge casualties weather; do
  .venv/bin/python -m src.replay --seed 0 --policy agents --event $ev \
    --out frontend/replay-seed0-agents-$ev.json
  .venv/bin/python -m src.replay --seed 0 --policy baseline --event $ev \
    --out frontend/replay-seed0-baseline-$ev.json
done
.venv/bin/python -m pytest tests/ -q
git add -A && git commit -m "Day N: ..." && git push origin master
```

GitHub Pages rebuilds on every push to master (usually live within a
minute or two; hard-refresh the page if it looks stale).

## Verify after a push

```bash
for f in index.html replay-seed0-agents.json replay-seed0-baseline.json \
  replay-seed0-agents-bridge.json replay-seed0-agents-casualties.json \
  replay-seed0-agents-weather.json replay-seed0-baseline-bridge.json \
  replay-seed0-baseline-casualties.json replay-seed0-baseline-weather.json \
  assets/spacelys-icon-v1.webp; do
  curl -s -o /dev/null -w "%{http_code} $f\n" \
    "https://rwtraylor.github.io/sitrep/frontend/$f"
done
```

All 10 should return 200. If the page loads but the map is empty, the
usual cause is a missing or stale replay JSON (the page shows a
"Replay data not found yet" status line in that case).

## Notes

- Map tiles are Esri World Dark Gray Canvas
  (server.arcgisonline.com, no key). CARTO dark_all
  was tried Dec 3 and requires an API key — watermarked without one —
  so it is not used. The drone camera and satellite overview use Esri
  World Imagery tiles.
- Leaflet loads from unpkg CDN. If that CDN fails, the page shows a
  clear message instead of a blank map (see `index.html` — the script
  checks for `L` before building the maps).
