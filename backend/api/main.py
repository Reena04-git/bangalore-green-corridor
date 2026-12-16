"""Read-only API that serves recorded simulation replays and evaluation results.

The simulation itself (SUMO + agents) runs offline and writes JSON files; this
service only exposes them, so it needs no SUMO installation and starts fast.

Environment variables
    DATA_DIR         folder that holds replays/ and web_results.json (default: <repo>/results)
    ALLOWED_ORIGINS  comma-separated CORS origins, or * (default: *)
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("DATA_DIR", REPO_ROOT / "results"))
REPLAY_DIR = DATA_DIR / "replays"
RESULTS_FILE = DATA_DIR / "web_results.json"
SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]+$")

app = FastAPI(
    title="Bangalore Green Corridor API",
    description="Serves recorded multi-agent emergency green-corridor simulations (SUMO) and evaluation results.",
    version="1.0.0",
)

_origins = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_methods=["GET"],
    allow_headers=["*"],
)


def _listing_entry(path: Path) -> dict[str, Any] | None:
    """Read only the header of a replay file and describe it."""
    try:
        with path.open(encoding="utf-8") as handle:
            header = json.load(handle).get("header", {})
    except (OSError, ValueError):
        return None
    return {
        "id": path.stem,
        "area": header.get("area"),
        "scenario": header.get("scenario"),
        "controller": header.get("controller"),
        "seed": header.get("seed"),
        "route_id": header.get("route_id"),
        "size_kb": round(path.stat().st_size / 1024),
    }


@lru_cache(maxsize=1)
def _listing() -> tuple[dict[str, Any], ...]:
    if not REPLAY_DIR.is_dir():
        return ()
    entries = []
    for path in sorted(REPLAY_DIR.glob("*.json")):
        if path.name == "index.json":
            continue
        entry = _listing_entry(path)
        if entry and entry["scenario"] and entry["controller"]:
            entries.append(entry)
    return tuple(entries)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "replays": len(_listing()), "results_available": RESULTS_FILE.is_file()}


@app.get("/api/replays")
def list_replays() -> JSONResponse:
    return JSONResponse(list(_listing()), headers={"Cache-Control": "public, max-age=300"})


@app.get("/api/replays/{replay_id}")
def get_replay(replay_id: str) -> FileResponse:
    known = {entry["id"] for entry in _listing()}
    if not SAFE_ID.match(replay_id) or replay_id not in known:
        raise HTTPException(status_code=404, detail="replay not found")
    return FileResponse(
        REPLAY_DIR / f"{replay_id}.json",
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/results")
def get_results() -> FileResponse:
    if not RESULTS_FILE.is_file():
        raise HTTPException(status_code=404, detail="results not built; run scripts/build_web_results.py")
    return FileResponse(
        RESULTS_FILE,
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=300"},
    )
