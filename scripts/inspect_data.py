
import pandas as pd
import json
from pathlib import Path

# Chemin des données
DATA_DIR = Path("data/raw/rabat_sale")

# Inspection des fichiers CSV
csv_files = [
    "routes.csv",
    "stops.csv",
    "route_stops.csv"
]

for filename in csv_files:

    print("\n" + "=" * 60)
    print("FICHIER :", filename)
    print("=" * 60)

    path = DATA_DIR / filename

    df = pd.read_csv(path)

    print("\nDimensions :", df.shape)

    print("\nColonnes :")
    print(df.columns.tolist())

    print("\nPremières lignes :")
    print(df.head())

    print("\nValeurs manquantes :")
    print(df.isnull().sum())


# Inspection du fichier JSON
print("\n===== SUMMARY JSON =====")

with open(DATA_DIR / "summary.json", encoding="utf-8") as f:
    summary = json.load(f)

print(json.dumps(summary, indent=4, ensure_ascii=False))
