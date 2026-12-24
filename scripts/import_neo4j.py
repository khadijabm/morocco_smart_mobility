import argparse
import sys
from pathlib import Path

import pandas as pd
from neo4j import GraphDatabase

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.config import NEO4J_PASSWORD, NEO4J_URI, NEO4J_USER  # noqa: E402

BATCH_SIZE = 500


def safe_str(value) -> str:
    if pd.isna(value):
        return ""
    return str(value).strip()


def batched(items: list[dict], batch_size: int = BATCH_SIZE):
    for i in range(0, len(items), batch_size):
        yield items[i : i + batch_size]


def load_data(city: str) -> tuple[list[dict], list[dict], list[dict]]:
    data_dir = ROOT_DIR / "data" / "processed" / city
    stops_df = pd.read_csv(data_dir / "stops_clean.csv", dtype={"stop_id": str})
    edges_df = pd.read_csv(
        data_dir / "edges.csv",
        dtype={
            "from_stop_id": str,
            "to_stop_id": str,
            "route_id": str,
            "line_ref": str,
            "geometry": str,
        },
    )
    transfers_df = pd.read_csv(
        data_dir / "transfers.csv",
        dtype={"from_stop_id": str, "to_stop_id": str},
    )

    stops = [
        {
            "stop_id": f"{city}_{safe_str(row['stop_id'])}",
            "name": safe_str(row["stop_name"]),
            "lat": float(row["lat"]),
            "lon": float(row["lon"]),
            "city": safe_str(row.get("city", city)),
        }
        for row in stops_df.to_dict(orient="records")
    ]

    edges = [
        {
            "from_stop_id": f"{city}_{safe_str(row['from_stop_id'])}",
            "to_stop_id": f"{city}_{safe_str(row['to_stop_id'])}",
            "route_id": f"{city}_{safe_str(row['route_id'])}",
            "line_ref": safe_str(row["line_ref"]),
            "mode": safe_str(row["mode"]),
            "distance_m": float(row["distance_m"]),
            "duration_s": float(row["duration_s"]),
            "geometry": safe_str(row.get("geometry", "")),
            "city": safe_str(row.get("city", city)),
        }
        for row in edges_df.to_dict(orient="records")
    ]

    transfers = [
        {
            "from_stop_id": f"{city}_{safe_str(row['from_stop_id'])}",
            "to_stop_id": f"{city}_{safe_str(row['to_stop_id'])}",
            "distance_m": float(row["distance_m"]),
            "duration_s": float(row["duration_s"]),
            "city": safe_str(row.get("city", city)),
        }
        for row in transfers_df.to_dict(orient="records")
    ]

    return stops, edges, transfers


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", default="rabat_sale", help="Nom du dossier dans data/processed/")
    args = parser.parse_args()

    if not NEO4J_PASSWORD:
        raise ValueError(
            "NEO4J_PASSWORD est vide. Renseignez NEO4J_PASSWORD dans le fichier .env "
            "à la racine du projet avant de lancer scripts/import_neo4j.py."
        )

    stops, edges, transfers = load_data(args.city)

    constraint_query = """
    CREATE CONSTRAINT stop_id_unique IF NOT EXISTS
    FOR (s:Stop) REQUIRE s.stop_id IS UNIQUE
    """

    merge_stops_query = """
    UNWIND $rows AS row
    MERGE (s:Stop {stop_id: row.stop_id})
    SET s.name = row.name,
        s.lat = row.lat,
        s.lon = row.lon,
        s.city = row.city
    """

    merge_next_query = """
    UNWIND $rows AS row
    MATCH (a:Stop {stop_id: row.from_stop_id})
    MATCH (b:Stop {stop_id: row.to_stop_id})
    MERGE (a)-[r:NEXT {route_id: row.route_id}]->(b)
    SET r.line_ref = row.line_ref,
        r.mode = row.mode,
        r.distance_m = row.distance_m,
        r.duration_s = row.duration_s,
        r.geometry = row.geometry,
        r.city = row.city
    """

    merge_transfer_query = """
    UNWIND $rows AS row
    MATCH (a:Stop {stop_id: row.from_stop_id})
    MATCH (b:Stop {stop_id: row.to_stop_id})
    MERGE (a)-[r:TRANSFER]->(b)
    SET r.distance_m = row.distance_m,
        r.duration_s = row.duration_s,
        r.city = row.city
    """

    with GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)) as driver:
        driver.verify_connectivity()

        with driver.session() as session:
            session.run(constraint_query).consume()

            for batch in batched(stops):
                session.run(merge_stops_query, rows=batch).consume()

            for batch in batched(edges):
                session.run(merge_next_query, rows=batch).consume()

            for batch in batched(transfers):
                session.run(merge_transfer_query, rows=batch).consume()

            stop_count = session.run("MATCH (s:Stop) RETURN count(s) AS c").single()["c"]
            next_count = session.run("MATCH ()-[r:NEXT]->() RETURN count(r) AS c").single()["c"]
            transfer_count = session.run("MATCH ()-[r:TRANSFER]->() RETURN count(r) AS c").single()["c"]

    print(f"=== Import Neo4j terminé ({args.city}) ===")
    print(f"URI                 : {NEO4J_URI}")
    print(f"Nœuds :Stop         : {len(stops)} traités | Total en base : {stop_count}")
    print(f"Relations :NEXT     : {len(edges)} traitées | Total en base : {next_count}")
    print(f"Relations :TRANSFER : {len(transfers)} traitées | Total en base : {transfer_count}")


if __name__ == "__main__":
    main()
