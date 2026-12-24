import time
import requests
from neo4j import GraphDatabase
from pymongo import MongoClient

from backend import config


def snap_segment_osrm(coords: list[list[float]]) -> list[list[float]]:
    """
    Appelle l'API publique OSRM pour coller une suite de coordonnées [lon, lat]
    sur le réseau routier réel.
    """
    if len(coords) < 2:
        return coords

    waypoints = ";".join(f"{lon},{lat}" for lon, lat in coords)
    url = f"https://router.project-osrm.org/route/v1/driving/{waypoints}"
    params = {
        "overview": "full",
        "geometries": "geojson",
    }

    resp = requests.get(url, params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    if data.get("code") == "Ok" and data.get("routes"):
        return data["routes"][0]["geometry"]["coordinates"]

    return coords


def snap_line_chunked(coords: list[list[float]], chunk_size: int = 20) -> list[list[float]]:
    """
    Découpe une longue liste d'arrêts en petits paquets pour respecter les limites
    de l'API OSRM tout en gardant une géométrie continue.
    """
    if len(coords) <= chunk_size:
        return snap_segment_osrm(coords)

    full_geom: list[list[float]] = []
    step = chunk_size - 1
    for i in range(0, len(coords) - 1, step):
        chunk = coords[i : i + chunk_size]
        if len(chunk) < 2:
            break
        snapped = snap_segment_osrm(chunk)
        if full_geom and snapped:
            full_geom.extend(snapped[1:])  # évite de dupliquer le point de jonction
        else:
            full_geom.extend(snapped)
        time.sleep(0.3)  # petite pause pour ménager l'API publique
    return full_geom


def get_ordered_stops(session, line_ref: str) -> list[list[float]]:
    """
    Récupère les segments NEXT d'une ligne dans Neo4j et reconstruit la suite
    ordonnée de coordonnées [lon, lat] (en suivant le chemin principal).
    """
    result = session.run(
        """
        MATCH (a:Stop)-[r:NEXT]->(b:Stop)
        WHERE r.city = 'casablanca' AND r.line_ref = $line_ref
        RETURN a.stop_id AS from_id, a.lon AS from_lon, a.lat AS from_lat,
               b.stop_id AS to_id, b.lon AS to_lon, b.lat AS to_lat
        """,
        line_ref=line_ref,
    )

    edges: dict[str, list[str]] = {}
    coords_by_id: dict[str, list[float]] = {}
    in_degree: dict[str, int] = {}

    for row in result:
        fid, tid = str(row["from_id"]), str(row["to_id"])
        coords_by_id[fid] = [float(row["from_lon"]), float(row["from_lat"])]
        coords_by_id[tid] = [float(row["to_lon"]), float(row["to_lat"])]
        edges.setdefault(fid, []).append(tid)
        in_degree[tid] = in_degree.get(tid, 0) + 1
        in_degree.setdefault(fid, 0)

    if not edges:
        return []

    # Cherche un terminus de départ (degré entrant = 0, sinon premier nœud)
    starts = [sid for sid, deg in in_degree.items() if deg == 0]
    current = starts[0] if starts else next(iter(edges))

    visited = set()
    ordered_coords: list[list[float]] = []

    while current and current not in visited:
        visited.add(current)
        ordered_coords.append(coords_by_id[current])
        nexts = [n for n in edges.get(current, []) if n not in visited]
        current = nexts[0] if nexts else None

    return ordered_coords


def main() -> None:
    mongo_uri = getattr(config, "MONGO_URI", "mongodb://localhost:27017")
    mongo_db = getattr(
        config,
        "MONGO_DB_NAME",
        getattr(config, "MONGO_DB", "morocco_smart_mobility"),
    )
    db = MongoClient(mongo_uri)[mongo_db]
    routes_col = db["routes"]
    shapes_col = db["shapes"]

    with GraphDatabase.driver(
        config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD)
    ) as driver:
        with driver.session() as session:
            for line_ref in ("BW1", "BW2"):
                print(f"Traitement de {line_ref}...")
                stops_coords = get_ordered_stops(session, line_ref)
                if len(stops_coords) < 2:
                    print(f"  -> Pas assez d'arrêts trouvés pour {line_ref}.")
                    continue

                print(f"  -> {len(stops_coords)} arrêts trouvés, appel OSRM...")
                snapped = snap_line_chunked(stops_coords)
                print(f"  -> Géométrie OSRM reçue : {len(snapped)} points.")

                geojson_geom = {
                    "type": "LineString",
                    "coordinates": snapped,
                }

                # Met à jour la collection `routes` (si elle stocke la géométrie)
                res_r = routes_col.update_many(
                    {"city": "casablanca", "$or": [{"line_ref": line_ref}, {"short_name": line_ref}]},
                    {"$set": {"geometry": geojson_geom, "color": "#e63946"}},
                )

                # Met à jour la collection `shapes` (si elle est utilisée par ton API)
                res_s = shapes_col.update_many(
                    {"city": "casablanca", "line_ref": line_ref},
                    {"$set": {"geometry": geojson_geom}},
                )

                print(f"  -> Mis à jour : routes={res_r.modified_count}, shapes={res_s.modified_count}")

    print("Terminé !")


if __name__ == "__main__":
    main()
