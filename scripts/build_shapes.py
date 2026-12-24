import json
from pathlib import Path
import pandas as pd

# Adapte ce chemin vers ton dossier GTFS brut ONCF (où se trouve shapes.txt)
RAW_DIR = Path("data/raw/oncf")
OUT_FILE = Path("data/processed/oncf/shapes.json")

shapes_df = pd.read_csv(RAW_DIR / "shapes.txt", dtype={"shape_id": str})
shapes_df["shape_pt_sequence"] = shapes_df["shape_pt_sequence"].astype(int)
shapes_df = shapes_df.sort_values(["shape_id", "shape_pt_sequence"])

shapes_coords: dict[str, list[list[float]]] = {}
for shape_id, group in shapes_df.groupby("shape_id", sort=False):
    # GeoJSON utilise [lon, lat]
    shapes_coords[shape_id] = [
        [round(float(r["shape_pt_lon"]), 5), round(float(r["shape_pt_lat"]), 5)]
        for _, r in group.iterrows()
    ]

# Associer chaque line_ref / route_id à son shape_id via trips.txt et routes.txt
route_to_shape: dict[str, list[list[float]]] = {}
trips_path = RAW_DIR / "trips.txt"
routes_path = RAW_DIR / "routes.txt"

if trips_path.exists():
    trips_df = pd.read_csv(trips_path, dtype={"route_id": str, "shape_id": str}).dropna(subset=["shape_id"])
    first_shape_by_route = trips_df.groupby("route_id")["shape_id"].first().to_dict()

    for route_id, shape_id in first_shape_by_route.items():
        if shape_id in shapes_coords:
            route_to_shape[f"oncf_{route_id}"] = shapes_coords[shape_id]

    if routes_path.exists():
        routes_df = pd.read_csv(routes_path, dtype={"route_id": str, "route_short_name": str})
        for _, r in routes_df.iterrows():
            rid = str(r["route_id"])
            line_ref = str(r.get("route_short_name", "")).strip()
            shape_id = first_shape_by_route.get(rid)
            if line_ref and shape_id and shape_id in shapes_coords:
                route_to_shape[line_ref] = shapes_coords[shape_id]

OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
with open(OUT_FILE, "w", encoding="utf-8") as f:
    json.dump({"by_key": route_to_shape, "by_shape_id": shapes_coords}, f)

print(f"OK : {len(shapes_coords)} shapes exportés dans {OUT_FILE}")
