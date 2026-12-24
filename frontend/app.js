(() => {
  "use strict";

  const API_BASE =
    window.location.port === "8000" && window.location.protocol.startsWith("http")
      ? window.location.origin
      : "http://127.0.0.1:8000";

  const RABAT_SALE_CENTER = [34.015, -6.835];
  const DEFAULT_ZOOM = 13;

  const state = {
    fromStop: null,
    toStop: null,
    pickMode: null,
    routesMeta: [],
    lineColors: new Map(),
    networkVisible: false,
    networkLoaded: false,
    activeRouteBounds: [],
    lastCompareData: null,
    activeCriterion: "time",
    suggestControllers: { from: null, to: null },
    suggestTimers: { from: null, to: null },
  };

  const els = {
    sidebar: document.getElementById("sidebar"),
    sheetToggle: document.getElementById("sheetToggle"),
    apiStatus: document.getElementById("apiStatus"),
    map: document.getElementById("map"),
    form: document.getElementById("routeForm"),
    fromInput: document.getElementById("fromInput"),
    toInput: document.getElementById("toInput"),
    departureTime: document.getElementById("departureTime"),
    criterionSelect: document.getElementById("criterionSelect"),
    fromSuggestions: document.getElementById("fromSuggestions"),
    toSuggestions: document.getElementById("toSuggestions"),
    clearFromBtn: document.getElementById("clearFromBtn"),
    clearToBtn: document.getElementById("clearToBtn"),
    pickFromBtn: document.getElementById("pickFromBtn"),
    pickToBtn: document.getElementById("pickToBtn"),
    swapBtn: document.getElementById("swapBtn"),
    computeBtn: document.getElementById("computeBtn"),
    toggleNetworkBtn: document.getElementById("toggleNetworkBtn"),
    resetBtn: document.getElementById("resetBtn"),
    alertBox: document.getElementById("alertBox"),
    resultsSection: document.getElementById("resultsSection"),
    compareTabs: document.getElementById("compareTabs"),
    compareTimeMeta: document.getElementById("compareTimeMeta"),
    compareTransfersMeta: document.getElementById("compareTransfersMeta"),
    compareWalkMeta: document.getElementById("compareWalkMeta"),
    timeBanner: document.getElementById("timeBanner"),
    summaryDeparture: document.getElementById("summaryDeparture"),
    summaryArrival: document.getElementById("summaryArrival"),
    summaryDuration: document.getElementById("summaryDuration"),
    summaryDistance: document.getElementById("summaryDistance"),
    summaryTransfers: document.getElementById("summaryTransfers"),
    segmentsList: document.getElementById("segmentsList"),
    stepsCount: document.getElementById("stepsCount"),
    stepsList: document.getElementById("stepsList"),
    perturbationsCount: document.getElementById("perturbationsCount"),
    perturbationStopInput: document.getElementById("perturbationStopInput"),
    addPerturbationBtn: document.getElementById("addPerturbationBtn"),
    perturbationsList: document.getElementById("perturbationsList"),
    networkLegend: document.getElementById("networkLegend"),
    networkCount: document.getElementById("networkCount"),
    mapPickBanner: document.getElementById("mapPickBanner"),
    mapPickText: document.getElementById("mapPickText"),
    cancelPickBtn: document.getElementById("cancelPickBtn"),
  };

  const map = L.map("map", { zoomControl: true }).setView(RABAT_SALE_CENTER, DEFAULT_ZOOM);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);

  const networkLayer = L.layerGroup().addTo(map);
  const routeLayer = L.layerGroup().addTo(map);
  const endpointLayer = L.layerGroup().addTo(map);

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const minutes = Math.floor(total / 60);
    const secs = total % 60;
    if (minutes === 0) return `${secs} s`;
    if (minutes >= 60) {
      const hours = Math.floor(minutes / 60);
      const remMin = minutes % 60;
      return `${hours} h ${String(remMin).padStart(2, "0")}`;
    }
    return secs >= 30 ? `${minutes + 1} min` : `${minutes} min`;
  }

  function formatDistance(meters) {
    const m = Number(meters) || 0;
    if (m >= 1000) return `${(m / 1000).toFixed(2).replace(".", ",")} km`;
    return `${Math.round(m)} m`;
  }

  function modeLabel(mode) {
    if (mode === "train") return "Train";
    if (mode === "tram") return "Tramway";
    if (mode === "bus") return "Bus";
    if (mode === "walk") return "Marche";
    if (mode === "car") return "Voiture";
    return mode || "Transport";
  }

  function getLineColor(lineRef, mode) {
    if (mode === "walk") return "#64748b";
    if (mode === "car") return "#2563eb";
    if (mode === "train") return "#7c3aed";
    if (mode === "tram") return "#f97316";
    if (mode === "bus") return "#e63946";

    if (lineRef && state.lineColors.has(String(lineRef))) {
      const c = String(state.lineColors.get(String(lineRef))).trim().toLowerCase();
      if (c && c !== "#ffffff" && c !== "#fff" && c !== "white") {
        return c;
      }
    }
    return "#e63946";
  }

  function getFitPadding() {
    if (window.innerWidth > 768) {
      return { paddingTopLeft: [420, 50], paddingBottomRight: [50, 50] };
    }
    return { paddingTopLeft: [30, 30], paddingBottomRight: [30, 260] };
  }

  function showAlert(message, type = "error") {
    els.alertBox.textContent = message;
    els.alertBox.className = `alert ${type}`;
    els.alertBox.hidden = false;
  }

  function hideAlert() {
    els.alertBox.hidden = true;
    els.alertBox.textContent = "";
  }

  function setApiStatus(status) {
    els.apiStatus.classList.remove("online", "offline");
    const label = els.apiStatus.querySelector(".status-label");
    if (status === "online") {
      els.apiStatus.classList.add("online");
      label.textContent = "En ligne";
      els.apiStatus.title = "API connectée (" + API_BASE + ")";
    } else if (status === "offline") {
      els.apiStatus.classList.add("offline");
      label.textContent = "Hors ligne";
      els.apiStatus.title = "Impossible de joindre l'API (" + API_BASE + ")";
    } else {
      label.textContent = "API";
    }
  }

  function createStopIcon(variant) {
    const size = variant === "transfer" ? 14 : 18;
    return L.divIcon({
      className: `custom-marker marker-${variant}`,
      iconSize: [size, size],
      iconAnchor: [size / 2, size / 2],
      popupAnchor: [0, -size / 2],
    });
  }

  async function apiFetch(path, options = {}) {
    const url = `${API_BASE}${path}`;
    const response = await fetch(url, options);
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const detail =
        data && typeof data.detail === "string"
          ? data.detail
          : `Erreur HTTP ${response.status}`;
      const error = new Error(detail);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  async function loadPerturbations() {
    try {
      const items = await apiFetch("/perturbations");
      const list = Array.isArray(items) ? items : [];
      els.perturbationsCount.textContent = String(list.length);
      els.perturbationsList.innerHTML = "";
      list.forEach((p) => {
        const li = document.createElement("li");
        li.className = "perturbation-item";
        li.innerHTML = `
          <span><strong>${escapeHtml(p.stop_id)}</strong>${p.reason ? ` • ${escapeHtml(p.reason)}` : ""}</span>
          <button type="button" class="perturbation-remove" data-stop-id="${escapeHtml(p.stop_id)}">Rouvrir</button>
        `;
        li.querySelector(".perturbation-remove").addEventListener("click", async () => {
          try {
            await apiFetch(`/perturbations/${encodeURIComponent(p.stop_id)}`, { method: "DELETE" });
            await loadPerturbations();
            if (state.fromStop && state.toStop) {
              await computeRoute();
            }
          } catch {
            showAlert("Impossible de supprimer la perturbation.", "error");
          }
        });
        els.perturbationsList.appendChild(li);
      });
    } catch {
      // Silencieux au chargement
    }
  }

  async function handleAddPerturbation() {
    const stopId = els.perturbationStopInput.value.trim();
    if (!stopId) {
      showAlert("Saisissez un stop_id à fermer.", "warn");
      return;
    }
    try {
      await apiFetch("/perturbations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stop_id: stopId, reason: "Arrêt fermé (démo)" }),
      });
      els.perturbationStopInput.value = "";
      showAlert(`Arrêt « ${stopId} » fermé. Recalcul en cours...`, "info");
      await loadPerturbations();
      if (state.fromStop && state.toStop) {
        await computeRoute();
      }
    } catch {
      showAlert("Impossible d'ajouter la perturbation.", "error");
    }
  }

  async function initBackendMetadata() {
    try {
      const health = await apiFetch("/health");
      setApiStatus(health && health.status === "ok" ? "online" : "offline");
      if (health && health.status !== "ok") {
        showAlert(
          "L'API répond mais une base de données (MongoDB ou Neo4j) n'est pas disponible.",
          "warn"
        );
      }
    } catch {
      setApiStatus("offline");
      showAlert(
        "API introuvable sur http://127.0.0.1:8000. Démarrez le serveur FastAPI (uvicorn backend.main:app --reload).",
        "error"
      );
      return;
    }

    await loadPerturbations();

    try {
      const routes = await apiFetch("/routes");
      if (Array.isArray(routes)) {
        state.routesMeta = routes;
        state.lineColors.clear();
        for (const r of routes) {
          if (r.line_ref && r.color && !state.lineColors.has(String(r.line_ref))) {
            state.lineColors.set(String(r.line_ref), r.color);
          }
        }
      }
    } catch {
      // Silencieux
    }
  }

  function renderEndpointMarkers() {
    endpointLayer.clearLayers();

    if (state.fromStop) {
      L.marker([state.fromStop.lat, state.fromStop.lon], {
        icon: createStopIcon("start"),
        zIndexOffset: 500,
      })
        .bindPopup(
          `<div class="popup-title">Départ</div><div>${escapeHtml(
            state.fromStop.stop_name || state.fromStop.name
          )}</div><div class="popup-sub">ID : ${escapeHtml(state.fromStop.stop_id)}</div>`
        )
        .addTo(endpointLayer);
    }

    if (state.toStop) {
      L.marker([state.toStop.lat, state.toStop.lon], {
        icon: createStopIcon("end"),
        zIndexOffset: 500,
      })
        .bindPopup(
          `<div class="popup-title">Arrivée</div><div>${escapeHtml(
            state.toStop.stop_name || state.toStop.name
          )}</div><div class="popup-sub">ID : ${escapeHtml(state.toStop.stop_id)}</div>`
        )
        .addTo(endpointLayer);
    }
  }

  function setSelectedStop(kind, stop) {
    const input = kind === "from" ? els.fromInput : els.toInput;
    const clearBtn = kind === "from" ? els.clearFromBtn : els.clearToBtn;
    const list = kind === "from" ? els.fromSuggestions : els.toSuggestions;

    if (kind === "from") state.fromStop = stop;
    else state.toStop = stop;

    input.value = stop ? stop.stop_name || stop.name || stop.stop_id : "";
    clearBtn.hidden = !stop && !input.value;
    list.hidden = true;
    list.innerHTML = "";
    renderEndpointMarkers();
  }

  async function handleSuggestionSelect(kind, item) {
    if (!item) return;

    if (item.type !== "place" && item.stop_id) {
      setSelectedStop(kind, item);
      hideAlert();
      return;
    }

    const list = kind === "from" ? els.fromSuggestions : els.toSuggestions;
    const input = kind === "from" ? els.fromInput : els.toInput;
    const placeLabel = item.label || item.name || "adresse sélectionnée";
    list.hidden = true;
    input.value = placeLabel;
    showAlert(
      `Recherche de l'arrêt le plus proche de « ${placeLabel} »...`,
      "info"
    );

    try {
      const nearby = await apiFetch(
        `/stops/nearby?lat=${encodeURIComponent(item.lat)}&lon=${encodeURIComponent(
          item.lon
        )}&radius=2000&limit=1`
      );
      setApiStatus("online");
      if (!nearby || nearby.length === 0) {
        showAlert(
          `Aucun arrêt trouvé dans un rayon de 2 km autour de « ${placeLabel} ».`,
          "warn"
        );
        return;
      }

      const nearestStop = nearby[0];
      setSelectedStop(kind, nearestStop);
      showAlert(
        `${kind === "from" ? "Départ" : "Arrivée"} fixé à l'arrêt « ${nearestStop.stop_name
        } » (${Math.round(nearestStop.distance_m)} m de « ${item.name || placeLabel} »).`,
        "info"
      );

      if (
        state.fromStop &&
        state.toStop &&
        String(state.fromStop.stop_id) !== String(state.toStop.stop_id)
      ) {
        await computeRoute();
      }
    } catch {
      setApiStatus("offline");
      showAlert(
        "Impossible de trouver l'arrêt le plus proche. Vérifiez que l'API FastAPI est démarrée.",
        "error"
      );
    }
  }

  function renderSuggestions(kind, items) {
    const list = kind === "from" ? els.fromSuggestions : els.toSuggestions;
    list.innerHTML = "";

    if (!items || items.length === 0) {
      const empty = document.createElement("li");
      empty.className = "suggestion-empty";
      empty.textContent = "Aucun arrêt ni adresse trouvé.";
      list.appendChild(empty);
      list.hidden = false;
      return;
    }

    items.forEach((item) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      const isPlace = item.type === "place";

      if (isPlace) {
        const sub = item.label && item.label !== item.name ? item.label : item.locality || "";
        li.innerHTML = `
          <span class="suggestion-name">
            <span class="suggestion-kind place">Adresse</span>
            ${escapeHtml(item.name || item.label)}
          </span>
          <span class="suggestion-meta">
            ${sub ? `<span>${escapeHtml(sub)}</span>` : "<span>Lieu / rue (OpenStreetMap)</span>"}
          </span>
        `;
      } else {
        const lines = Array.isArray(item.lines) ? item.lines.slice(0, 6).join(", ") : "";
        const modes = Array.isArray(item.modes) ? item.modes.map(modeLabel).join(" / ") : "";
        li.innerHTML = `
          <span class="suggestion-name">
            <span class="suggestion-kind stop">Arrêt</span>
            ${escapeHtml(item.stop_name || item.name || item.stop_id)}
          </span>
          <span class="suggestion-meta">
            ${modes ? `<span>${escapeHtml(modes)}</span>` : ""}
            ${lines ? `<span>• Lignes : ${escapeHtml(lines)}</span>` : ""}
          </span>
        `;
      }

      li.addEventListener("mousedown", (event) => {
        event.preventDefault();
        handleSuggestionSelect(kind, item);
      });
      list.appendChild(li);
    });

    list.hidden = false;
  }

  function setupAutocomplete(kind) {
    const input = kind === "from" ? els.fromInput : els.toInput;
    const list = kind === "from" ? els.fromSuggestions : els.toSuggestions;
    const clearBtn = kind === "from" ? els.clearFromBtn : els.clearToBtn;
    let activeIndex = -1;

    input.addEventListener("input", () => {
      const value = input.value.trim();
      clearBtn.hidden = !value;

      if (kind === "from") state.fromStop = null;
      else state.toStop = null;
      renderEndpointMarkers();

      if (state.suggestTimers[kind]) clearTimeout(state.suggestTimers[kind]);
      if (state.suggestControllers[kind]) {
        state.suggestControllers[kind].abort();
        state.suggestControllers[kind] = null;
      }

      if (value.length < 2) {
        list.hidden = true;
        list.innerHTML = "";
        return;
      }

      activeIndex = -1;
      state.suggestTimers[kind] = setTimeout(async () => {
        const controller = new AbortController();
        state.suggestControllers[kind] = controller;
        try {
          const items = await apiFetch(
            `/geocode?q=${encodeURIComponent(value)}&limit=10`,
            { signal: controller.signal }
          );
          setApiStatus("online");
          renderSuggestions(kind, items);
        } catch (err) {
          if (err.name === "AbortError") return;
          setApiStatus("offline");
          list.hidden = true;
          showAlert(
            "Impossible de charger les suggestions. Vérifiez que l'API FastAPI est démarrée.",
            "error"
          );
        }
      }, 200);
    });

    input.addEventListener("keydown", (event) => {
      const items = Array.from(list.querySelectorAll("li:not(.suggestion-empty)"));
      if (list.hidden || items.length === 0) return;

      if (event.key === "ArrowDown") {
        event.preventDefault();
        activeIndex = (activeIndex + 1) % items.length;
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        activeIndex = (activeIndex - 1 + items.length) % items.length;
      } else if (event.key === "Enter" && activeIndex >= 0) {
        event.preventDefault();
        items[activeIndex].dispatchEvent(new MouseEvent("mousedown"));
        return;
      } else if (event.key === "Escape") {
        list.hidden = true;
        return;
      } else {
        return;
      }

      items.forEach((el, i) => el.classList.toggle("active", i === activeIndex));
      items[activeIndex].scrollIntoView({ block: "nearest" });
    });

    input.addEventListener("blur", () => {
      setTimeout(() => {
        list.hidden = true;
      }, 150);
    });

    clearBtn.addEventListener("click", () => {
      setSelectedStop(kind, null);
      input.focus();
    });
  }

  function setPickMode(mode) {
    state.pickMode = mode;
    els.pickFromBtn.classList.toggle("active", mode === "from");
    els.pickToBtn.classList.toggle("active", mode === "to");
    els.pickFromBtn.setAttribute("aria-pressed", String(mode === "from"));
    els.pickToBtn.setAttribute("aria-pressed", String(mode === "to"));
    els.map.classList.toggle("picking-mode", Boolean(mode));

    if (mode) {
      els.mapPickText.textContent =
        mode === "from"
          ? "Cliquez sur la carte pour choisir le départ"
          : "Cliquez sur la carte pour choisir l'arrivée";
      els.mapPickBanner.hidden = false;
    } else {
      els.mapPickBanner.hidden = true;
    }
  }

  map.on("click", async (event) => {
    const targetKind =
      state.pickMode || (!state.fromStop ? "from" : !state.toStop ? "to" : null);
    if (!targetKind) return;

    const { lat, lng } = event.latlng;
    hideAlert();
    try {
      const nearby = await apiFetch(
        `/stops/nearby?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(
          lng
        )}&radius=1200&limit=1`
      );
      setApiStatus("online");

      if (nearby && nearby.length > 0) {
        const stop = nearby[0];
        setSelectedStop(targetKind, stop);
        showAlert(
          `${targetKind === "from" ? "Départ" : "Arrivée"} : ${stop.stop_name
          } (${Math.round(stop.distance_m)} m du clic).`,
          "info"
        );
      } else {
        // Fallback universel : utiliser directement les coordonnées GPS cliquées
        const customPoint = {
          stop_id: `gps:${lat.toFixed(5)},${lng.toFixed(5)}`,
          stop_name: `Position (${lat.toFixed(4)}, ${lng.toFixed(4)})`,
          name: `Position (${lat.toFixed(4)}, ${lng.toFixed(4)})`,
          lat: lat,
          lon: lng,
          isCustomGps: true,
        };
        setSelectedStop(targetKind, customPoint);
        showAlert(
          `${targetKind === "from" ? "Départ" : "Arrivée"} fixé à la position GPS sélectionnée (itinéraire Voiture via OSRM).`,
          "info"
        );
      }
      setPickMode(null);
    } catch {
      setApiStatus("offline");
      showAlert(
        "Impossible de rechercher l'arrêt le plus proche. Vérifiez que l'API est démarrée.",
        "error"
      );
    }
  });

  function extractSegmentCoordinates(result) {
    const steps = Array.isArray(result.steps) ? result.steps : [];
    const segments = Array.isArray(result.segments) ? result.segments : [];
    const coordsBySeg = [];

    let cursor = 0;
    for (const seg of segments) {
      const count = Math.max(2, Number(seg.stops_count) || 2);
      const slice = steps.slice(cursor, cursor + count);
      cursor += count - 1;

      const coords = slice
        .filter((s) => typeof s.lat === "number" && typeof s.lon === "number")
        .map((s) => [s.lat, s.lon]);

      if (coords.length < 2 && seg.from_stop && seg.to_stop) {
        coordsBySeg.push([
          [seg.from_stop.lat, seg.from_stop.lon],
          [seg.to_stop.lat, seg.to_stop.lon],
        ]);
      } else {
        coordsBySeg.push(coords);
      }
    }
    return coordsBySeg;
  }

  async function fetchOsrmSegmentCoords(startLat, startLon, endLat, endLon) {
    try {
      const data = await apiFetch(
        `/route/osrm?start_lat=${encodeURIComponent(startLat)}&start_lon=${encodeURIComponent(
          startLon
        )}&end_lat=${encodeURIComponent(endLat)}&end_lon=${encodeURIComponent(endLon)}`
      );
      if (
        data &&
        data.geometry &&
        data.geometry.type === "LineString" &&
        Array.isArray(data.geometry.coordinates) &&
        data.geometry.coordinates.length >= 2
      ) {
        return data.geometry.coordinates.map(([lon, lat]) => [lat, lon]);
      }
    } catch {
      // Fallback silencieux sur la ligne entre les arrêts
    }
    return null;
  }

  async function renderRouteOnMap(result) {
    routeLayer.clearLayers();
    state.activeRouteBounds = [];

    const coordsBySeg = extractSegmentCoordinates(result);
    const segments = result.segments || [];

    for (let idx = 0; idx < segments.length; idx++) {
      const seg = segments[idx];
      const isWalk = seg.mode === "walk";
      const isCar = seg.mode === "car";
      let coords = coordsBySeg[idx];
      let usedOsrm = seg.geometry_source === "osrm";

      if (
        seg.geometry &&
        seg.geometry.type === "LineString" &&
        Array.isArray(seg.geometry.coordinates) &&
        seg.geometry.coordinates.length >= 2
      ) {
        coords = seg.geometry.coordinates.map(([lon, lat]) => [lat, lon]);
      } else if (
        seg.from_stop &&
        seg.to_stop &&
        typeof seg.from_stop.lat === "number" &&
        typeof seg.from_stop.lon === "number" &&
        typeof seg.to_stop.lat === "number" &&
        typeof seg.to_stop.lon === "number"
      ) {
        const osrmCoords = await fetchOsrmSegmentCoords(
          seg.from_stop.lat,
          seg.from_stop.lon,
          seg.to_stop.lat,
          seg.to_stop.lon
        );
        if (osrmCoords) {
          coords = osrmCoords;
          usedOsrm = true;
        }
      }

      if (!coords || coords.length < 2) continue;

      const color = getLineColor(seg.line_ref, seg.mode);

      if (!isWalk) {
        L.polyline(coords, {
          color: "#ffffff",
          weight: 9,
          opacity: 0.9,
          lineCap: "round",
          lineJoin: "round",
        }).addTo(routeLayer);
      }

      const line = L.polyline(coords, {
        color,
        weight: isWalk ? 4 : 5.5,
        opacity: isWalk ? 0.95 : 0.98,
        dashArray: isWalk ? "7, 9" : null,
        lineCap: "round",
        lineJoin: "round",
      }).addTo(routeLayer);

      const walkSourceNote =
        isWalk && usedOsrm
          ? " • tracé réel (OSRM)"
          : isWalk
            ? " • ligne droite"
            : usedOsrm
              ? " • tracé routier (OSRM)"
              : "";

      const label = isWalk
        ? "Marche (correspondance)"
        : isCar
          ? "Itinéraire Voiture (OSRM)"
          : `Ligne ${escapeHtml(seg.line_ref || (seg.mode === "train" ? "ONCF" : ""))} (${escapeHtml(modeLabel(seg.mode))})`;

      line.bindPopup(
        `<div class="popup-title">${label}</div>
         <div>${escapeHtml(seg.from_stop.name)} → ${escapeHtml(seg.to_stop.name)}</div>
         <div class="popup-sub">${escapeHtml(seg.stops_count)} points • ${escapeHtml(
          formatDistance(seg.distance_m)
        )} • ${escapeHtml(formatDuration(seg.duration_s))}${escapeHtml(walkSourceNote)}</div>`
      );

      state.activeRouteBounds.push(line.getBounds());
    }

    for (let i = 1; i < segments.length; i++) {
      const prevSeg = segments[i - 1];
      const currSeg = segments[i];
      const stop = currSeg.from_stop;
      if (!stop || typeof stop.lat !== "number" || typeof stop.lon !== "number") {
        continue;
      }

      const detail =
        currSeg.mode === "walk"
          ? `Marche vers ${escapeHtml(currSeg.to_stop.name)} (${escapeHtml(
            formatDistance(currSeg.distance_m)
          )})`
          : `Correspondance : ${escapeHtml(
            prevSeg.mode === "walk" ? "Marche" : "Ligne " + prevSeg.line_ref
          )} → Ligne ${escapeHtml(currSeg.line_ref)}`;

      L.marker([stop.lat, stop.lon], {
        icon: createStopIcon("transfer"),
        zIndexOffset: 400,
      })
        .bindPopup(`<div class="popup-title">${escapeHtml(stop.name)}</div><div class="popup-sub">${detail}</div>`)
        .addTo(routeLayer);
    }

    renderEndpointMarkers();

    const allLayers = [...routeLayer.getLayers(), ...endpointLayer.getLayers()];
    if (allLayers.length > 0) {
      const bounds = L.featureGroup(allLayers).getBounds();
      if (bounds.isValid()) {
        map.fitBounds(bounds, getFitPadding());
      }
    }
  }

  function renderRouteSummary(result) {
    if (result.departure_time && result.arrival_time) {
      els.summaryDeparture.textContent = result.departure_time;
      els.summaryArrival.textContent = result.arrival_time;
      els.timeBanner.hidden = false;
    } else {
      els.timeBanner.hidden = true;
    }

    els.summaryDuration.textContent = formatDuration(result.total_duration_s);
    els.summaryDistance.textContent = formatDistance(result.total_distance_m);
    els.summaryTransfers.textContent = String(result.transfers_count ?? 0);

    els.segmentsList.innerHTML = "";
    (result.segments || []).forEach((seg, idx) => {
      const li = document.createElement("li");
      li.className = "segment-item";
      const isWalk = seg.mode === "walk";
      const isCar = seg.mode === "car";
      const color = getLineColor(seg.line_ref, seg.mode);
      const badgeStyle = isWalk ? "" : `style="background:${escapeHtml(color)}"`;
      const badgeText = isWalk
        ? "À pied"
        : isCar
          ? "OSRM"
          : seg.line_ref || (seg.mode === "train" ? "ONCF" : seg.mode);

      li.innerHTML = `
        <div class="segment-top">
          <div class="segment-badge-group">
            <span class="line-badge ${isWalk ? "walk" : ""}" ${badgeStyle}>${escapeHtml(badgeText)}</span>
            <span class="segment-mode">${escapeHtml(modeLabel(seg.mode))}</span>
          </div>
          <span class="segment-duration">${escapeHtml(formatDuration(seg.duration_s))}</span>
        </div>
        <div class="segment-stops">
          <span>${escapeHtml(seg.from_stop.name)}</span>
          <span class="arrow">→</span>
          <span>${escapeHtml(seg.to_stop.name)}</span>
        </div>
        <div class="segment-meta">
          ${isCar ? "Trajet direct" : `${escapeHtml(seg.stops_count)} arrêts`} • ${escapeHtml(formatDistance(seg.distance_m))}
        </div>
      `;

      li.addEventListener("click", () => {
        const bounds = state.activeRouteBounds[idx];
        if (bounds && bounds.isValid()) {
          map.fitBounds(bounds, getFitPadding());
        }
      });

      els.segmentsList.appendChild(li);
    });

    const steps = result.steps || [];
    els.stepsCount.textContent = String(steps.length);
    els.stepsList.innerHTML = "";
    steps.forEach((step) => {
      const li = document.createElement("li");
      const timePrefix = step.time ? `[${step.time}] ` : "";
      const tag = step.line_ref
        ? step.mode === "walk"
          ? "Marche"
          : step.mode === "car"
            ? "Voiture"
            : `Ligne ${step.line_ref}`
        : step.mode === "train"
          ? "Train ONCF"
          : "";
      li.innerHTML = `${escapeHtml(timePrefix)}<strong>${escapeHtml(step.stop_name || step.stop_id)}</strong>${tag ? ` — ${escapeHtml(tag)}` : ""
        }`;
      els.stepsList.appendChild(li);
    });

    els.resultsSection.hidden = false;
    if (window.innerWidth <= 768) {
      els.sidebar.classList.remove("collapsed");
      els.sheetToggle.setAttribute("aria-expanded", "true");
    }
  }

  function updateCompareTabsUI() {
    const cmp = state.lastCompareData;
    if (!cmp) return;

    els.compareTimeMeta.textContent =
      cmp.time && cmp.time.found ? formatDuration(cmp.time.total_duration_s) : "—";
    els.compareTransfersMeta.textContent =
      cmp.transfers && cmp.transfers.found ? `${cmp.transfers.transfers_count} corresp.` : "—";
    els.compareWalkMeta.textContent =
      cmp.walk && cmp.walk.found ? formatDistance(cmp.walk.walk_distance_m || 0) : "—";

    els.compareTabs.querySelectorAll(".compare-tab").forEach((btn) => {
      const active = btn.dataset.criterion === state.activeCriterion;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    });
  }

  async function computeRoute(overrideCriterion = null) {
    if (!state.fromStop || !state.toStop) {
      showAlert(
        "Veuillez sélectionner un arrêt de départ et un arrêt d'arrivée (via la recherche ou en cliquant sur la carte).",
        "warn"
      );
      return;
    }

    if (String(state.fromStop.stop_id) === String(state.toStop.stop_id)) {
      showAlert("Le départ et l'arrivée doivent être deux arrêts différents.", "warn");
      return;
    }

    // Si départ ou arrivée est un point GPS libre (sans arrêt MongoDB), tracer directement via OSRM en Voiture
    if (state.fromStop.isCustomGps || state.toStop.isCustomGps) {
      els.computeBtn.disabled = true;
      els.computeBtn.textContent = "Calcul OSRM...";
      try {
        const osrm = await apiFetch(
          `/route/osrm?start_lat=${encodeURIComponent(state.fromStop.lat)}&start_lon=${encodeURIComponent(
            state.fromStop.lon
          )}&end_lat=${encodeURIComponent(state.toStop.lat)}&end_lon=${encodeURIComponent(
            state.toStop.lon
          )}`
        );
        const fakeResult = {
          found: true,
          total_duration_s: osrm.duration_s,
          total_distance_m: osrm.distance_m,
          transfers_count: 0,
          segments: [
            {
              mode: "car",
              line_ref: "OSRM",
              from_stop: {
                name: state.fromStop.stop_name,
                lat: state.fromStop.lat,
                lon: state.fromStop.lon,
              },
              to_stop: {
                name: state.toStop.stop_name,
                lat: state.toStop.lat,
                lon: state.toStop.lon,
              },
              stops_count: 2,
              distance_m: osrm.distance_m,
              duration_s: osrm.duration_s,
              geometry: osrm.geometry,
              geometry_source: "osrm",
            },
          ],
          steps: [],
        };
        renderRouteSummary(fakeResult);
        await renderRouteOnMap(fakeResult);
      } catch {
        showAlert("Impossible de calculer la route via OSRM pour ces coordonnées.", "error");
      } finally {
        els.computeBtn.disabled = false;
        els.computeBtn.textContent = "Calculer l'itinéraire";
      }
      return;
    }

    const departureTime = els.departureTime.value || "08:00";
    const criterion = overrideCriterion || els.criterionSelect.value || "time";
    state.activeCriterion = criterion;
    els.criterionSelect.value = criterion;

    els.computeBtn.disabled = true;
    els.computeBtn.textContent = "Calcul en cours...";

    try {
      const result = await apiFetch(
        `/route?from_stop=${encodeURIComponent(
          state.fromStop.stop_id
        )}&to_stop=${encodeURIComponent(
          state.toStop.stop_id
        )}&departure_time=${encodeURIComponent(
          departureTime
        )}&criterion=${encodeURIComponent(criterion)}`
      );
      setApiStatus("online");

      if (!result || !result.found) {
        els.resultsSection.hidden = true;
        routeLayer.clearLayers();
        showAlert("Aucun itinéraire trouvé entre ces deux arrêts.", "warn");
        return;
      }

      renderRouteSummary(result);
      await renderRouteOnMap(result);

      // Charge aussi la comparaison des 3 critères en parallèle
      try {
        const compareData = await apiFetch(
          `/route/compare?from_stop=${encodeURIComponent(
            state.fromStop.stop_id
          )}&to_stop=${encodeURIComponent(
            state.toStop.stop_id
          )}&departure_time=${encodeURIComponent(departureTime)}`
        );
        state.lastCompareData = compareData;
        updateCompareTabsUI();
      } catch {
        // Non bloquant
      }
    } catch (err) {
      els.resultsSection.hidden = true;
      routeLayer.clearLayers();
      if (err.status === 404) {
        showAlert(err.message || "Aucun itinéraire trouvé.", "warn");
      } else {
        setApiStatus("offline");
        showAlert(
          "Impossible de calculer l'itinéraire. Vérifiez que l'API FastAPI est démarrée.",
          "error"
        );
      }
    } finally {
      els.computeBtn.disabled = false;
      els.computeBtn.textContent = "Calculer l'itinéraire";
    }
  }

  async function handleComputeRoute(event) {
    event.preventDefault();
    hideAlert();
    await computeRoute();
  }

  async function loadNetworkLines() {
    const routes = await apiFetch("/routes");
    if (Array.isArray(routes)) {
      state.routesMeta = routes;
      for (const r of routes) {
        if (r.line_ref && r.color && !state.lineColors.has(String(r.line_ref))) {
          state.lineColors.set(String(r.line_ref), r.color);
        }
      }
      els.networkCount.textContent = `${routes.length} lignes`;
    }

    const geojson = await apiFetch("/routes/geojson");
    networkLayer.clearLayers();

    if (geojson && Array.isArray(geojson.features)) {
      L.geoJSON(geojson, {
        style: (feature) => {
          const props = (feature && feature.properties) || {};
          const mode = String(props.mode || "bus").toLowerCase();
          const color = getLineColor(props.line_ref, mode);
          return {
            color,
            weight: mode === "train" ? 4.5 : mode === "tram" ? 4 : 2.3,
            opacity: mode === "train" ? 0.9 : mode === "tram" ? 0.85 : 0.5,
          };
        },
        onEachFeature: (feature, layer) => {
          const props = (feature && feature.properties) || {};
          layer.bindPopup(
            `<div class="popup-title">Ligne ${escapeHtml(props.line_ref || "")} — ${escapeHtml(
              modeLabel(String(props.mode || "").toLowerCase())
            )}</div>
             <div>${escapeHtml(props.name || "")}</div>
             <div class="popup-sub">${escapeHtml(props.origin || "")} → ${escapeHtml(
              props.destination || ""
            )}${props.length_km ? ` • ${escapeHtml(props.length_km)} km` : ""}</div>`
          );
        },
      }).addTo(networkLayer);
    }

    state.networkLoaded = true;
  }

  async function toggleNetwork() {
    hideAlert();
    if (state.networkVisible) {
      map.removeLayer(networkLayer);
      state.networkVisible = false;
      els.toggleNetworkBtn.textContent = "Afficher le réseau";
      els.toggleNetworkBtn.classList.remove("active");
      els.toggleNetworkBtn.setAttribute("aria-pressed", "false");
      els.networkLegend.hidden = true;
      return;
    }

    els.toggleNetworkBtn.disabled = true;
    els.toggleNetworkBtn.textContent = "Chargement...";
    try {
      if (!state.networkLoaded) {
        await loadNetworkLines();
      }
      networkLayer.addTo(map);
      if (routeLayer.getLayers().length > 0) {
        routeLayer.eachLayer((l) => {
          if (typeof l.bringToFront === "function") l.bringToFront();
        });
      }
      state.networkVisible = true;
      els.toggleNetworkBtn.textContent = "Masquer le réseau";
      els.toggleNetworkBtn.classList.add("active");
      els.toggleNetworkBtn.setAttribute("aria-pressed", "true");
      els.networkLegend.hidden = false;
      setApiStatus("online");
    } catch {
      setApiStatus("offline");
      els.toggleNetworkBtn.textContent = "Afficher le réseau";
      showAlert(
        "Impossible de charger les lignes du réseau. Vérifiez que l'API FastAPI est démarrée.",
        "error"
      );
    } finally {
      els.toggleNetworkBtn.disabled = false;
    }
  }

  function handleReset() {
    setPickMode(null);
    setSelectedStop("from", null);
    setSelectedStop("to", null);
    routeLayer.clearLayers();
    endpointLayer.clearLayers();
    state.activeRouteBounds = [];
    state.lastCompareData = null;
    els.resultsSection.hidden = true;
    hideAlert();
    map.setView(RABAT_SALE_CENTER, DEFAULT_ZOOM);
  }

  setupAutocomplete("from");
  setupAutocomplete("to");

  els.form.addEventListener("submit", handleComputeRoute);
  els.toggleNetworkBtn.addEventListener("click", toggleNetwork);
  els.resetBtn.addEventListener("click", handleReset);
  els.addPerturbationBtn.addEventListener("click", handleAddPerturbation);

  els.compareTabs.querySelectorAll(".compare-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const crit = btn.dataset.criterion;
      if (crit) computeRoute(crit);
    });
  });

  els.pickFromBtn.addEventListener("click", () => {
    setPickMode(state.pickMode === "from" ? null : "from");
  });
  els.pickToBtn.addEventListener("click", () => {
    setPickMode(state.pickMode === "to" ? null : "to");
  });
  els.cancelPickBtn.addEventListener("click", () => setPickMode(null));

  els.swapBtn.addEventListener("click", () => {
    const prevFrom = state.fromStop;
    const prevTo = state.toStop;
    setSelectedStop("from", prevTo);
    setSelectedStop("to", prevFrom);
  });

  els.sheetToggle.addEventListener("click", () => {
    const collapsed = els.sidebar.classList.toggle("collapsed");
    els.sheetToggle.setAttribute("aria-expanded", String(!collapsed));
    setTimeout(() => map.invalidateSize(), 260);
  });

  initBackendMetadata();
})();
