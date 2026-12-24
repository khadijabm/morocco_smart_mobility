# Morocco Smart Mobility

Application web de planification d'itinéraires multimodaux au Maroc (**Train, Tramway, Bus, Marche et Voiture**), combinant **MongoDB**, **Neo4j**, **FastAPI**, le routage routier en temps réel via **OSRM** et une carte interactive **Leaflet**.

---

## Fonctionnalités principales

- **Recherche d'arrêts et géocodage** : autocomplétion des arrêts stockés dans MongoDB avec fallback OpenStreetMap (`/geocode`).
- **Itinéraires multimodaux** : calcul d'itinéraires optimisés sur le graphe Neo4j selon 3 critères :
  - `time` : plus rapide
  - `transfers` : moins de correspondances
  - `walk` : moins de marche
- **Comparaison multi-critères** : affichage simultané des résultats pour les 3 critères (`/route/compare`).
- **Routage universel via OSRM** :
  - Tracé routier réel automatique lorsqu'un segment n'a pas de géométrie GeoJSON pré-enregistrée.
  - Mode **Voiture** (en bleu) pour relier directement deux points GPS libres cliqués sur la carte, même dans les villes sans arrêts MongoDB.
- **Gestion des perturbations** : fermeture et réouverture dynamique d'arrêts (`/perturbations`) avec recalcul automatique de l'itinéraire.
- **Visualisation du réseau** : affichage des lignes et des arrêts sur une carte interactive Leaflet avec popups détaillés.

---

## Architecture technique

- **Backend** : Python, FastAPI, Uvicorn, HTTPX (appels asynchrones OSRM)
- **Bases de données** :
  - **MongoDB** (`pymongo`) : métadonnées des arrêts, lignes et géométries GeoJSON
  - **Neo4j** (`neo4j`) : graphe de transport et calcul des plus courts chemins
- **Analyse et graphe** : Pandas, NetworkX
- **Frontend** : HTML, CSS, JavaScript (Vanilla), Leaflet (OpenStreetMap)
- **Tests** : Pytest (`TestClient`)

---

## Structure du projet

```text
morocco_smart_mobility/
├── backend/          # API FastAPI (main.py, endpoints REST, logique OSRM)
├── frontend/         # Interface web Leaflet (index.html, style.css, app.js)
├── scripts/          # Scripts d'import et de préparation des données (MongoDB, Neo4j, GTFS, OSM)
├── tests/            # Tests automatisés de l'API (test_api.py)
├── .env              # Variables d'environnement (URLs MongoDB / Neo4j)
├── requirements.txt  # Dépendances Python
└── README.md         # Documentation du projet
