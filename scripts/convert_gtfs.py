import argparse
from pathlib import Path
import pandas as pd

# Mapping des types GTFS vers tes modes
ROUTE_TYPE_MAP = {
    0: "tram",
    1: "metro",
    2: "train",
    3: "bus",
    4: "ferry",
}


def convert_gtfs_to_csv(city: str):
    raw_dir = Path(f"data/raw/{city}")
    if not (raw_dir / "routes.txt").exists():
        raise FileNotFoundError(f"routes.txt introuvable dans {raw_dir}")

    print(f"=== Conversion GTFS -> CSV ({city}) ===")
    routes_gtfs = pd.read_csv(raw_dir / "routes.txt", dtype=str)
    stops_gtfs = pd.read_csv(raw_dir / "stops.txt", dtype=str)
    trips_gtfs = pd.read_csv(raw_dir / "trips.txt", dtype=str)
    stop_times_gtfs = pd.read_csv(raw_dir / "stop_times.txt", dtype=str)

    # 1. routes.csv
    def get_mode(rt):
        try:
            return ROUTE_TYPE_MAP.get(int(rt), "bus")
        except (ValueError, TypeError):
            return "bus"

    routes = pd.DataFrame({
        "route_id": routes_gtfs["route_id"],
        "line_ref": routes_gtfs.get("route_short_name", routes_gtfs["route_id"]).fillna(routes_gtfs["route_id"]),
        "route_name": routes_gtfs.get("route_long_name", "").fillna(""),
        "origin": "",
        "destination": "",
        "zone": city,
        "mode": routes_gtfs["route_type"].apply(get_mode) if "route_type" in routes_gtfs.columns else "bus",
        "color": routes_gtfs.get("route_color", "").fillna(""),
    })

    # 2. stops.csv
    stops = pd.DataFrame({
        "stop_id": stops_gtfs["stop_id"],
        "stop_name": stops_gtfs["stop_name"].fillna(""),
        "stop_name_ar": "",
        "lat": pd.to_numeric(stops_gtfs["stop_lat"], errors="coerce"),
        "lon": pd.to_numeric(stops_gtfs["stop_lon"], errors="coerce"),
        "lines": "",
        "modes": "",
    }).dropna(subset=["lat", "lon"])

    # 3. route_stops.csv (on prend 1 trajet représentatif par route_id)
    sample_trips = trips_gtfs.drop_duplicates(subset=["route_id"])[["route_id", "trip_id"]]
    rs = sample_trips.merge(stop_times_gtfs[["trip_id", "stop_id", "stop_sequence"]], on="trip_id", how="inner")
    rs = rs.merge(routes[["route_id", "line_ref"]], on="route_id", how="left")
    rs = rs.merge(stops[["stop_id", "stop_name", "stop_name_ar", "lat", "lon"]], on="stop_id", how="inner")
    rs["stop_sequence"] = pd.to_numeric(rs["stop_sequence"], errors="coerce")
    rs = rs.dropna(subset=["stop_sequence"]).sort_values(["route_id", "stop_sequence"])

    route_stops = rs[[
        "route_id", "line_ref", "stop_id", "stop_sequence",
        "stop_name", "stop_name_ar", "lat", "lon"
    ]].copy()

    # Sauvegarde dans data/raw/<city>/
    routes.to_csv(raw_dir / "routes.csv", index=False)
    stops.to_csv(raw_dir / "stops.csv", index=False)
    route_stops.to_csv(raw_dir / "route_stops.csv", index=False)
    print(f"OK : {len(routes)} lignes, {len(stops)} arrêts, {len(route_stops)} liens écrits dans {raw_dir}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", required=True, help="ex: casa_tramway ou oncf")
    args = parser.parse_args()
    convert_gtfs_to_csv(args.city)
