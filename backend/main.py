from __future__ import annotations

import json
import math
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import requests
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from neo4j import GraphDatabase
from pymongo import MongoClient

from backend.config import MONGO_DB, MONGO_URI, NEO4J_PASSWORD, NEO4J_URI, NEO4J_USER
from backend.routing import (
    attach_train_shapes,
    compare_routes,
    enrich_walk_segments_with_osrm,
    find_route,
    load_graph,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
ONCF_SHAPES_PATH = ROOT_DIR / "data" / "processed" / "oncf" / "shapes.json"
FRONTEND_DIR = ROOT_DIR / "frontend"

NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_TIMEOUT_S = 5.0
OSRM_BASE_URL = "https://router.project-osrm.org/route/v1/driving"
HTTP_USER_AGENT = "morocco-smart-mobility/1.0"

_mongo_client: MongoClient | None = None
_neo4j_driver = None
_geojson_collection: dict[str, Any] | None = None
_geojson_by_route_id: dict[str, dict[str, Any]] | None = None
_geojson_by_line_ref: dict[str, dict[str, Any]] | None = None


def _get_mongo_client() -> MongoClient:
    global _mongo_client
    if _mongo_client is None:
        _mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    return _mongo_client


def _get_db():
    return _get_mongo_client()[MONGO_DB]


def _get_neo4j_driver():
    global _neo4j_driver
    if _neo4j_driver is None:
        _neo4j_driver = GraphDatabase.driver(
            NEO4J_URI,
            auth=(NEO4J_USER, NEO4J_PASSWORD),
        )
    return _neo4j_driver


def _get_active_blocked_stops() -> set[str]:
    db = _get_db()
    cursor = db["perturbations"].find({"active": True}, {"stop_id": 1, "_id": 0})
    return {str(doc["stop_id"]) for doc in cursor if doc.get("stop_id")}


def _load_geojson_index() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    global _geojson_collection, _geojson_by_route_id, _geojson_by_line_ref
    if _geojson_by_route_id is not None and _geojson_by_line_ref is not None:
        return _geojson_by_route_id, _geojson_by_line_ref

    by_route_id: dict[str, dict[str, Any]] = {}
    by_line_ref: dict[str, dict[str, Any]] = {}
    collection: dict[str, Any] = {"type": "FeatureCollection", "features": []}

    geojson_paths = sorted((ROOT_DIR / "data" / "raw").glob("*/Lignes.geojson"))
    for gj_path in geojson_paths:
        city_name = gj_path.parent.name
        with open(gj_path, encoding="utf-8") as f:
            city_collection = json.load(f)
        for feature in city_collection.get("features", []):
            props = feature.setdefault("properties", {})
            props.setdefault("city", city_name)
            relation_id = props.get("relation_id")
            if relation_id is not None:
                by_route_id[str(relation_id)] = feature
            line_ref = props.get("line_ref")
            if line_ref is not None and str(line_ref) not in by_line_ref:
                by_line_ref[str(line_ref)] = feature
            collection["features"].append(feature)

    if ONCF_SHAPES_PATH.exists():
        with open(ONCF_SHAPES_PATH, encoding="utf-8") as f:
            oncf_shapes = json.load(f)
        by_key = oncf_shapes.get("by_key", {})
        features = collection.setdefault("features", [])
        for line_ref, coords in by_key.items():
            if not isinstance(coords, list) or len(coords) < 2:
                continue
            feature = {
                "type": "Feature",
                "properties": {
                    "line_ref": str(line_ref),
                    "mode": "train",
                    "name": f"ONCF {line_ref}",
                    "color": "#7c3aed",
                },
                "geometry": {
                    "type": "LineString",
                    "coordinates": coords,
                },
            }
            features.append(feature)
            by_line_ref.setdefault(str(line_ref), feature)

    _geojson_collection = collection
    _geojson_by_route_id = by_route_id
    _geojson_by_line_ref = by_line_ref
    return by_route_id, by_line_ref


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


def _fetch_nominatim_geocode(q: str, city: str, limit: int = 5) -> list[dict[str, Any]]:
    """Interroge Nominatim (OpenStreetMap) sans clé API pour les rues et adresses."""
    cleaned_q = q.strip()
    if not cleaned_q:
        return []

    query = cleaned_q
    if city and city.strip() and city.strip().lower() not in cleaned_q.lower():
        query = f"{cleaned_q}, {city.strip()}"

    try:
        resp = requests.get(
            NOMINATIM_SEARCH_URL,
            params={
                "q": query,
                "format": "json",
                "limit": limit,
                "countrycodes": "ma",
            },
            headers={"User-Agent": HTTP_USER_AGENT},
            timeout=NOMINATIM_TIMEOUT_S,
        )
        resp.raise_for_status()
        payload = resp.json()
    except Exception:
        return []

    if not isinstance(payload, list):
        return []

    results: list[dict[str, Any]] = []
    for item in payload:
        try:
            lat = float(item["lat"])
            lon = float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue

        display_name = str(item.get("display_name") or "").strip()
        short_name = str(item.get("name") or "").strip()
        if not short_name and display_name:
            short_name = display_name.split(",")[0].strip()
        if not short_name:
            continue

        results.append(
            {
                "type": "place",
                "stop_id": None,
                "stop_name": short_name,
                "name": short_name,
                "label": display_name or short_name,
                "lat": lat,
                "lon": lon,
                "layer": str(item.get("type") or item.get("class") or ""),
                "locality": city.strip() if city else "",
                "source": "nominatim",
            }
        )
    return results


async def fetch_osrm_geometry(waypoints: list[tuple[float, float]]) -> dict[str, Any] | None:
    """
    waypoints : liste de tuples (lat, lon) dans l'ordre du trajet.
    Retourne la géométrie GeoJSON (LineString) + distance (m) + durée (s).
    """
    if len(waypoints) < 2:
        return None

    coords_str = ";".join(f"{lon},{lat}" for lat, lon in waypoints)
    url = f"{OSRM_BASE_URL}/{coords_str}"
    params = {"overview": "full", "geometries": "geojson"}

    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.get(
                url,
                params=params,
                headers={"User-Agent": HTTP_USER_AGENT},
            )
            if resp.status_code != 200:
                print(f"[OSRM] Erreur HTTP {resp.status_code}: {resp.text[:200]}")
                return None
            data = resp.json()
    except Exception as exc:
        print(f"[OSRM] Exception: {exc}")
        return None

    routes = data.get("routes", [])
    if not routes:
        return None

    route = routes[0]
    return {
        "geometry": route["geometry"],
        "distance_m": route["distance"],
        "duration_s": route["duration"],
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    global _mongo_client, _neo4j_driver
    if _mongo_client is not None:
        _mongo_client.close()
        _mongo_client = None
    if _neo4j_driver is not None:
        _neo4j_driver.close()
        _neo4j_driver = None


app = FastAPI(
    title="Morocco Smart Mobility API",
    description="API de mobilité multimodale (MongoDB + Neo4j + NetworkX)",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check() -> dict[str, Any]:
    mongo_status = "error"
    mongo_counts: dict[str, int] = {}
    neo4j_status = "error"
    graph_stats: dict[str, int] = {}
    errors: dict[str, str] = {}

    try:
        client = _get_mongo_client()
        client.admin.command("ping")
        db = client[MONGO_DB]
        mongo_counts = {
            "stops": db["stops"].count_documents({}),
            "routes": db["routes"].count_documents({}),
            "perturbations": db["perturbations"].count_documents({"active": True}),
            "schedules": db["schedules"].count_documents({}),
        }
        mongo_status = "ok"
    except Exception as exc:  # pragma: no cover - diagnostic path
        errors["mongodb"] = str(exc)

    try:
        driver = _get_neo4j_driver()
        with driver.session() as session:
            session.run("RETURN 1 AS ok").single()
        neo4j_status = "ok"
    except Exception as exc:  # pragma: no cover - diagnostic path
        errors["neo4j"] = str(exc)

    try:
        graph = load_graph()
        graph_stats = {
            "nodes": graph.number_of_nodes(),
            "edges": graph.number_of_edges(),
        }
    except Exception as exc:  # pragma: no cover - diagnostic path
        errors["graph"] = str(exc)

    overall = "ok" if mongo_status == "ok" and neo4j_status == "ok" else "degraded"
    response: dict[str, Any] = {
        "status": overall,
        "mongodb": mongo_status,
        "neo4j": neo4j_status,
        "mongo_counts": mongo_counts,
        "graph": graph_stats,
    }
    if errors:
        response["errors"] = errors
    return response


@app.get("/geocode")
def geocode(
    q: str = Query(..., min_length=1, description="Nom d'arrêt, rue, avenue ou lieu"),
    city: str = Query(default="", description="Ville de référence pour le centrage (optionnel)"),
    limit: int = Query(default=10, ge=1, le=30),
) -> list[dict[str, Any]]:
    db = _get_db()
    cleaned_q = q.strip()
    if not cleaned_q:
        return []

    pattern = re.escape(cleaned_q)
    regex = {"$regex": pattern, "$options": "i"}
    mongo_cursor = (
        db["stops"]
        .find({"$or": [{"stop_name": regex}, {"stop_name_ar": regex}]}, {"_id": 0})
        .sort("stop_name", 1)
        .limit(limit)
    )

    combined: list[dict[str, Any]] = []
    for doc in mongo_cursor:
        stop_name = doc.get("stop_name", "")
        combined.append(
            {
                "type": "stop",
                "stop_id": doc["stop_id"],
                "stop_name": stop_name,
                "name": stop_name,
                "label": stop_name,
                "lat": float(doc["lat"]),
                "lon": float(doc["lon"]),
                "lines": doc.get("lines", []),
                "modes": doc.get("modes", []),
                "source": "mongodb",
            }
        )

    nominatim_limit = max(1, min(limit, 5))
    nominatim_results = _fetch_nominatim_geocode(cleaned_q, city=city, limit=nominatim_limit)
    combined.extend(nominatim_results)
    return combined


@app.get("/stops")
def search_stops(
    q: str | None = Query(default=None, description="Filtre sur le nom d'arrêt"),
    city: str | None = Query(default=None, description="Filtre par ville"),
    limit: int = Query(default=20, ge=1, le=2000),
) -> list[dict[str, Any]]:
    db = _get_db()
    query: dict[str, Any] = {}
    if city and city.strip():
        query["city"] = {"$regex": f"^{re.escape(city.strip())}$", "$options": "i"}
    if q and q.strip():
        pattern = re.escape(q.strip())
        regex = {"$regex": pattern, "$options": "i"}
        query["$or"] = [
            {"stop_name": regex},
            {"stop_name_ar": regex},
            {"name": regex},
        ]

    cursor = (
        db["stops"]
        .find(query, {"_id": 0})
        .sort([("stop_name", 1), ("name", 1)])
        .limit(limit)
    )
    return list(cursor)


@app.get("/stops/nearby")
def get_nearby_stops(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius: float = Query(default=500.0, gt=0.0, le=20000.0),
    limit: int = Query(default=20, ge=1, le=200),
) -> list[dict[str, Any]]:
    db = _get_db()
    cursor = db["stops"].find(
        {
            "location": {
                "$near": {
                    "$geometry": {
                        "type": "Point",
                        "coordinates": [lon, lat],
                    },
                    "$maxDistance": radius,
                }
            }
        },
        {"_id": 0},
    ).limit(limit)

    results: list[dict[str, Any]] = []
    for doc in cursor:
        doc["distance_m"] = round(
            _haversine_m(lat, lon, float(doc["lat"]), float(doc["lon"])),
            1,
        )
        results.append(doc)
    return results


@app.get("/routes")
def list_routes(
    mode: str | None = Query(default=None, description="Filtre par mode (ex. bus, tram)"),
    city: str | None = Query(default=None, description="Filtre par ville (ex. rabat_sale)"),
) -> list[dict[str, Any]]:
    db = _get_db()
    query: dict[str, Any] = {}
    if mode and mode.strip():
        query["mode"] = mode.strip().lower()
    if city and city.strip():
        query["city"] = city.strip().lower()

    cursor = (
        db["routes"]
        .find(query, {"_id": 0, "stops": 0})
        .sort([("mode", 1), ("line_ref", 1), ("route_id", 1)])
    )
    return list(cursor)


@app.get("/routes/geojson")
def get_routes_geojson() -> dict[str, Any]:
    _load_geojson_index()
    return _geojson_collection or {"type": "FeatureCollection", "features": []}


@app.get("/routes/{route_id}")
def get_route_detail(route_id: str) -> dict[str, Any]:
    db = _get_db()
    route = db["routes"].find_one({"route_id": str(route_id)}, {"_id": 0})
    if route is None:
        raise HTTPException(
            status_code=404,
            detail=f"Ligne/direction introuvable : {route_id}",
        )

    by_route_id, by_line_ref = _load_geojson_index()
    geojson = by_route_id.get(str(route_id)) or by_line_ref.get(
        str(route.get("line_ref", ""))
    )
    route["geojson"] = geojson
    return route


@app.get("/perturbations")
def list_perturbations() -> list[dict[str, Any]]:
    db = _get_db()
    return list(db["perturbations"].find({"active": True}, {"_id": 0}))


@app.post("/perturbations")
def add_perturbation(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    stop_id = str(payload.get("stop_id") or "").strip()
    if not stop_id:
        raise HTTPException(status_code=400, detail="stop_id est obligatoire")
    doc = {
        "type": str(payload.get("type") or "stop_closed"),
        "stop_id": stop_id,
        "reason": str(payload.get("reason") or "Arrêt fermé"),
        "active": True,
    }
    db = _get_db()
    db["perturbations"].update_one(
        {"stop_id": stop_id}, {"$set": doc}, upsert=True
    )
    return {"ok": True, "perturbation": doc}


@app.delete("/perturbations/{stop_id}")
def remove_perturbation(stop_id: str) -> dict[str, Any]:
    db = _get_db()
    res = db["perturbations"].delete_many({"stop_id": str(stop_id).strip()})
    return {"ok": True, "deleted": res.deleted_count}


@app.get("/route")
def compute_route(
    from_stop: str = Query(..., description="stop_id de départ"),
    to_stop: str = Query(..., description="stop_id d'arrivée"),
    transfer_penalty_s: float = Query(
        default=900.0,
        ge=0.0,
        description="Pénalité en secondes par correspondance",
    ),
    departure_time: str = Query(
        default="08:00",
        description="Heure de départ au format HH:MM",
    ),
    criterion: str = Query(
        default="time",
        description="Critère d'optimisation : time, transfers, walk",
    ),
) -> dict[str, Any]:
    blocked_stops = _get_active_blocked_stops()
    result = find_route(
        from_stop,
        to_stop,
        transfer_penalty_s=transfer_penalty_s,
        blocked_stops=blocked_stops,
        departure_time=departure_time,
        criterion=criterion,
    )
    if not result["found"]:
        raise HTTPException(
            status_code=404,
            detail=result.get("error", "Aucun itinéraire trouvé"),
        )

    result = enrich_walk_segments_with_osrm(result)
    result = attach_train_shapes(result)
    return result


@app.get("/route/compare")
def compute_route_comparison(
    from_stop: str = Query(..., description="stop_id de départ"),
    to_stop: str = Query(..., description="stop_id d'arrivée"),
    departure_time: str = Query(default="08:00", description="Heure de départ HH:MM"),
) -> dict[str, Any]:
    blocked_stops = _get_active_blocked_stops()
    return compare_routes(
        from_stop,
        to_stop,
        departure_time=departure_time,
        blocked_stops=blocked_stops,
    )


@app.get("/route/osrm")
async def get_osrm_route(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
):
    result = await fetch_osrm_geometry([(start_lat, start_lon), (end_lat, end_lon)])
    if not result:
        raise HTTPException(status_code=502, detail="Impossible de calculer la route via OSRM")
    return result


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
