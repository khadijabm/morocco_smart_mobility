from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase
from pymongo import MongoClient

from backend import config


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def import_city(city: str, geojson_path: Path, max_transfer_m: float = 600.0) -> None:
    if not geojson_path.exists():
        raise FileNotFoundError(f"Fichier introuvable : {geojson_path}")

    with open(geojson_path, encoding="utf-8") as f:
        fc = json.load(f)

    features = fc.get("features", [])
    stops: dict[str, dict[str, Any]] = {}
    routes: list[dict[str, Any]] = []

    for feat in features:
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates")

        if gtype == "Point" and isinstance(coords, list) and len(coords) >= 2:
            lon, lat = float(coords[0]), float(coords[1])
            raw_id = str(props.get("@id") or feat.get("id") or f"{lat}_{lon}").replace("/", "_")
            stop_id = f"{city}_bus_{raw_id}"
            name = str(props.get("name") or props.get("ref") or f"Arrêt {raw_id}")
            stops[stop_id] = {
                "stop_id": stop_id,
                "stop_name": name,
                "name": name,
                "lat": lat,
                "lon": lon,
                "city": city,
                "mode": "bus",
            }
        elif gtype == "LineString" and isinstance(coords, list) and len(coords) >= 2:
            raw_id = str(props.get("@id") or feat.get("id") or len(routes)).replace("/", "_")
            line_ref = str(props.get("ref") or props.get("name") or f"L_{raw_id}")
            routes.append(
                {
                    "route_id": f"{city}_bus_{raw_id}",
                    "line_ref": line_ref,
                    "mode": "bus",
                    "city": city,
                    "geometry": geom,
                }
            )

    print(f"[{city}] {len(stops)} arrêts et {len(routes)} tracés extraits.")

    # 1. MongoDB
    mongo_uri = getattr(config, "MONGO_URI", "mongodb://localhost:27017")
    mongo_db = getattr(config, "MONGO_DB_NAME", getattr(config, "MONGO_DB", "morocco_smart_mobility"))
    db = MongoClient(mongo_uri)[mongo_db]

    for s in stops.values():
        db["stops"].update_one({"stop_id": s["stop_id"]}, {"$set": s}, upsert=True)
    for r in routes:
        db["routes"].update_one({"route_id": r["route_id"]}, {"$set": r}, upsert=True)

    # 2. Neo4j
    with GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD)) as driver:
        with driver.session() as session:
            # Nœuds :Stop
            for s in stops.values():
                session.run(
                    """
                    MERGE (st:Stop {stop_id: $stop_id})
                    SET st.name = $name,
                        st.lat = $lat,
                        st.lon = $lon,
                        st.city = $city
                    """,
                    **s,
                )

            # Correspondances :TRANSFER avec les arrêts déjà présents (ex. gare ONCF)
            existing = session.run(
                """
                MATCH (o:Stop)
                WHERE o.stop_id IS NOT NULL AND NOT o.stop_id STARTS WITH $prefix
                RETURN o.stop_id AS stop_id, o.lat AS lat, o.lon AS lon
                """,
                prefix=f"{city}_bus_",
            ).data()

            transfers_created = 0
            for s in stops.values():
                for o in existing:
                    d = haversine_m(s["lat"], s["lon"], float(o["lat"]), float(o["lon"]))
                    if d <= max_transfer_m:
                        dur = round(d / 1.4, 1)
                        session.run(
                            """
                            MATCH (a:Stop {stop_id: $a}), (b:Stop {stop_id: $b})
                            MERGE (a)-[r1:TRANSFER]->(b)
                            SET r1.distance_m = $d, r1.duration_s = $dur, r1.city = $city
                            MERGE (b)-[r2:TRANSFER]->(a)
                            SET r2.distance_m = $d, r2.duration_s = $dur, r2.city = $city
                            """,
                            a=s["stop_id"],
                            b=o["stop_id"],
                            d=round(d, 1),
                            dur=dur,
                            city=city,
                        )
                        transfers_created += 1

    print(f"[{city}] Import terminé. {transfers_created} liaisons :TRANSFER créées (<= {max_transfer_m} m).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", required=True, help="Nom de la ville (ex: tanger)")
    parser.add_argument("--file", default=None, help="Chemin du GeoJSON (optionnel)")
    parser.add_argument("--max-transfer-m", type=float, default=600.0)
    args = parser.parse_args()

    path = Path(args.file) if args.file else Path("data/raw") / args.city / "osm_bus.geojson"
    import_city(args.city.lower(), path, max_transfer_m=args.max_transfer_m)
