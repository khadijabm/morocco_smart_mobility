
import json
from pathlib import Path

DATA_DIR = Path("data/raw/rabat_sale")

files = ["Lignes.geojson", "Arrets.geojson"]

for filename in files:

    print("\n" + "=" * 60)
    print("FICHIER :", filename)
    print("=" * 60)

    path = DATA_DIR / filename

    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    features = data.get("features", [])

    print("Type :", data.get("type"))
    print("Nombre de features :", len(features))

    if features:
        print("\nPremière feature :")

        print(json.dumps(
            features[0],
            indent=4,
            ensure_ascii=False
        ))
