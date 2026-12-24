from __future__ import annotations

import heapq
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import networkx as nx
import requests
from neo4j import GraphDatabase

from backend import config
from backend.config import NEO4J_PASSWORD, NEO4J_URI, NEO4J_USER

OSRM_FOOT_URL = "https://router.project-osrm.org/route/v1/foot"
OSRM_TIMEOUT_S = 6.0

_GRAPH_CACHE: nx.MultiDiGraph | None = None
_WALK_GEOMETRY_CACHE: dict[
    tuple[float, float, float, float],
    tuple[dict[str, Any], str, float | None, float | None],
] = {}


def _format_hhmm(start_hhmm: str, add_seconds: float) -> str:
    try:
        dt = datetime.strptime(start_hhmm.strip(), "%H:%M")
    except ValueError:
        dt = datetime.strptime("08:00", "%H:%M")
    return (dt + timedelta(seconds=max(0.0, add_seconds))).strftime("%H:%M")


def load_graph(force_reload: bool = False) -> nx.MultiDiGraph:
    """Charge le graphe orienté pondéré (:Stop, :NEXT, :TRANSFER) depuis Neo4j."""
    global _GRAPH_CACHE
    if _GRAPH_CACHE is not None and not force_reload:
        return _GRAPH_CACHE

    if not NEO4J_PASSWORD:
        raise ValueError(
            "NEO4J_PASSWORD est vide. Renseignez NEO4J_PASSWORD dans le fichier .env "
            "avant de charger le graphe depuis Neo4j."
        )

    graph = nx.MultiDiGraph()

    with GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)) as driver:
        with driver.session() as session:
            stops_result = session.run(
                """
                MATCH (s:Stop)
                RETURN s.stop_id AS stop_id,
                       s.name AS name,
                       s.lat AS lat,
                       s.lon AS lon,
                       s.city AS city
                """
            )
            for row in stops_result:
                stop_id = str(row["stop_id"])
                graph.add_node(
                    stop_id,
                    stop_id=stop_id,
                    name=row["name"] or "",
                    lat=float(row["lat"]),
                    lon=float(row["lon"]),
                    city=row["city"] or "",
                )

            next_result = session.run(
                """
                MATCH (a:Stop)-[r:NEXT]->(b:Stop)
                RETURN a.stop_id AS from_stop_id,
                       b.stop_id AS to_stop_id,
                       r.route_id AS route_id,
                       r.line_ref AS line_ref,
                       r.mode AS mode,
                       r.distance_m AS distance_m,
                       r.duration_s AS duration_s,
                       r.geometry AS geometry,
                       r.city AS city
                """
            )
            for row in next_result:
                duration_s = float(row["duration_s"])
                graph.add_edge(
                    str(row["from_stop_id"]),
                    str(row["to_stop_id"]),
                    edge_type="NEXT",
                    route_id=str(row["route_id"] or ""),
                    line_ref=str(row["line_ref"] or ""),
                    mode=str(row["mode"] or "bus"),
                    distance_m=float(row["distance_m"]),
                    duration_s=duration_s,
                    weight=duration_s,
                    geometry=str(row["geometry"] or ""),
                    city=row["city"] or "",
                )

            transfer_result = session.run(
                """
                MATCH (a:Stop)-[r:TRANSFER]->(b:Stop)
                RETURN a.stop_id AS from_stop_id,
                       b.stop_id AS to_stop_id,
                       r.distance_m AS distance_m,
                       r.duration_s AS duration_s,
                       r.city AS city
                """
            )
            for row in transfer_result:
                duration_s = float(row["duration_s"])
                graph.add_edge(
                    str(row["from_stop_id"]),
                    str(row["to_stop_id"]),
                    edge_type="TRANSFER",
                    route_id="",
                    line_ref="WALK",
                    mode="walk",
                    distance_m=float(row["distance_m"]),
                    duration_s=duration_s,
                    weight=duration_s,
                    geometry="",
                    city=row["city"] or "",
                )

    _GRAPH_CACHE = graph
    return graph


def _stop_info(graph: nx.MultiDiGraph, stop_id: str) -> dict[str, Any]:
    data = graph.nodes[stop_id]
    return {
        "stop_id": stop_id,
        "name": data.get("name", ""),
        "lat": data.get("lat"),
        "lon": data.get("lon"),
    }


def _parse_edge_geometry_lonlat(edge: dict[str, Any]) -> list[list[float]]:
    """Convertit r.geometry (JSON de [lat, lon]) en [[lon, lat], ...] pour GeoJSON."""
    raw = edge.get("geometry") or ""
    if not raw:
        return []
    try:
        pts = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(pts, list) or len(pts) < 2:
            return []
        return [[float(lon), float(lat)] for lat, lon in pts]
    except Exception:
        return []


def _empty_result(error: str) -> dict[str, Any]:
    return {
        "found": False,
        "error": error,
        "total_distance_m": 0.0,
        "total_duration_s": 0.0,
        "transfers_count": 0,
        "steps": [],
        "segments": [],
    }


def _build_route_response(
    graph: nx.MultiDiGraph,
    from_stop_id: str,
    edge_path: list[tuple[str, str, dict[str, Any]]],
) -> dict[str, Any]:
    if not edge_path:
        origin = _stop_info(graph, from_stop_id)
        return {
            "found": True,
            "total_distance_m": 0.0,
            "total_duration_s": 0.0,
            "transfers_count": 0,
            "steps": [
                {
                    "action": "arrive",
                    "stop_id": origin["stop_id"],
                    "stop_name": origin["name"],
                    "lat": origin["lat"],
                    "lon": origin["lon"],
                    "line_ref": None,
                    "mode": None,
                    "distance_m": 0.0,
                    "duration_s": 0.0,
                }
            ],
            "segments": [],
        }

    segments: list[dict[str, Any]] = []
    for u, v, edge in edge_path:
        line_ref = edge["line_ref"]
        mode = edge["mode"]
        dist = edge["distance_m"]
        dur = edge["duration_s"]
        edge_coords = _parse_edge_geometry_lonlat(edge)

        if (
            segments
            and segments[-1]["line_ref"] == line_ref
            and segments[-1]["mode"] == mode
        ):
            seg = segments[-1]
            seg["to_stop"] = _stop_info(graph, v)
            seg["stops_count"] += 1
            seg["distance_m"] = round(seg["distance_m"] + dist, 1)
            seg["duration_s"] = round(seg["duration_s"] + dur, 1)
            if edge_coords:
                existing = (seg.get("geometry") or {}).get("coordinates") or []
                if existing and existing[-1] == edge_coords[0]:
                    combined = existing + edge_coords[1:]
                else:
                    combined = existing + edge_coords
                seg["geometry"] = {"type": "LineString", "coordinates": combined}
                seg["geometry_source"] = "neo4j_edge"
        else:
            new_seg: dict[str, Any] = {
                "line_ref": line_ref,
                "mode": mode,
                "from_stop": _stop_info(graph, u),
                "to_stop": _stop_info(graph, v),
                "stops_count": 2,
                "distance_m": round(dist, 1),
                "duration_s": round(dur, 1),
            }
            if edge_coords:
                new_seg["geometry"] = {"type": "LineString", "coordinates": edge_coords}
                new_seg["geometry_source"] = "neo4j_edge"
            segments.append(new_seg)

    first_edge = edge_path[0][2]
    origin = _stop_info(graph, from_stop_id)
    steps: list[dict[str, Any]] = [
        {
            "action": "walk" if first_edge["edge_type"] == "TRANSFER" else "board",
            "stop_id": origin["stop_id"],
            "stop_name": origin["name"],
            "lat": origin["lat"],
            "lon": origin["lon"],
            "line_ref": first_edge["line_ref"],
            "mode": first_edge["mode"],
            "distance_m": 0.0,
            "duration_s": 0.0,
        }
    ]

    for idx, (_u, v, edge) in enumerate(edge_path):
        stop = _stop_info(graph, v)
        is_last = idx == len(edge_path) - 1
        prev_edge = edge_path[idx - 1][2] if idx > 0 else None

        if is_last:
            action = "arrive"
        elif edge["edge_type"] == "TRANSFER":
            action = "transfer"
        elif prev_edge is not None and (
            prev_edge["edge_type"] == "TRANSFER"
            or prev_edge["line_ref"] != edge["line_ref"]
        ):
            action = "change_line"
        else:
            action = "ride"

        steps.append(
            {
                "action": action,
                "stop_id": stop["stop_id"],
                "stop_name": stop["name"],
                "lat": stop["lat"],
                "lon": stop["lon"],
                "line_ref": edge["line_ref"],
                "mode": edge["mode"],
                "distance_m": round(edge["distance_m"], 1),
                "duration_s": round(edge["duration_s"], 1),
            }
        )

    total_distance_m = round(sum(e["distance_m"] for _, _, e in edge_path), 1)
    total_duration_s = round(sum(e["duration_s"] for _, _, e in edge_path), 1)
    transit_segments = [seg for seg in segments if seg["mode"] != "walk"]
    transfers_count = max(0, len(transit_segments) - 1)

    return {
        "found": True,
        "total_distance_m": total_distance_m,
        "total_duration_s": total_duration_s,
        "transfers_count": transfers_count,
        "steps": steps,
        "segments": segments,
    }


def _dijkstra_route(
    graph: nx.MultiDiGraph,
    src: str,
    dst: str,
    transfer_penalty_s: float,
    max_transfer_walk_m: float | None,
    blocked_stops: set[str] | None = None,
    criterion: str = "time",
) -> list[tuple[str, str, dict[str, Any]]] | None:
    blocked = blocked_stops or set()
    if src in blocked or dst in blocked:
        return None

    # État = (stop_id, active_line, active_mode, on_transfer)
    start_state = (src, None, None, False)
    dist: dict[tuple[str, str | None, str | None, bool], float] = {start_state: 0.0}
    prev: dict[
        tuple[str, str | None, str | None, bool],
        tuple[tuple[str, str | None, str | None, bool], str, str, dict[str, Any]],
    ] = {}

    effective_transfer_penalty = float(transfer_penalty_s)
    walk_factor = 1.0
    if criterion == "transfers":
        effective_transfer_penalty = max(effective_transfer_penalty, 1800.0)
    elif criterion == "walk":
        walk_factor = 4.0

    counter = 0
    heap: list[tuple[float, int, tuple[str, str | None, str | None, bool]]] = [
        (0.0, counter, start_state)
    ]
    goal_state: tuple[str, str | None, str | None, bool] | None = None

    while heap:
        cost, _tie, state = heapq.heappop(heap)
        if cost > dist.get(state, float("inf")):
            continue

        u, active_line, active_mode, on_transfer = state
        if u == dst:
            goal_state = state
            break

        for v, key_dict in graph[u].items():
            # Perturbation : ignorer les arrêts fermés
            if v in blocked:
                continue

            for edge in key_dict.values():
                duration_s = float(edge["duration_s"])
                distance_m = float(edge.get("distance_m", 0.0))

                if edge["edge_type"] == "NEXT":
                    line_ref = edge["line_ref"]
                    mode = edge["mode"]
                    if active_line is None or on_transfer or active_line == line_ref:
                        penalty = 0.0
                    else:
                        penalty = effective_transfer_penalty
                    if active_mode is not None and active_mode != mode:
                        penalty += 60.0
                    next_state = (v, line_ref, mode, False)
                    step_cost = duration_s + penalty
                else:
                    if (
                        max_transfer_walk_m is not None
                        and distance_m > max_transfer_walk_m
                    ):
                        continue
                    if active_line is None:
                        penalty = 0.0
                        next_state = (v, None, None, False)
                    elif not on_transfer:
                        penalty = effective_transfer_penalty
                        next_state = (v, active_line, active_mode, True)
                    else:
                        penalty = duration_s * 0.5
                        next_state = (v, active_line, active_mode, True)
                    step_cost = (duration_s * walk_factor) + penalty

                new_cost = cost + step_cost
                if new_cost < dist.get(next_state, float("inf")):
                    dist[next_state] = new_cost
                    prev[next_state] = (state, u, v, edge)
                    counter += 1
                    heapq.heappush(heap, (new_cost, counter, next_state))

    if goal_state is None:
        return None

    edge_path: list[tuple[str, str, dict[str, Any]]] = []
    curr = goal_state
    while curr in prev:
        parent_state, u, v, edge = prev[curr]
        edge_path.append((u, v, edge))
        curr = parent_state
    edge_path.reverse()
    return edge_path


def find_route(
    from_stop_id: str,
    to_stop_id: str,
    transfer_penalty_s: float = 420.0,
    max_transfer_walk_m: float = 900.0,
    graph: nx.MultiDiGraph | None = None,
    blocked_stops: set[str] | None = None,
    departure_time: str = "08:00",
    criterion: str = "time",
) -> dict[str, Any]:
    """
    Calcule l'itinéraire optimal par Dijkstra (sur graphe d'états) entre deux arrêts,
    en tenant compte de l'heure de départ, des perturbations (arrêts fermés) et du critère.
    """
    src = str(from_stop_id).strip()
    dst = str(to_stop_id).strip()
    blocked = {str(s).strip() for s in (blocked_stops or set()) if str(s).strip()}

    if graph is None:
        graph = load_graph()

    if src not in graph:
        return _empty_result(f"Arrêt de départ introuvable : {src}")
    if dst not in graph:
        return _empty_result(f"Arrêt d'arrivée introuvable : {dst}")
    if src in blocked:
        return _empty_result(f"L'arrêt de départ est fermé (perturbation) : {src}")
    if dst in blocked:
        return _empty_result(f"L'arrêt d'arrivée est fermé (perturbation) : {dst}")

    if src == dst:
        res = _build_route_response(graph, src, [])
        res["departure_time"] = departure_time
        res["arrival_time"] = departure_time
        res["walk_distance_m"] = 0.0
        res["criterion"] = criterion
        res["blocked_stops"] = sorted(blocked)
        return res

    edge_path = _dijkstra_route(
        graph,
        src,
        dst,
        transfer_penalty_s=float(transfer_penalty_s),
        max_transfer_walk_m=max_transfer_walk_m,
        blocked_stops=blocked,
        criterion=criterion,
    )
    if edge_path is None:
        edge_path = _dijkstra_route(
            graph,
            src,
            dst,
            transfer_penalty_s=float(transfer_penalty_s),
            max_transfer_walk_m=None,
            blocked_stops=blocked,
            criterion=criterion,
        )

    if edge_path is None:
        return _empty_result(f"Aucun itinéraire trouvé entre {src} et {dst}")

    res = _build_route_response(graph, src, edge_path)
    elapsed_s = 0.0
    walk_distance_m = 0.0
    for step in res["steps"]:
        elapsed_s += float(step.get("duration_s", 0.0))
        step["time"] = _format_hhmm(departure_time, elapsed_s)
    for seg in res["segments"]:
        if seg.get("mode") == "walk":
            walk_distance_m += float(seg.get("distance_m", 0.0))

    res["departure_time"] = departure_time
    res["arrival_time"] = _format_hhmm(departure_time, res["total_duration_s"])
    res["walk_distance_m"] = round(walk_distance_m, 1)
    res["criterion"] = criterion
    res["blocked_stops"] = sorted(blocked)
    return res


def compare_routes(
    from_stop_id: str,
    to_stop_id: str,
    departure_time: str = "08:00",
    blocked_stops: set[str] | None = None,
) -> dict[str, Any]:
    """Compare les 3 critères demandés : temps, correspondances, marche."""
    graph = load_graph()
    results: dict[str, Any] = {}
    for crit in ("time", "transfers", "walk"):
        results[crit] = find_route(
            from_stop_id=from_stop_id,
            to_stop_id=to_stop_id,
            graph=graph,
            blocked_stops=blocked_stops,
            departure_time=departure_time,
            criterion=crit,
        )
    return results


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def fetch_osrm_walk_geometry(
    from_lat: float,
    from_lon: float,
    to_lat: float,
    to_lon: float,
) -> tuple[dict[str, Any], str, float | None, float | None]:
    straight_line = {
        "type": "LineString",
        "coordinates": [[from_lon, from_lat], [to_lon, to_lat]],
    }

    cache_key = (
        round(from_lat, 5),
        round(from_lon, 5),
        round(to_lat, 5),
        round(to_lon, 5),
    )
    if cache_key in _WALK_GEOMETRY_CACHE:
        return _WALK_GEOMETRY_CACHE[cache_key]

    url = (
        f"{OSRM_FOOT_URL}/{from_lon},{from_lat};{to_lon},{to_lat}"
        "?overview=full&geometries=geojson"
    )
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "morocco-smart-mobility/1.0"},
            timeout=OSRM_TIMEOUT_S,
        )
        resp.raise_for_status()
        payload = resp.json()
        routes = payload.get("routes") or []
        if not routes:
            return straight_line, "straight_line", None, None

        first_route = routes[0]
        geometry = first_route.get("geometry") or {}
        coords = geometry.get("coordinates") or []
        if geometry.get("type") != "LineString" or len(coords) < 2:
            return straight_line, "straight_line", None, None

        dist_m = float(first_route["distance"]) if "distance" in first_route else None
        dur_s = float(first_route["duration"]) if "duration" in first_route else None
        result = (
            {"type": "LineString", "coordinates": coords},
            "osrm",
            dist_m,
            dur_s,
        )
        _WALK_GEOMETRY_CACHE[cache_key] = result
        return result
    except Exception:
        return straight_line, "straight_line", None, None


def enrich_walk_segments_with_osrm(result: dict[str, Any]) -> dict[str, Any]:
    """Enrichit chaque segment piéton avec la géométrie OSRM réelle (avec garde-fou anti-détour)."""
    updated_totals = False
    for seg in result.get("segments", []):
        if seg.get("mode") != "walk":
            continue
        from_info = seg.get("from_stop") or {}
        to_info = seg.get("to_stop") or {}
        if (
            from_info.get("lat") is None
            or from_info.get("lon") is None
            or to_info.get("lat") is None
            or to_info.get("lon") is None
        ):
            continue

        from_lat = float(from_info["lat"])
        from_lon = float(from_info["lon"])
        to_lat = float(to_info["lat"])
        to_lon = float(to_info["lon"])

        geometry, source, walk_dist_m, _walk_dur_s = fetch_osrm_walk_geometry(
            from_lat,
            from_lon,
            to_lat,
            to_lon,
        )
        direct_m = _haversine_m(from_lat, from_lon, to_lat, to_lon)
        is_detour_aberrant = (
            walk_dist_m is not None
            and direct_m > 0
            and walk_dist_m > max(1200.0, direct_m * 2.5)
        )

        if source == "osrm" and walk_dist_m is not None and not is_detour_aberrant:
            seg["geometry"] = geometry
            seg["geometry_source"] = source
            seg["distance_m"] = round(float(walk_dist_m), 1)
            seg["duration_s"] = round(float(walk_dist_m) / 1.4, 1)
            updated_totals = True
        else:
            seg["geometry"] = {
                "type": "LineString",
                "coordinates": [[from_lon, from_lat], [to_lon, to_lat]],
            }
            seg["geometry_source"] = "straight_line_guard"

    if updated_totals:
        segments = result.get("segments", [])
        result["total_distance_m"] = round(
            sum(float(seg.get("distance_m", 0.0)) for seg in segments), 1
        )
        result["total_duration_s"] = round(
            sum(float(seg.get("duration_s", 0.0)) for seg in segments), 1
        )

    return result


_SHAPES_CACHE: dict | None = None
_SHAPES_FILE = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "processed"
    / "oncf"
    / "shapes.json"
)


def _load_oncf_shapes() -> dict:
    global _SHAPES_CACHE
    if _SHAPES_CACHE is not None:
        return _SHAPES_CACHE
    if _SHAPES_FILE.exists():
        with open(_SHAPES_FILE, "r", encoding="utf-8") as f:
            _SHAPES_CACHE = json.load(f)
    else:
        _SHAPES_CACHE = {"by_key": {}, "by_shape_id": {}}
    return _SHAPES_CACHE


def _closest_idx(coords: list[list[float]], lat: float, lon: float) -> int:
    best_i = 0
    best_d = float("inf")
    for i, (clon, clat) in enumerate(coords):
        d = (clat - lat) ** 2 + (clon - lon) ** 2
        if d < best_d:
            best_d = d
            best_i = i
    return best_i


def _find_best_shape(
    shapes_data: dict,
    line_ref: str,
    from_lat: float,
    from_lon: float,
    to_lat: float,
    to_lon: float,
) -> list[list[float]] | None:
    by_shape_id = shapes_data.get("by_shape_id", {})
    by_key = shapes_data.get("by_key", {})

    candidates: list[list[float]] = []
    for c in by_shape_id.values():
        if isinstance(c, list) and len(c) >= 2:
            candidates.append(c)
    for c in by_key.values():
        if isinstance(c, list) and len(c) >= 2:
            candidates.append(c)

    if not candidates:
        return None

    best_coords = None
    best_score = float("inf")
    for c in candidates:
        i1 = _closest_idx(c, from_lat, from_lon)
        i2 = _closest_idx(c, to_lat, to_lon)
        d1 = (c[i1][1] - from_lat) ** 2 + (c[i1][0] - from_lon) ** 2
        d2 = (c[i2][1] - to_lat) ** 2 + (c[i2][0] - to_lon) ** 2
        score = d1 + d2
        if score < best_score:
            best_score = score
            best_coords = c

    return best_coords


_ALL_URBAN_SHAPES_CACHE: dict[str, Any] | None = None


def _load_all_urban_shapes() -> dict[str, Any]:
    global _ALL_URBAN_SHAPES_CACHE
    if _ALL_URBAN_SHAPES_CACHE is not None:
        return _ALL_URBAN_SHAPES_CACHE

    by_key: dict[str, list[list[float]]] = {}
    root_dir = Path(__file__).resolve().parent.parent

    for shape_path in sorted((root_dir / "data" / "processed").glob("*/shapes.json")):
        city = shape_path.parent.name
        if city == "oncf":
            continue
        try:
            with open(shape_path, encoding="utf-8") as f:
                data = json.load(f)
            for key, coords in (data.get("by_key") or {}).items():
                if isinstance(coords, list) and len(coords) >= 2:
                    by_key[f"{city}_{key}"] = coords
        except Exception:
            continue

    for gj_path in sorted((root_dir / "data" / "raw").glob("*/Lignes.geojson")):
        city = gj_path.parent.name
        try:
            with open(gj_path, encoding="utf-8") as f:
                fc = json.load(f)
        except Exception:
            continue
        for idx, feature in enumerate(fc.get("features", [])):
            geom = feature.get("geometry") or {}
            coords = geom.get("coordinates")
            props = feature.get("properties") or {}
            ref = str(props.get("line_ref") or props.get("ref") or f"{city}_{idx}")

            if geom.get("type") == "LineString" and isinstance(coords, list) and len(coords) >= 2:
                by_key[f"{city}_{ref}_{idx}"] = coords
            elif geom.get("type") == "MultiLineString" and isinstance(coords, list):
                for part_idx, part in enumerate(coords):
                    if isinstance(part, list) and len(part) >= 2:
                        by_key[f"{city}_{ref}_{idx}_{part_idx}"] = part

    try:
        from pymongo import MongoClient

        mongo_uri = getattr(config, "MONGO_URI", "mongodb://localhost:27017")
        mongo_db = getattr(
            config,
            "MONGO_DB_NAME",
            getattr(config, "MONGO_DB", "morocco_smart_mobility"),
        )
        routes_col = MongoClient(mongo_uri)[mongo_db]["routes"]
        for doc in routes_col.find(
            {"city": "casablanca", "line_ref": {"$in": ["BW1", "BW2"]}},
            {"city": 1, "line_ref": 1, "geometry": 1},
        ):
            geom = doc.get("geometry") or {}
            coords = geom.get("coordinates")
            if (
                geom.get("type") == "LineString"
                and isinstance(coords, list)
                and len(coords) >= 2
            ):
                prefix = f"casablanca_{doc['line_ref']}"
                for k in list(by_key.keys()):
                    if k.startswith(prefix):
                        del by_key[k]
                by_key[prefix] = coords
    except Exception:
        pass

    _ALL_URBAN_SHAPES_CACHE = {"by_key": by_key}
    return _ALL_URBAN_SHAPES_CACHE


def attach_train_shapes(result: dict[str, Any]) -> dict[str, Any]:
    oncf_shapes = _load_oncf_shapes()
    urban_shapes = _load_all_urban_shapes()

    for seg in result.get("segments", []):
        # Conserver en priorité la géométrie exacte venue des relations :NEXT de Neo4j
        if seg.get("geometry_source") == "neo4j_edge" and seg.get("geometry"):
            continue

        mode = str(seg.get("mode", "")).lower()
        if mode not in {"train", "tram", "bus", "busway"}:
            continue
        from_info = seg.get("from_stop") or {}
        to_info = seg.get("to_stop") or {}
        if from_info.get("lat") is None or to_info.get("lat") is None:
            continue

        shapes_data = oncf_shapes if mode == "train" else urban_shapes
        coords = _find_best_shape(
            shapes_data,
            str(seg.get("line_ref", "")),
            float(from_info["lat"]),
            float(from_info["lon"]),
            float(to_info["lat"]),
            float(to_info["lon"]),
        )
        if not coords or len(coords) < 2:
            continue

        i1 = _closest_idx(coords, float(from_info["lat"]), float(from_info["lon"]))
        i2 = _closest_idx(coords, float(to_info["lat"]), float(to_info["lon"]))
        sub = coords[i1 : i2 + 1] if i1 <= i2 else list(reversed(coords[i2 : i1 + 1]))
        if len(sub) >= 2:
            seg["geometry"] = {"type": "LineString", "coordinates": sub}
            seg["geometry_source"] = "gtfs_shape" if mode == "train" else "urban_shape"
    return result
