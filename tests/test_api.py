import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.main import app  # noqa: E402

client = TestClient(app)


def _find_stop_id(query: str, *, prefix: str | None = None) -> str:
    response = client.get("/stops", params={"q": query, "limit": 50})
    assert response.status_code == 200
    stops = response.json()
    for stop in stops:
        sid = stop.get("stop_id", "")
        if prefix is None or sid.startswith(prefix):
            return sid
    raise AssertionError(f"Aucun stop_id trouvé pour q={query!r}, prefix={prefix!r}")


def _find_t1_pair() -> tuple[str, str]:
    routes_resp = client.get("/routes", params={"mode": "tram", "city": "rabat_sale"})
    assert routes_resp.status_code == 200
    routes = routes_resp.json()
    t1 = next((r for r in routes if r.get("line_ref") == "T1"), None)
    assert t1 is not None, "Ligne T1 introuvable dans /routes"

    detail_resp = client.get(f"/routes/{t1['route_id']}")
    assert detail_resp.status_code == 200
    stops = detail_resp.json().get("stops", [])
    assert len(stops) >= 2, "Pas assez d'arrêts sur T1"

    first_id = stops[0]["stop_id"] if isinstance(stops[0], dict) else stops[0]
    last_id = stops[-1]["stop_id"] if isinstance(stops[-1], dict) else stops[-1]
    return first_id, last_id


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["mongodb"] == "ok"
    assert data["neo4j"] == "ok"
    assert data["graph"]["nodes"] == data["mongo_counts"]["stops"]
    assert data["graph"]["nodes"] >= 3293
    assert data["graph"]["edges"] >= 18879
    assert data["mongo_counts"]["routes"] >= 281


def test_stops_search_agdal():
    response = client.get("/stops", params={"q": "Agdal"})
    assert response.status_code == 200
    stops = response.json()
    assert isinstance(stops, list)
    assert len(stops) > 0
    assert all("agdal" in s["stop_name"].lower() for s in stops)


def test_stops_search_casabus_mekanssa():
    response = client.get("/stops", params={"q": "Mekanssa"})
    assert response.status_code == 200
    stops = response.json()
    assert isinstance(stops, list)
    assert len(stops) > 0
    assert any(s.get("stop_id", "").startswith("casabus_") for s in stops)
    assert all("mekanssa" in s["stop_name"].lower() for s in stops)


def test_stops_nearby():
    # Coordonnées proches de Agdal-Avenue de France
    response = client.get(
        "/stops/nearby",
        params={"lat": 33.9972, "lon": -6.8493, "radius": 500},
    )
    assert response.status_code == 200
    stops = response.json()
    assert isinstance(stops, list)
    assert len(stops) > 0
    assert "distance_m" in stops[0]
    assert stops[0]["distance_m"] <= 500
    distances = [s["distance_m"] for s in stops]
    assert distances == sorted(distances)


def test_routes_list_and_detail():
    response = client.get("/routes")
    assert response.status_code == 200
    routes = response.json()
    assert isinstance(routes, list)
    assert len(routes) >= 281

    tram_response = client.get("/routes", params={"mode": "tram", "city": "rabat_sale"})
    assert tram_response.status_code == 200
    tram_routes = tram_response.json()
    assert len(tram_routes) > 0
    assert all(r["mode"] == "tram" and r["city"] == "rabat_sale" for r in tram_routes)

    first_route_id = routes[0]["route_id"]
    detail_response = client.get(f"/routes/{first_route_id}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["route_id"] == first_route_id
    assert len(detail["stops"]) > 0
    assert detail["geojson"] is not None
    assert "geometry" in detail["geojson"]


def test_route_direct_t1():
    from_stop, to_stop = _find_t1_pair()
    response = client.get(
        "/route",
        params={"from_stop": from_stop, "to_stop": to_stop},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["found"] is True
    assert data["transfers_count"] >= 0
    assert len(data["segments"]) >= 1
    assert data["total_distance_m"] > 0
    assert data["total_duration_s"] > 0


def test_route_multimodal_agdal_to_sale():
    from_stop = _find_stop_id("Agdal")
    to_stop = _find_stop_id("Salé")
    response = client.get(
        "/route",
        params={
            "from_stop": from_stop,
            "to_stop": to_stop,
            "transfer_penalty_s": 180,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["found"] is True
    assert data["transfers_count"] >= 0
    assert len(data["segments"]) >= 1
    modes = {seg["mode"] for seg in data["segments"]}
    assert len(modes) >= 1
    if data["transfers_count"] >= 1:
        assert "tram" in modes or "bus" in modes


def test_route_nonexistent_stop():
    from_stop, _ = _find_t1_pair()
    response = client.get(
        "/route",
        params={"from_stop": from_stop, "to_stop": "9999999999"},
    )
    assert response.status_code == 404
    assert "detail" in response.json()


def test_geocode_stops_and_fallback():
    response = client.get("/geocode", params={"q": "Agdal", "city": "Rabat"})
    assert response.status_code == 200
    items = response.json()
    assert isinstance(items, list)
    assert len(items) > 0
    stop_items = [item for item in items if item["type"] == "stop"]
    assert len(stop_items) > 0
    assert stop_items[0]["source"] == "mongodb"
    assert stop_items[0]["stop_id"]


def test_route_walk_segment_has_geometry():
    from_stop = _find_stop_id("Agdal")
    to_stop = _find_stop_id("Salé")
    response = client.get(
        "/route",
        params={"from_stop": from_stop, "to_stop": to_stop},
    )
    assert response.status_code == 200
    data = response.json()
    walk_segments = [seg for seg in data["segments"] if seg["mode"] == "walk"]
    for seg in walk_segments:
        assert seg["geometry"]["type"] == "LineString"
        assert len(seg["geometry"]["coordinates"]) >= 2
        assert seg["geometry_source"] in {"osrm", "straight_line"}
    
def test_route_osrm():
    response = client.get(
        "/route/osrm",
        params={
            "start_lat": 33.4196,
            "start_lon": -7.8522,
            "end_lat": 33.4748,
            "end_lon": -7.7528,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["geometry"]["type"] == "LineString"
    assert len(data["geometry"]["coordinates"]) >= 2
    assert data["distance_m"] > 0
    assert data["duration_s"] > 0


def test_route_compare():
    from_stop, to_stop = _find_t1_pair()
    response = client.get(
        "/route/compare",
        params={
            "from_stop": from_stop,
            "to_stop": to_stop,
            "departure_time": "08:00",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert "time" in data
    assert "transfers" in data
    assert "walk" in data

