import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

RAW_BASE = Path("data/raw")
PROCESSED_BASE = Path("data/processed")

BUS_SPEED_MS = 4.44   # ~16 km/h vitesse commerciale urbaine
WALK_SPEED_MS = 1.25  # ~4.5 km/h vitesse de marche
MAX_TRANSFER_M = 600.0
DEFAULT_COLOR = "#E63946"


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def flatten_coords(geom):
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    if gtype == "LineString":
        return coords
    if gtype == "MultiLineString":
        pts = []
        for seg in coords:
            pts.extend(seg)
        return pts
    return []


def nearest_index_on_line(lat, lon, line_coords):
    best_i = 0
    best_d = float("inf")
    for i, (clon, clat) in enumerate(line_coords):
        d = (clat - lat) ** 2 + (clon - lon) ** 2
        if d < best_d:
            best_d = d
            best_i = i
    return best_i


def line_length_km(line_coords):
    total = 0.0
    for i in range(len(line_coords) - 1):
        lon1, lat1 = line_coords[i]
        lon2, lat2 = line_coords[i + 1]
        total += haversine_m(lat1, lon1, lat2, lon2)
    return round(total / 1000.0, 2)


def extract_id(osm_id, fallback):
    if not osm_id:
        return str(fallback)
    return str(osm_id).split("/")[-1]


def process_city(city: str):
    raw_dir = RAW_BASE / city
    geojson_files = sorted(raw_dir.glob("*.geojson"))
    if not geojson_files:
        print(f"[{city}] Aucun fichier .geojson trouvé dans {raw_dir}")
        return

    geojson_path = geojson_files[0]
    print(f"\n=== Conversion GeoJSON -> processed ({city}) ===")
    print(f"Lecture : {geojson_path}")

    with open(geojson_path, encoding="utf-8") as f:
        data = json.load(f)

    features = data.get("features", [])

    # 1. Extraire les lignes (LineString / MultiLineString)
    routes = {}
    route_coords = {}
    for idx, ft in enumerate(features):
        geom = ft.get("geometry") or {}
        gtype = geom.get("type")
        if gtype not in ("LineString", "MultiLineString"):
            continue
        props = ft.get("properties") or {}
        rid = extract_id(props.get("@id"), f"{city}_r_{idx}")
        coords = flatten_coords(geom)
        if len(coords) < 2:
            continue
        ref = str(props.get("ref") or rid).strip()
        name = str(props.get("name") or f"L{ref}").strip()
        origin = str(props.get("from") or "").strip()
        dest = str(props.get("to") or "").strip()
        routes[rid] = {
            "route_id": rid,
            "line_ref": ref,
            "mode": "bus",
            "route_name": name,
            "origin": origin,
            "destination": dest,
            "zone": props.get("network") or city.title(),
            "length_km": line_length_km(coords),
            "stops_count": 0,
            "color": props.get("colour") or DEFAULT_COLOR,
            "city": city,
        }
        route_coords[rid] = coords

    # 2. Extraire les arrêts (Point) et leurs appartenances via @relations
    stops = {}
    route_to_stops = defaultdict(list)
    stop_to_lines = defaultdict(set)

    for idx, ft in enumerate(features):
        geom = ft.get("geometry") or {}
        if geom.get("type") != "Point":
            continue
        lon, lat = geom.get("coordinates", [None, None])[:2]
        if lat is None or lon is None:
            continue
        props = ft.get("properties") or {}
        sid = extract_id(props.get("@id"), f"{city}_s_{idx}")
        name = str(props.get("name") or f"Arrêt {sid}").strip()
        name_ar = str(props.get("name:ar") or "").strip()
        has_shelter = str(props.get("shelter", "")).lower() == "yes"
        has_bench = str(props.get("bench", "")).lower() == "yes"

        stops[sid] = {
            "stop_id": sid,
            "stop_name": name,
            "stop_name_ar": name_ar,
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "has_shelter": has_shelter,
            "has_bench": has_bench,
            "city": city,
        }

        for rel in props.get("@relations") or []:
            rid = str(rel.get("rel", ""))
            if rid in routes:
                route_to_stops[rid].append(sid)
                stop_to_lines[sid].add(routes[rid]["line_ref"])

    # 2b. Fallback géométrique : pour les lignes sans (ou avec très peu d') arrêts liés via @relations
    for rid, coords in route_coords.items():
        if len(route_to_stops[rid]) >= 2:
            continue
        for sid, st in stops.items():
            idx_nearest = nearest_index_on_line(st["lat"], st["lon"], coords)
            clon, clat = coords[idx_nearest]
            if haversine_m(st["lat"], st["lon"], clat, clon) <= 100.0:
                route_to_stops[rid].append(sid)
                stop_to_lines[sid].add(routes[rid]["line_ref"])

    # 3. Ordonner les arrêts sur chaque ligne et construire route_stops_clean + edges
    route_stops_rows = []
    edges_rows = []

    for rid, sids in route_to_stops.items():
        unique_sids = list(dict.fromkeys(sids))
        coords = route_coords[rid]
        ordered = sorted(
            unique_sids,
            key=lambda s: nearest_index_on_line(stops[s]["lat"], stops[s]["lon"], coords),
        )
        routes[rid]["stops_count"] = len(ordered)
        ref = routes[rid]["line_ref"]

        for seq, sid in enumerate(ordered, start=1):
            st = stops[sid]
            route_stops_rows.append({
                "route_id": rid,
                "line_ref": ref,
                "stop_sequence": seq,
                "stop_id": sid,
                "stop_name": st["stop_name"],
                "stop_name_ar": st["stop_name_ar"],
                "lat": st["lat"],
                "lon": st["lon"],
                "city": city,
            })

        for i in range(len(ordered) - 1):
            a = stops[ordered[i]]
            b = stops[ordered[i + 1]]
            dist = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            if dist <= 0:
                continue

            # Extraire le vrai tracé routier entre a et b
            idx_a = nearest_index_on_line(a["lat"], a["lon"], coords)
            idx_b = nearest_index_on_line(b["lat"], b["lon"], coords)
            lo, hi = (idx_a, idx_b) if idx_a <= idx_b else (idx_b, idx_a)
            segment_lonlat = coords[lo:hi + 1]
            if idx_a > idx_b:
                segment_lonlat = list(reversed(segment_lonlat))

            poly = [[a["lat"], a["lon"]]]
            for clon, clat in segment_lonlat:
                poly.append([round(clat, 6), round(clon, 6)])
            poly.append([b["lat"], b["lon"]])

            edges_rows.append({
                "from_stop_id": a["stop_id"],
                "to_stop_id": b["stop_id"],
                "route_id": rid,
                "line_ref": ref,
                "mode": "bus",
                "distance_m": round(dist, 1),
                "duration_s": round(dist / BUS_SPEED_MS, 1),
                "geometry": json.dumps(poly),
                "city": city,
            })


    # 4. Préparer stops_clean
    stops_rows = []
    for sid, st in stops.items():
        lines = sorted(stop_to_lines[sid])
        stops_rows.append({
            "stop_id": sid,
            "stop_name": st["stop_name"],
            "stop_name_ar": st["stop_name_ar"],
            "lat": st["lat"],
            "lon": st["lon"],
            "lines": ";".join(lines),
            "modes": "bus",
            "routes_count": len(lines),
            "has_shelter": st["has_shelter"],
            "has_bench": st["has_bench"],
            "city": city,
        })

    # 5. Calculer les correspondances à pied (<= 600m)
    stop_list = list(stops.values())
    transfers_rows = []
    for i in range(len(stop_list)):
        a = stop_list[i]
        for j in range(i + 1, len(stop_list)):
            b = stop_list[j]
            if abs(a["lat"] - b["lat"]) > 0.006 or abs(a["lon"] - b["lon"]) > 0.007:
                continue
            dist = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            if dist <= MAX_TRANSFER_M:
                dur = round(dist / WALK_SPEED_MS, 1)
                transfers_rows.append({
                    "from_stop_id": a["stop_id"],
                    "to_stop_id": b["stop_id"],
                    "distance_m": round(dist, 1),
                    "duration_s": dur,
                    "city": city,
                })

    # 6. Écrire les 5 CSV dans data/processed/<city>/
    out_dir = PROCESSED_BASE / city
    out_dir.mkdir(parents=True, exist_ok=True)

    def write_csv(filename, fieldnames, rows):
        with open(out_dir / filename, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    write_csv(
        "routes_clean.csv",
        ["route_id", "line_ref", "mode", "route_name", "origin", "destination", "zone", "length_km", "stops_count", "color", "city"],
        list(routes.values()),
    )
    write_csv(
        "stops_clean.csv",
        ["stop_id", "stop_name", "stop_name_ar", "lat", "lon", "lines", "modes", "routes_count", "has_shelter", "has_bench", "city"],
        stops_rows,
    )
    write_csv(
        "route_stops_clean.csv",
        ["route_id", "line_ref", "stop_sequence", "stop_id", "stop_name", "stop_name_ar", "lat", "lon", "city"],
        route_stops_rows,
    )
    write_csv(
        "edges.csv",
        ["from_stop_id", "to_stop_id", "route_id", "line_ref", "mode", "distance_m", "duration_s","geometry", "city"],
        edges_rows,
    )
    write_csv(
        "transfers.csv",
        ["from_stop_id", "to_stop_id", "distance_m", "duration_s", "city"],
        transfers_rows,
    )

    print(
        f"[{city}] OK -> {len(routes)} lignes | {len(stops_rows)} arrêts | "
        f"{len(edges_rows)} arêtes bus | {len(transfers_rows)} transfers"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", help="Nom du dossier dans data/raw/ (ou omis pour toutes les villes GeoJSON)")
    args = parser.parse_args()

    if args.city:
        process_city(args.city)
    else:
        for d in sorted(RAW_BASE.iterdir()):
            if d.is_dir() and d.name not in ("casablanca", "rabat_sale", "oncf"):
                process_city(d.name)


if __name__ == "__main__":
    main()
