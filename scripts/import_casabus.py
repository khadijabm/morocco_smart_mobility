import json
import math
from pathlib import Path

from neo4j import GraphDatabase
from pymongo import MongoClient

from backend import config

GEOJSON_PATH = Path("data/raw/casabus/Lignes.geojson")
BUS_SPEED_MPS = 5.5  # ~20 km/h en ville
WALK_SPEED_MPS = 1.4  # ~5 km/h à pied
MAX_STOP_DIST_M = 80.0  # distance max pour rattacher un arrêt à un tracé
MAX_TRANSFER_DIST_M = 250.0  # rayon de correspondance


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def flatten_coords(geom: dict) -> list[list[float]]:
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "LineString":
        return coords
    if gtype == "MultiLineString":
        flat: list[list[float]] = []
        for part in coords:
            if isinstance(part, list):
                flat.extend(part)
        return flat
    return []


def main() -> None:
    if not GEOJSON_PATH.exists():
        print(f"Fichier introuvable : {GEOJSON_PATH}")
        return

    with open(GEOJSON_PATH, encoding="utf-8") as f:
        fc = json.load(f)

    features = fc.get("features", [])
    stops_raw = []
    routes_raw = []

    for ft in features:
        geom = ft.get("geometry") or {}
        props = ft.get("properties") or {}
        gtype = geom.get("type")

        if gtype == "Point":
            coords = geom.get("coordinates") or []
            if len(coords) >= 2:
                osm_id = str(props.get("@id") or f"{coords[0]}_{coords[1]}").replace("/", "_")
                stops_raw.append({
                    "stop_id": f"casabus_{osm_id}",
                    "name": props.get("name") or props.get("ref") or "Arrêt Casabus",
                    "lon": float(coords[0]),
                    "lat": float(coords[1]),
                    "city": "casablanca",
                })
        elif gtype in ("LineString", "MultiLineString"):
            line_coords = flatten_coords(geom)
            if len(line_coords) >= 2:
                ref = str(props.get("ref") or props.get("name") or "BUS").strip()
                osm_id = str(props.get("@id") or ref).replace("/", "_")
                routes_raw.append({
                    "route_id": f"casabus_{osm_id}",
                    "line_ref": ref,
                    "route_name": props.get("name") or f"Ligne {ref}",
                    "origin": props.get("from") or "",
                    "destination": props.get("to") or "",
                    "mode": "bus",
                    "city": "casablanca",
                    "color": "#e63946",
                    "geometry": {"type": "LineString", "coordinates": line_coords},
                    "_coords": line_coords,
                })

    print(f"Chargé : {len(routes_raw)} tracés de bus, {len(stops_raw)} arrêts.")

    # Rattacher et ordonner les arrêts proches de chaque tracé
    used_stops: dict[str, dict] = {}
    neo4j_edges = []

    for route in routes_raw:
        line_coords = route["_coords"]
        # Échantillonnage pour accélérer le matching si très long tracé
        matched: list[tuple[int, dict]] = []
        seen_ids = set()

        for st in stops_raw:
            best_idx = -1
            best_d = MAX_STOP_DIST_M
            for idx, (clon, clat) in enumerate(line_coords):
                # Filtre rapide lat/lon (~0.001 deg ≈ 110m)
                if abs(clat - st["lat"]) > 0.001 or abs(clon - st["lon"]) > 0.001:
                    continue
                d = haversine_m(st["lat"], st["lon"], clat, clon)
                if d < best_d:
                    best_d = d
                    best_idx = idx
            if best_idx >= 0 and st["stop_id"] not in seen_ids:
                seen_ids.add(st["stop_id"])
                matched.append((best_idx, st))

        matched.sort(key=lambda x: x[0])
        ordered_stops = [m[1] for m in matched]
        route["stops"] = [s["stop_id"] for s in ordered_stops]
        route["stops_count"] = len(ordered_stops)
        del route["_coords"]

        for s in ordered_stops:
            used_stops[s["stop_id"]] = s

        for i in range(len(ordered_stops) - 1):
            a, b = ordered_stops[i], ordered_stops[i + 1]
            dist_m = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            if dist_m > 0:
                neo4j_edges.append({
                    "from_id": a["stop_id"],
                    "to_id": b["stop_id"],
                    "route_id": route["route_id"],
                    "line_ref": route["line_ref"],
                    "mode": "bus",
                    "distance_m": round(dist_m, 1),
                    "duration_s": round(dist_m / BUS_SPEED_MPS, 1),
                    "city": "casablanca",
                })

    print(f"Arrêts rattachés : {len(used_stops)} | Segments NEXT : {len(neo4j_edges)}")

    # 1. Insertion MongoDB
    mongo_uri = getattr(config, "MONGO_URI", "mongodb://localhost:27017")
    mongo_db = getattr(
        config,
        "MONGO_DB_NAME",
        getattr(config, "MONGO_DB", "morocco_smart_mobility"),
    )
    db = MongoClient(mongo_uri)[mongo_db]

    for s in used_stops.values():
        db["stops"].update_one({"stop_id": s["stop_id"]}, {"$set": s}, upsert=True)
    for r in routes_raw:
        if r["stops_count"] >= 2:
            db["routes"].update_one({"route_id": r["route_id"]}, {"$set": r}, upsert=True)

    print("MongoDB mis à jour.")

    # 2. Insertion Neo4j
    with GraphDatabase.driver(
        config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD)
    ) as driver:
        with driver.session() as session:
            # Nettoyage d'un éventuel ancien import casabus
            session.run("MATCH (s:Stop) WHERE s.stop_id STARTS WITH 'casabus_' DETACH DELETE s")

            session.run(
                """
                UNWIND $stops AS s
                MERGE (n:Stop {stop_id: s.stop_id})
                SET n.name = s.name, n.lat = s.lat, n.lon = s.lon, n.city = s.city
                """,
                stops=list(used_stops.values()),
            )

            session.run(
                """
                UNWIND $edges AS e
                MATCH (a:Stop {stop_id: e.from_id})
                MATCH (b:Stop {stop_id: e.to_id})
                MERGE (a)-[r:NEXT {route_id: e.route_id, line_ref: e.line_ref}]->(b)
                SET r.mode = e.mode,
                    r.distance_m = e.distance_m,
                    r.duration_s = e.duration_s,
                    r.city = e.city
                """,
                edges=neo4j_edges,
            )

            # Création des correspondances :TRANSFER avec les arrêts proches de Casablanca
            session.run(
                """
                MATCH (a:Stop), (b:Stop)
                WHERE a.city = 'casablanca' AND b.city = 'casablanca'
                  AND a.stop_id < b.stop_id
                  AND (a.stop_id STARTS WITH 'casabus_' OR b.stop_id STARTS WITH 'casabus_')
                  AND abs(a.lat - b.lat) < 0.0025
                  AND abs(a.lon - b.lon) < 0.0025
                WITH a, b,
                     point.distance(point({latitude: a.lat, longitude: a.lon}),
                                    point({latitude: b.lat, longitude: b.lon})) AS d
                WHERE d <= $max_d
                MERGE (a)-[t1:TRANSFER]->(b)
                SET t1.distance_m = round(d, 1), t1.duration_s = round(d / $speed, 1), t1.city = 'casablanca'
                MERGE (b)-[t2:TRANSFER]->(a)
                SET t2.distance_m = round(d, 1), t2.duration_s = round(d / $speed, 1), t2.city = 'casablanca'
                """,
                max_d=MAX_TRANSFER_DIST_M,
                speed=WALK_SPEED_MPS,
            )

    print("Neo4j mis à jour avec les bus Casabus et leurs correspondances !")


if __name__ == "__main__":
    main()
