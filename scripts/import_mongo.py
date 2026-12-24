import argparse
import sys
from pathlib import Path

import pandas as pd
from pymongo import ASCENDING, GEOSPHERE, MongoClient, ReplaceOne

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.config import MONGO_DB, MONGO_URI  # noqa: E402


def safe_str(value) -> str:
    if pd.isna(value):
        return ""
    return str(value).strip()


def safe_int(value, default: int = 0) -> int:
    try:
        if pd.isna(value):
            return default
        return int(float(value))
    except (ValueError, TypeError):
        return default


def safe_float(value, default: float = 0.0) -> float:
    try:
        if pd.isna(value):
            return default
        return float(value)
    except (ValueError, TypeError):
        return default


def split_list(value) -> list[str]:
    text = safe_str(value)
    if not text:
        return []
    return [item.strip() for item in text.split(";") if item.strip()]


def to_bool(value) -> bool:
    if pd.isna(value):
        return False
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes", "oui"}


def load_data(city: str) -> tuple[list[dict], list[dict]]:
    data_dir = ROOT_DIR / "data" / "processed" / city
    stops_df = pd.read_csv(
        data_dir / "stops_clean.csv",
        dtype={"stop_id": str, "lines": str, "modes": str},
    )
    routes_df = pd.read_csv(
        data_dir / "routes_clean.csv",
        dtype={"route_id": str, "line_ref": str},
    )
    route_stops_df = pd.read_csv(
        data_dir / "route_stops_clean.csv",
        dtype={"route_id": str, "line_ref": str, "stop_id": str},
    )

    stop_docs = []
    for row in stops_df.to_dict(orient="records"):
        stop_id = f"{city}_{safe_str(row.get('stop_id'))}"
        lat = float(row["lat"])
        lon = float(row["lon"])
        stop_docs.append(
            {
                "stop_id": stop_id,
                "stop_name": safe_str(row.get("stop_name")),
                "stop_name_ar": safe_str(row.get("stop_name_ar")),
                "lat": lat,
                "lon": lon,
                "location": {
                    "type": "Point",
                    "coordinates": [lon, lat],
                },
                "lines": split_list(row.get("lines")),
                "modes": split_list(row.get("modes")),
                "routes_count": safe_int(row.get("routes_count"), 0),
                "has_shelter": to_bool(row.get("has_shelter", False)),
                "has_bench": to_bool(row.get("has_bench", False)),
                "city": safe_str(row.get("city", city)),
            }
        )

    route_stops_df["stop_sequence"] = route_stops_df["stop_sequence"].astype(int)
    route_stops_df = route_stops_df.sort_values(["route_id", "stop_sequence"])

    stops_by_route: dict[str, list[dict]] = {}
    for route_id, group in route_stops_df.groupby("route_id", sort=False):
        prefixed_route_id = f"{city}_{str(route_id)}"
        stops_by_route[prefixed_route_id] = [
            {
                "stop_sequence": int(rs["stop_sequence"]),
                "stop_id": f"{city}_{safe_str(rs.get('stop_id'))}",
                "stop_name": safe_str(rs.get("stop_name")),
                "stop_name_ar": safe_str(rs.get("stop_name_ar")),
                "lat": float(rs["lat"]),
                "lon": float(rs["lon"]),
            }
            for rs in group.to_dict(orient="records")
        ]

    route_docs = []
    for row in routes_df.to_dict(orient="records"):
        route_id = f"{city}_{safe_str(row.get('route_id'))}"
        route_stops_list = stops_by_route.get(route_id, [])
        route_docs.append(
            {
                "route_id": route_id,
                "line_ref": safe_str(row.get("line_ref")),
                "mode": safe_str(row.get("mode")),
                "route_name": safe_str(row.get("route_name")),
                "origin": safe_str(row.get("origin")),
                "destination": safe_str(row.get("destination")),
                "zone": safe_str(row.get("zone")),
                "length_km": safe_float(row.get("length_km"), 0.0),
                "stops_count": safe_int(row.get("stops_count"), len(route_stops_list)),
                "color": safe_str(row.get("color")),
                "city": safe_str(row.get("city", city)),
                "stops": route_stops_list,
            }
        )

    return stop_docs, route_docs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", default="rabat_sale", help="Nom du dossier dans data/processed/")
    args = parser.parse_args()

    stop_docs, route_docs = load_data(args.city)

    with MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000) as client:
        client.admin.command("ping")
        db = client[MONGO_DB]
        stops_col = db["stops"]
        routes_col = db["routes"]

        stops_col.create_index([("stop_id", ASCENDING)], unique=True)
        stops_col.create_index([("location", GEOSPHERE)])
        routes_col.create_index([("route_id", ASCENDING)], unique=True)

        if stop_docs:
            stops_col.bulk_write(
                [ReplaceOne({"stop_id": doc["stop_id"]}, doc, upsert=True) for doc in stop_docs],
                ordered=False,
            )

        if route_docs:
            routes_col.bulk_write(
                [ReplaceOne({"route_id": doc["route_id"]}, doc, upsert=True) for doc in route_docs],
                ordered=False,
            )

        print(f"=== Import MongoDB terminé ({args.city}) ===")
        print(f"Base              : {MONGO_DB}")
        print(f"Stops (traités)   : {len(stop_docs)} | Total en base : {stops_col.count_documents({})}")
        print(f"Routes (traitées) : {len(route_docs)} | Total en base : {routes_col.count_documents({})}")


if __name__ == "__main__":
    main()
