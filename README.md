# Morocco Smart Mobility

Application web de planification d'itinéraires multimodaux au Maroc (Train, Tramway, Bus, Marche et Voiture), combinant MongoDB, Neo4j, FastAPI, le routage routier en temps réel via OSRM et une carte interactive Leaflet.

## Fonctionnalités principales

* **Recherche d'arrêts et géocodage** : autocomplétion des arrêts stockés dans MongoDB avec fallback OpenStreetMap (`/geocode`).
* **Itinéraires multimodaux** : calcul d'itinéraires optimisés sur le graphe Neo4j selon 3 critères :
  * `time` : plus rapide
  * `transfers` : moins de correspondances
  * `walk` : moins de marche
* **Comparaison multi-critères** : affichage simultané des résultats pour les 3 critères (`/route/compare`).
* **Routage universel via OSRM** :
  * Tracé routier réel automatique lorsqu'un segment n'a pas de géométrie GeoJSON pré-enregistrée.
  * Mode Voiture (en bleu) pour relier directement deux points GPS libres cliqués sur la carte, même dans les villes sans arrêts MongoDB.
* **Gestion des perturbations** : fermeture et réouverture dynamique d'arrêts (`/perturbations`) avec recalcul automatique de l'itinéraire.
* **Visualisation du réseau** : affichage des lignes et des arrêts sur une carte interactive Leaflet avec popups détaillés.

## Architecture technique

* **Backend** : Python, FastAPI, Uvicorn, HTTPX (appels asynchrones OSRM)
* **Bases de données** :
  * **MongoDB** (`pymongo`) : métadonnées des arrêts, lignes et géométries GeoJSON
  * **Neo4j** (`neo4j`) : graphe de transport et calcul des plus courts chemins
* **Analyse et graphe** : Pandas, NetworkX
* **Frontend** : HTML, CSS, JavaScript (Vanilla), Leaflet (OpenStreetMap)
* **Tests** : Pytest (`TestClient`)

## Structure du projet

```text
morocco_smart_mobility/
├── backend/          # API FastAPI (main.py, endpoints REST, logique OSRM)
├── frontend/         # Interface web Leaflet (index.html, style.css, app.js)
├── scripts/          # Scripts d'import et de préparation des données (MongoDB, Neo4j, GTFS, OSM)
├── tests/            # Tests automatisés de l'API (test_api.py)
├── .env.example      # Modèle de variables d'environnement (à copier vers .env)
├── .env              # Variables d'environnement locales (ignoré par Git)
├── requirements.txt  # Dépendances Python
└── README.md         # Documentation du projet


Lancement de l'application web
Après avoir téléchargé le projet et installé les prérequis (Python 3.10+, MongoDB et Neo4j démarrés), exécute les commandes suivantes depuis la racine du dépôt :
1. Activer l'environnement virtuel et installer les dépendances
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

2. Configurer le fichier .env
MONGO_URI=mongodb://127.0.0.1:27017
MONGO_DB=morocco_smart_mobility

NEO4J_URI=neo4j://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=change_me

ORS_API_KEY=

3. Lancer le backend (FastAPI / Uvicorn)
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000

• API & documentation Swagger : http://127.0.0.1:8000/docs
4. Lancer le frontend (Leaflet)
Ouvre un second terminal à la racine du projet et exécute :
python3 -m http.server 5500 --directory frontend

• Application web : http://127.0.0.1:5500
5. Lancer les tests (optionnel)
pytest -v

