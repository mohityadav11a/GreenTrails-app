// --- Map Initialization ---
const map = L.map('map', {
    zoomControl: true
}).setView([28.6139, 77.2090], 10);

const lightLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors'
});

const darkLayer = L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
    maxZoom: 19,
    attribution: '&copy; CARTO'
});

let baseLayer = lightLayer.addTo(map);

// --- UI Element References ---
const darkModeToggle = document.getElementById('darkModeToggle');
const findRouteBtn = document.getElementById('findRouteBtn');
const resetBtn = document.getElementById('resetBtn');
const resultsPanel = document.getElementById('results-panel');
const statusDiv = document.getElementById('status');
const travelMode = document.getElementById('travelMode');
const startInput = document.getElementById('startLocation');
const startResults = document.getElementById('startResults');
const endInput = document.getElementById('endLocation');
const endResults = document.getElementById('endResults');
const weatherPanel = document.getElementById('weather-panel');
const weatherWarningPanel = document.getElementById('weather-warning-panel');

// --- App State & Layers ---
let startMarker = null;
let endMarker = null;
let selectedTravelMode = 'driving-car';
let routeLayerGroup = L.featureGroup().addTo(map);
let ecoZoneLayer = L.geoJSON(null, {
    style: {
        color: "#16a34a",
        weight: 1,
        opacity: 0.6,
        fillColor: "#16a34a",
        fillOpacity: 0.2
    }
});
let aqiStationLayer = L.layerGroup();
let weatherLayer = L.layerGroup().addTo(map);

// --- Helper Functions ---
const debounce = (func, delay) => {
    let timeout;
    return function(...args) {
        const context = this;
        clearTimeout(timeout);
        timeout = setTimeout(() => func.apply(context, args), delay);
    };
};

function setStatus(html, isError = false) {
    statusDiv.innerHTML = html || '';
    statusDiv.style.color = isError ? '#ef4444' : '#6c757d';
}

function formatTimeSeconds(sec) {
    if (!sec && sec !== 0) return '-';
    const hours = Math.floor(sec / 3600);
    const minutes = Math.round((sec % 3600) / 60);
    if (hours > 0) return `${hours}h ${minutes}m`;
    return `${minutes} min`;
}

function getRouteColor(name) {
    const colors = {
        'Shortest': '#8d6e63',
        'Cleanest': '#22c55e',
        'Balanced': '#3b82f6'
    };
    return colors[name] || '#6c757d';
}

function getAQIColor(aqi) {
    if (aqi <= 50) return '#22c55e';
    if (aqi <= 100) return '#facc15';
    if (aqi <= 150) return '#f97316';
    if (aqi <= 200) return '#ef4444';
    if (aqi <= 300) return '#dc2626';
    return '#8e44ad';
}

function getWeatherIcon(weatherCode, precipitationType) {
    if (precipitationType === 1 || precipitationType === 3) return '🌧️'; // Rain or Freezing Rain
    if (precipitationType === 2 || precipitationType === 4) return '❄️'; // Snow or Ice Pellets
    const icons = {
        1000: '☀️', 1100: '☀️', 1101: '🌤️', 1102: '🌥️', 1001: '☁️',
        2000: '🌫️', 2100: '🌫️', 8000: '🌪️'
    };
    return icons[weatherCode] || '🌡️';
}

function enableFindIfReady() {
    if (startMarker && endMarker) {
        findRouteBtn.disabled = false;
        setStatus('Ready to find a Green Trail.');
    } else {
        findRouteBtn.disabled = true;
    }
}

// --- Search Logic ---
function setupSearch(inputEl, resultsEl, pointType) {
    const handleInput = async (e) => {
        const query = e.target.value;
        if (query.length < 3) {
            resultsEl.innerHTML = '';
            return;
        }

        const viewbox = map.getBounds();
        const url = new URL('https://api.openrouteservice.org/geocode/autocomplete');
        url.searchParams.append('api_key', ORS_API_KEY);
        url.searchParams.append('text', query);
        url.searchParams.append('boundary.rect.min_lon', viewbox.getWest());
        url.searchParams.append('boundary.rect.min_lat', viewbox.getSouth());
        url.searchParams.append('boundary.rect.max_lon', viewbox.getEast());
        url.searchParams.append('boundary.rect.max_lat', viewbox.getNorth());

        try {
            const res = await fetch(url);
            const data = await res.json();
            displayResults(data.features, resultsEl, pointType);
        } catch (err) {
            console.error('Autocomplete API error:', err);
        }
    };

    inputEl.addEventListener('input', debounce(handleInput, 300));
}

function displayResults(features, resultsEl, pointType) {
    resultsEl.innerHTML = '';
    if (!features) return;

    features.forEach(feature => {
        const item = document.createElement('div');
        item.className = 'result-item';
        item.textContent = feature.properties.label;
        item.dataset.lon = feature.geometry.coordinates[0];
        item.dataset.lat = feature.geometry.coordinates[1];

        item.addEventListener('click', () => {
            const lat = parseFloat(item.dataset.lat);
            const lon = parseFloat(item.dataset.lon);
            setPoint(pointType, lat, lon, item.textContent);
            resultsEl.innerHTML = '';
            document.getElementById(`${pointType}Location`).value = item.textContent;
        });
        resultsEl.appendChild(item);
    });
}

function setPoint(type, lat, lon, label) {
    const coords = L.latLng(lat, lon);
    let marker = (type === 'start') ? startMarker : endMarker;

    if (marker) {
        marker.setLatLng(coords);
    } else {
        marker = L.marker(coords, {
            draggable: true
        }).addTo(map);
        if (type === 'start') {
            startMarker = marker;
        } else {
            endMarker = marker;
        }
    }
    marker.bindPopup(label).openPopup();
    map.flyTo(coords, 14);
    enableFindIfReady();
}

// --- Event Listeners ---
map.on('click', (e) => {
    if (!startMarker) {
        setPoint('start', e.latlng.lat, e.latlng.lng, 'Start Point');
        startInput.value = `Clicked: ${e.latlng.lat.toFixed(4)}, ${e.latlng.lng.toFixed(4)}`;
    } else if (!endMarker) {
        setPoint('end', e.latlng.lat, e.latlng.lng, 'End Point');
        endInput.value = `Clicked: ${e.latlng.lat.toFixed(4)}, ${e.latlng.lng.toFixed(4)}`;
    }
    enableFindIfReady();
});

resetBtn.addEventListener('click', () => {
    if (startMarker) map.removeLayer(startMarker);
    if (endMarker) map.removeLayer(endMarker);
    startMarker = null;
    endMarker = null;
    startInput.value = '';
    endInput.value = '';
    routeLayerGroup.clearLayers();
    resultsPanel.innerHTML = '';
    resultsPanel.classList.remove('visible');
    weatherPanel.classList.remove('visible');
    weatherPanel.innerHTML = '';
    weatherWarningPanel.classList.remove('visible');
    weatherWarningPanel.textContent = '';
    weatherLayer.clearLayers();
    enableFindIfReady();
    setStatus('');
});

findRouteBtn.addEventListener('click', findRoutes);

travelMode.addEventListener('click', (e) => {
    const clickedButton = e.target.closest('.sg-btn');
    if (!clickedButton) return;
    travelMode.querySelectorAll('.sg-btn').forEach(btn => btn.classList.remove('active'));
    clickedButton.classList.add('active');
    selectedTravelMode = clickedButton.dataset.mode;
});

map.on('moveend', debounce(loadEcoZones, 750));

// --- Core Logic ---
async function findRoutes() {
    if (!startMarker || !endMarker) return;
    routeLayerGroup.clearLayers();
    resultsPanel.innerHTML = '';
    resultsPanel.classList.remove('visible');
    weatherWarningPanel.classList.remove('visible');
    weatherLayer.clearLayers();
    setStatus('Calculating Green Scores...');
    findRouteBtn.disabled = true;

    const payload = {
        start: startMarker.getLatLng(),
        end: endMarker.getLatLng(),
        profile: selectedTravelMode,
    };

    try {
        const res = await fetch('/api/route', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(payload)
        });

        if (!res.ok) {
            const err = await res.json().catch(() => ({
                error: `Server error: ${res.status}`
            }));
            throw new Error(err.error);
        }

        const data = await res.json();
        if (!data.routes || data.routes.length === 0) throw new Error('No routes found.');

        data.routes.forEach(route => {
            const latlngs = route.geometry.map(c => [c[1], c[0]]);
            const poly = L.polyline(latlngs, {
                color: getRouteColor(route.name),
                weight: 6,
                opacity: 0.85
            }).addTo(routeLayerGroup);
            poly.on('mouseover', () => poly.setStyle({
                weight: 8,
                opacity: 1
            })).on('mouseout', () => poly.setStyle({
                weight: 6,
                opacity: 0.85
            }));

            const card = document.createElement('div');
            card.className = 'route-result';
            const gradeClass = `grade-${route.green_score_grade.toLowerCase().replace('+', '-plus')}`;

            card.innerHTML = `
              <div class="green-score ${gradeClass}">
                ${route.green_score_grade}
              </div>
              <div class="route-details">
                <h3 style="color:${getRouteColor(route.name)}">${route.name}</h3>
                <p><strong>Distance:</strong> ${(route.distance_m / 1000).toFixed(1)} km</p>
                <p><strong>Avg AQI:</strong> ${route.pollution_score ?? 'N/A'}</p>
                <p><strong>CO₂ Impact:</strong> ${(route.co2_emissions_grams || 0).toFixed(0)} g</p>
              </div>
            `;
            
            card.addEventListener('click', () => {
                document.querySelectorAll('.route-result').forEach(c => c.classList.remove('selected'));
                card.classList.add('selected');
                if (IS_USER_AUTHENTICATED) {
                    route.travel_mode = selectedTravelMode;
                    saveRouteStat(route);
                    setStatus('Trail choice saved to your dashboard!');
                    setTimeout(() => setStatus('Routes loaded. Select one to save it.'), 2500);
                }
            });
            
            resultsPanel.appendChild(card);
        });
        
        resultsPanel.classList.add('visible');
        if (routeLayerGroup.getLayers().length > 0) {
            map.fitBounds(routeLayerGroup.getBounds().pad(0.15));
        }

        const cleanestRoute = data.routes.find(r => r.name === 'Cleanest') || data.routes[0];
        const routePoints = cleanestRoute.geometry;
        const weatherSamplePoints = [
            { lat: routePoints[0][1], lon: routePoints[0][0] },
            { lat: routePoints[Math.floor(routePoints.length / 2)][1], lon: routePoints[Math.floor(routePoints.length / 2)][0] },
            { lat: routePoints[routePoints.length - 1][1], lon: routePoints[routePoints.length - 1][0] }
        ];
        fetchAndDisplayWeather(weatherSamplePoints);
        
        setStatus('Routes loaded. Select one to save it.');

    } catch (err) {
        setStatus(`Error: ${err.message}`, true);
    } finally {
        findRouteBtn.disabled = false;
    }
}

async function saveRouteStat(routeData) {
    try {
        await fetch('/api/save_stat', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                distance_m: routeData.distance_m,
                greenness_percent: routeData.greenness_percent,
                pollution_score: routeData.pollution_score,
                co2_emissions_grams: routeData.co2_emissions_grams,
                travel_mode: routeData.travel_mode
            })
        });
    } catch (err) {
        console.error("Failed to save route stats:", err);
    }
}

async function loadEcoZones() {
    try {
        const res = await fetch('/api/ecozones', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                bounds: map.getBounds()
            })
        });
        if (!res.ok) throw new Error(`Eco-zone fetch failed: ${res.status}`);
        const geojsonData = await res.json();
        ecoZoneLayer.clearLayers().addData(geojsonData);
    } catch (err) {
        console.error('Eco-zone loading error:', err);
    }
}

async function loadAndDrawAqiStations() {
    try {
        const res = await fetch('/api/stations');
        if (!res.ok) throw new Error('Failed to fetch AQI stations');
        const stations = await res.json();
        aqiStationLayer.clearLayers();
        stations.forEach(station => {
            const {
                lat,
                lon,
                aqi,
                name
            } = station;
            if (lat && lon && aqi !== null) {
                L.circleMarker([lat, lon], {
                        radius: 7,
                        fillColor: getAQIColor(aqi),
                        color: '#fff',
                        weight: 1.5,
                        fillOpacity: 0.9,
                    })
                    .bindPopup(`<b>${name}</b><br>Live AQI: ${aqi}`)
                    .addTo(aqiStationLayer);
            }
        });
    } catch (err) {
        console.error(err);
        setStatus('Could not load AQI station data.', true);
    }
}

async function fetchAndDisplayWeather(points) {
    weatherLayer.clearLayers();
    weatherWarningPanel.classList.remove('visible');

    for (const point of points) {
        try {
            const res = await fetch('/api/weather', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ lat: point.lat, lon: point.lon })
            });
            if (!res.ok) continue;
            const data = await res.json();

            const icon = getWeatherIcon(data.weatherCode, data.precipitationType);
            const popupContent = `Temp: ${data.temperature?.toFixed(1) ?? '-'}°C | Wind: ${data.windSpeed?.toFixed(1) ?? '-'} m/s`;
            
            L.marker([point.lat, point.lon], {
                icon: L.divIcon({
                    html: `<div class="weather-map-icon">${icon}</div>`,
                    className: '',
                    iconSize: [50, 50],
                    iconAnchor: [25, 25]
                })
            }).bindPopup(popupContent).addTo(weatherLayer);

            if (data.precipitationType > 0) {
                weatherWarningPanel.textContent = '⚠️ Warning: Precipitation expected on this route.';
                weatherWarningPanel.classList.add('visible');
            }

        } catch (err) {
            console.error("Weather fetch error:", err);
        }
    }
}

// --- Dark Mode Logic ---
const sunIcon = `<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="5"></circle><line x1="12" y1="1" x2="12" y2="3"></line><line x1="12" y1="21" x2="12" y2="23"></line><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"></line><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"></line><line x1="1" y1="12" x2="3" y2="12"></line><line x1="21" y1="12" x2="23" y2="12"></line><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"></line><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"></line></svg>`;
const moonIcon = `<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path></svg>`;

darkModeToggle.addEventListener('click', () => {
    document.body.classList.toggle('dark-theme');
    const isDarkMode = document.body.classList.contains('dark-theme');
    localStorage.setItem('theme', isDarkMode ? 'dark' : 'light');
    updateMapTheme(isDarkMode);
});

function updateMapTheme(isDarkMode) {
    if (isDarkMode) {
        darkModeToggle.innerHTML = sunIcon;
        map.removeLayer(lightLayer);
        baseLayer = darkLayer.addTo(map);
    } else {
        darkModeToggle.innerHTML = moonIcon;
        map.removeLayer(darkLayer);
        baseLayer = lightLayer.addTo(map);
    }
}

// --- Initial Load & Layer Control ---
const savedTheme = localStorage.getItem('theme');
if (savedTheme === 'dark') {
    document.body.classList.add('dark-theme');
}

enableFindIfReady();
loadEcoZones();
loadAndDrawAqiStations();
updateMapTheme(savedTheme === 'dark');

setupSearch(startInput, startResults, 'start');
setupSearch(endInput, endResults, 'end');

const overlayMaps = {
    "<b>Routes</b>": routeLayerGroup,
    "<b>Eco Zones</b>": ecoZoneLayer,
    "<b>AQI Stations</b>": aqiStationLayer,
    "<b>Weather</b>": weatherLayer
};

L.control.layers(null, overlayMaps, {
    collapsed: false,
    position: 'topright'
}).addTo(map);