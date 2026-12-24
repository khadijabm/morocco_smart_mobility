from neo4j import GraphDatabase
from pymongo import MongoClient

from backend import config


def main() -> None:
    mongo_uri = getattr(config, "MONGO_URI", "mongodb://localhost:27017")
    mongo_db = getattr(
        config,
        "MONGO_DB_NAME",
        getattr(config, "MONGO_DB", "morocco_smart_mobility"),
    )

    mongo_client = MongoClient(mongo_uri)
    stops_col = mongo_client[mongo_db]["stops"]

    stop_meta: dict[str, dict[str, set[str]]] = {}

    with GraphDatabase.driver(
        config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD)
    ) as driver:
        with driver.session() as session:
            result = session.run(
                """
                MATCH (s:Stop)-[r:NEXT]-(:Stop)
                WHERE s.city IN ['casablanca', 'oncf']
                  AND r.line_ref IS NOT NULL
                RETURN s.stop_id AS stop_id,
                       collect(DISTINCT toString(r.line_ref)) AS lines,
                       collect(DISTINCT toLower(toString(r.mode))) AS modes
                """
            )
            for row in result:
                sid = str(row["stop_id"])
                lines = {l.strip() for l in (row["lines"] or []) if l and l.strip()}
                modes = {m.strip() for m in (row["modes"] or []) if m and m.strip()}
                stop_meta[sid] = {"lines": lines, "modes": modes}

    updated = 0
    for sid, meta in stop_meta.items():
        lines_sorted = sorted(meta["lines"])
        modes_sorted = sorted(meta["modes"])
        res = stops_col.update_one(
            {"stop_id": sid},
            {
                "$set": {
                    "lines": lines_sorted,
                    "modes": modes_sorted,
                    "routes_count": len(lines_sorted),
                }
            },
        )
        if res.matched_count:
            updated += 1

    print(f"Métadonnées enrichies pour {updated} arrêts (casablanca + oncf).")


if __name__ == "__main__":
    main()
