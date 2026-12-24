import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.routing import find_route, load_graph  # noqa: E402


def format_duration(seconds: float) -> str:
    total = int(round(seconds))
    minutes, secs = divmod(total, 60)
    if minutes == 0:
        return f"{secs}s"
    return f"{minutes} min {secs:02d}s"


def print_result(title: str, from_stop: str, to_stop: str, result: dict) -> None:
    print(f"\n=== {title} ===")
    print(f"De : {from_stop} -> À : {to_stop}")
    print(f"Trouvé : {result['found']}")

    if not result["found"]:
        print(f"Message : {result.get('error', 'Erreur inconnue')}")
        return

    print(
        f"Distance totale : {result['total_distance_m']:.1f} m "
        f"({result['total_distance_m'] / 1000:.2f} km)"
    )
    print(
        f"Durée estimée   : {format_duration(result['total_duration_s'])} "
        f"({result['total_duration_s']:.1f} s)"
    )
    print(f"Correspondances : {result['transfers_count']}")

    print("Segments :")
    for idx, seg in enumerate(result["segments"], start=1):
        label = (
            "Marche (correspondance)"
            if seg["mode"] == "walk"
            else f"Ligne {seg['line_ref']} ({seg['mode']})"
        )
        print(
            f"  {idx}. {label} : {seg['from_stop']['name']} -> {seg['to_stop']['name']} "
            f"| {seg['stops_count']} arrêts | {seg['distance_m']:.1f} m | "
            f"{format_duration(seg['duration_s'])}"
        )

    print(f"Étapes détaillées ({len(result['steps'])}) :")
    for step in result["steps"]:
        line_info = f" [{step['line_ref']}/{step['mode']}]" if step["line_ref"] else ""
        print(f"  - ({step['action']}) {step['stop_name']}{line_info}")


def main() -> None:
    graph = load_graph()
    print(
        f"Graphe chargé depuis Neo4j : {graph.number_of_nodes()} arrêts, "
        f"{graph.number_of_edges()} arêtes."
    )

    scenarios = [
        (
            "Scénario 1 : Trajet direct (ligne T1 - Tramway)",
            "1311854956",  # Madinat Al Irfane مدينة العرفان
            "1653197102",  # Bab Rouah باب الرواح
        ),
        (
            "Scénario 2 : Trajet avec correspondance (Rabat-Agdal -> Salé)",
            "1311859342",  # Agdal-Avenue de France أكدال-شارع فرنسا (T1)
            "8960300428",  # Hay Salam Sale (bus 4, 29, 201, 202, 204)
        ),
        (
            "Scénario 3 : Arrêt inexistant",
            "1311854956",
            "9999999999",
        ),
    ]

    for title, src, dst in scenarios:
        res = find_route(src, dst, transfer_penalty_s=180, graph=graph)
        print_result(title, src, dst, res)


if __name__ == "__main__":
    main()
