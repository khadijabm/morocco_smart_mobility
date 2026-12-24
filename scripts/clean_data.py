import argparse
import json
import math
from pathlib import Path
import pandas as pd

TRANSFER_RADIUS_M = 250  # Rayon max pour une correspondance à pied
WALK_SPEED_MPS = 1.4     # ~5 km/h (cohérent avec backend/routing.py)
AVG_SPEED_KMH = {
    "tram": 20.0,
    "bus": 16.0,
    "busway": 22.0,
    "train": 80.0,
}

# Zones géographiques (lat_min, lat_max, lon_min, lon_max)
CITY_BOUNDS = {
    "rabat_sale": (33.75, 34.25, -7.15, -6.55),
    "casablanca": (33.40, 33.75, -7.80, -7.40),
    "casa_tramway": (33.40, 33.75, -7.80, -7.40),
    "oncf": (20.0, 36.0, -17.0, -1.0),  # Tout le Maroc
}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance en mètres entre deux points GPS."""
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


def clean_text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip().str.replace(r"\s+", " ", regex=True)


def main():
    parser = argparse.ArgumentParser(description="Nettoyage des données de transport par ville/réseau")
    parser.add_argument("--city", default="rabat_sale", help="Nom du dossier dans data/raw/")
    args = parser.parse_args()

    CITY = args.city
    RAW_DIR = Path(f"data/raw/{CITY}")
    OUT_DIR = Path(f"data/processed/{CITY}")
    SAMPLE_DIR = Path(f"data/samples/{CITY}")

    if not RAW_DIR.exists():
        raise FileNotFoundError(f"Dossier introuvable : {RAW_DIR}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)

    # Zone par défaut = tout le Maroc si la ville n'est pas listée
    LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = CITY_BOUNDS.get(CITY, (20.0, 36.0, -17.0, -1.0))

    print(f"=== Chargement des données brutes ({CITY}) ===")
    routes = pd.read_csv(RAW_DIR / "routes.csv", dtype={"route_id": str, "line_ref": str})
    stops = pd.read_csv(RAW_DIR / "stops.csv", dtype={"stop_id": str})
    route_stops = pd.read_csv(
        RAW_DIR / "route_stops.csv",
        dtype={"route_id": str, "line_ref": str, "stop_id": str},
    )

    summary_path = RAW_DIR / "summary.json"
    summary = {}
    if summary_path.exists():
        with open(summary_path, encoding="utf-8") as f:
            summary = json.load(f)

    # 1. Nettoyage de routes.csv
    for col in ["route_name", "origin", "destination", "zone", "mode", "color"]:
        if col in routes.columns:
            routes[col] = clean_text(routes[col])
    if "mode" in routes.columns:
        routes["mode"] = routes["mode"].str.lower()
    routes["city"] = CITY
    routes = routes.drop_duplicates(subset=["route_id"]).reset_index(drop=True)

    # 2. Nettoyage de stops.csv
    for col in ["stop_name", "stop_name_ar", "lines", "modes"]:
        if col in stops.columns:
            stops[col] = clean_text(stops[col])
    if "modes" in stops.columns:
        stops["modes"] = stops["modes"].str.lower()
    stops["city"] = CITY
    stops = stops.drop_duplicates(subset=["stop_id"]).reset_index(drop=True)

    # Filtrage des coordonnées invalides
    valid_coords = (
        stops["lat"].between(LAT_MIN, LAT_MAX)
        & stops["lon"].between(LON_MIN, LON_MAX)
    )
    dropped_stops = len(stops) - valid_coords.sum()
    if dropped_stops > 0:
        print(f"[ALERTE] {dropped_stops} arrêts hors zone supprimés.")
    stops = stops[valid_coords].reset_index(drop=True)

    # 3. Nettoyage et intégrité de route_stops.csv
    for col in ["stop_name", "stop_name_ar"]:
        if col in route_stops.columns:
            route_stops[col] = clean_text(route_stops[col])
    route_stops["stop_sequence"] = pd.to_numeric(route_stops["stop_sequence"], errors="coerce")
    route_stops = route_stops.dropna(subset=["stop_sequence"])
    route_stops["stop_sequence"] = route_stops["stop_sequence"].astype(int)

    valid_route_ids = set(routes["route_id"])
    valid_stop_ids = set(stops["stop_id"])

    orphan_routes = (~route_stops["route_id"].isin(valid_route_ids)).sum()
    orphan_stops = (~route_stops["stop_id"].isin(valid_stop_ids)).sum()
    if orphan_routes or orphan_stops:
        print(f"[ALERTE] Liens orphelins ignorés : {orphan_routes} routes, {orphan_stops} arrêts.")

    route_stops = route_stops[
        route_stops["route_id"].isin(valid_route_ids)
        & route_stops["stop_id"].isin(valid_stop_ids)
    ]
    route_stops = (
        route_stops
        .drop_duplicates(subset=["route_id", "stop_sequence", "stop_id"])
        .sort_values(["route_id", "stop_sequence"])
        .reset_index(drop=True)
    )
    route_stops["city"] = CITY

    # 4. Génération des arêtes de transport (NEXT)
    route_mode = routes.set_index("route_id")["mode"].to_dict() if "mode" in routes.columns else {}
    edges = []
    for route_id, group in route_stops.groupby("route_id", sort=False):
        group = group.sort_values("stop_sequence").reset_index(drop=True)
        mode = route_mode.get(route_id, "bus")
        speed_mps = (AVG_SPEED_KMH.get(mode, 16.0) * 1000.0) / 3600.0

        for i in range(len(group) - 1):
            a = group.iloc[i]
            b = group.iloc[i + 1]
            if a["stop_id"] == b["stop_id"]:
                continue
            dist_m = round(haversine_m(a["lat"], a["lon"], b["lat"], b["lon"]), 1)
            duration_s = round(dist_m / speed_mps, 1)
            edges.append({
                "from_stop_id": a["stop_id"],
                "to_stop_id": b["stop_id"],
                "route_id": route_id,
                "line_ref": a["line_ref"],
                "mode": mode,
                "distance_m": dist_m,
                "duration_s": duration_s,
                "city": CITY,
            })
    edges_df = pd.DataFrame(edges)

    # 5. Génération des correspondances à pied (TRANSFER)
    stop_records = stops[["stop_id", "stop_name", "lat", "lon"]].to_dict("records")
    transfers = []
    n = len(stop_records)
    for i in range(n):
        s1 = stop_records[i]
        for j in range(i + 1, n):
            s2 = stop_records[j]
            if abs(s1["lat"] - s2["lat"]) > 0.003 or abs(s1["lon"] - s2["lon"]) > 0.003:
                continue
            dist_m = haversine_m(s1["lat"], s1["lon"], s2["lat"], s2["lon"])
            if dist_m <= TRANSFER_RADIUS_M:
                d = round(dist_m, 1)
                dur = round(dist_m / WALK_SPEED_MPS, 1)
                transfers.append({
                    "from_stop_id": s1["stop_id"],
                    "to_stop_id": s2["stop_id"],
                    "distance_m": d,
                    "duration_s": dur,
                    "city": CITY,
                })
                transfers.append({
                    "from_stop_id": s2["stop_id"],
                    "to_stop_id": s1["stop_id"],
                    "distance_m": d,
                    "duration_s": dur,
                    "city": CITY,
                })
    transfers_df = pd.DataFrame(transfers)

    # 6. Sauvegarde des données propres
    routes.to_csv(OUT_DIR / "routes_clean.csv", index=False)
    stops.to_csv(OUT_DIR / "stops_clean.csv", index=False)
    route_stops.to_csv(OUT_DIR / "route_stops_clean.csv", index=False)
    edges_df.to_csv(OUT_DIR / "edges.csv", index=False)
    transfers_df.to_csv(OUT_DIR / "transfers.csv", index=False)

    # 7. Création d'un petit échantillon
    sample_lines = {"T1", "1"} if CITY == "rabat_sale" else set(routes["line_ref"].head(2))
    s_routes = routes[routes["line_ref"].isin(sample_lines)].copy()
    s_route_ids = set(s_routes["route_id"])
    s_rs = route_stops[route_stops["route_id"].isin(s_route_ids)].copy()
    s_stop_ids = set(s_rs["stop_id"])
    s_stops = stops[stops["stop_id"].isin(s_stop_ids)].copy()
    s_edges = edges_df[edges_df["route_id"].isin(s_route_ids)].copy() if not edges_df.empty else pd.DataFrame()
    s_transfers = (
        transfers_df[
            transfers_df["from_stop_id"].isin(s_stop_ids)
            & transfers_df["to_stop_id"].isin(s_stop_ids)
        ].copy()
        if not transfers_df.empty
        else pd.DataFrame()
    )

    s_routes.to_csv(SAMPLE_DIR / "routes_sample.csv", index=False)
    s_stops.to_csv(SAMPLE_DIR / "stops_sample.csv", index=False)
    s_rs.to_csv(SAMPLE_DIR / "route_stops_sample.csv", index=False)
    s_edges.to_csv(SAMPLE_DIR / "edges_sample.csv", index=False)
    s_transfers.to_csv(SAMPLE_DIR / "transfers_sample.csv", index=False)

    print(f"\n=== Résumé du nettoyage ({CITY}) ===")
    print(f"Lignes (directions) : {len(routes)}")
    print(f"Arrêts uniques      : {len(stops)}")
    print(f"Liens ligne-arrêt   : {len(route_stops)}")
    print(f"Arêtes NEXT         : {len(edges_df)}")
    print(f"Arêtes TRANSFER     : {len(transfers_df)} (rayon {TRANSFER_RADIUS_M} m)")
    print(f"Échantillon         : {len(s_routes)} directions, {len(s_stops)} arrêts, {len(s_edges)} arêtes NEXT, {len(s_transfers)} TRANSFER")
    print(f"Fichiers écrits dans : {OUT_DIR} et {SAMPLE_DIR}")


if __name__ == "__main__":
    main()
