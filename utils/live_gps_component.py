"""Bidirectional Browser GPS Geolocation & Google Maps / Leaflet component for MediFind AI."""

from typing import Any, Optional

import streamlit as st

_GPS_CSS = """
.mf-gps-box {
    background: linear-gradient(135deg, #FFFFFF 0%, #F0F7FF 60%, #ECFDF5 100%);
    border: 1.5px solid #BFDBFE;
    border-radius: 16px;
    padding: 0.9rem 1.1rem;
    box-shadow: 0 4px 14px rgba(14, 92, 214, 0.07);
    font-family: "Segoe UI", "Inter", system-ui, sans-serif;
    box-sizing: border-box;
    width: 100%;
    margin-bottom: 0.35rem;
}
.mf-gps-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 0.75rem;
}
.mf-gps-info {
    display: flex;
    flex-direction: column;
    gap: 0.22rem;
    min-width: 240px;
    flex: 1 1 340px;
}
.mf-gps-title-row {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.5rem;
}
.mf-gps-title {
    font-size: 1rem;
    font-weight: 800;
    color: #0B2545;
}
.mf-gps-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    padding: 0.16rem 0.6rem;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 700;
}
.mf-gps-pill-ok { background: #DCFCE7; color: #065F46; border: 1px solid #86EFAC; }
.mf-gps-pill-wait { background: #E0F2FE; color: #075985; border: 1px solid #7DD3FC; }
.mf-gps-pill-err { background: #FEE2E2; color: #991B1B; border: 1px solid #FCA5A5; }
.mf-gps-coords {
    font-size: 0.87rem;
    color: #1E293B;
    font-weight: 600;
    line-height: 1.4;
}
.mf-gps-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.5rem;
}
.mf-gps-btn {
    border: none;
    border-radius: 10px;
    padding: 0.52rem 0.95rem;
    font-size: 0.88rem;
    font-weight: 700;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 0.38rem;
    transition: transform 0.12s ease, box-shadow 0.12s ease, background 0.15s ease;
    white-space: nowrap;
}
.mf-gps-btn:disabled {
    opacity: 0.62;
    cursor: wait;
}
.mf-gps-btn-primary {
    background: #0E5CD6;
    color: #FFFFFF;
    box-shadow: 0 2px 8px rgba(14, 92, 214, 0.25);
}
.mf-gps-btn-primary:hover:not(:disabled) { background: #0A43A3; transform: translateY(-1px); }
.mf-gps-btn-secondary {
    background: #ECFDF5;
    color: #065F46;
    border: 1.5px solid #6EE7B7;
}
.mf-gps-btn-secondary:hover:not(:disabled) { background: #D1FAE5; transform: translateY(-1px); }
.mf-gps-btn-ghost {
    background: #FFFFFF;
    color: #334155;
    border: 1px solid #CBD5E1;
}
.mf-gps-btn-ghost:hover:not(:disabled) { background: #F8FAFC; }
.mf-gps-controls-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 0.6rem;
    margin-top: 0.55rem;
    padding-top: 0.48rem;
    border-top: 1px solid #DCE8F6;
    font-size: 0.83rem;
    color: #334155;
}
.mf-gps-consent-label {
    display: inline-flex;
    align-items: center;
    gap: 0.42rem;
    cursor: pointer;
    font-weight: 600;
    color: #0F172A;
}
.mf-gps-banner {
    margin-top: 0.55rem;
    border-radius: 10px;
    padding: 0.58rem 0.8rem;
    font-size: 0.85rem;
    font-weight: 600;
    line-height: 1.45;
    display: none;
}
.mf-gps-banner-loading {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    background: #EFF6FF;
    border: 1px solid #93C5FD;
    color: #1E40AF;
}
.mf-gps-banner-error {
    display: block;
    background: #FEF2F2;
    border: 1px solid #FCA5A5;
    color: #991B1B;
}
.mf-gps-spinner {
    width: 15px;
    height: 15px;
    border: 2.5px solid #93C5FD;
    border-top-color: #0E5CD6;
    border-radius: 50%;
    animation: mfSpin 0.8s linear infinite;
    flex-shrink: 0;
}
@keyframes mfSpin { to { transform: rotate(360deg); } }
@media (max-width: 640px) {
    .mf-gps-box { padding: 0.78rem 0.85rem; }
    .mf-gps-actions { width: 100%; }
    .mf-gps-btn { flex: 1 1 auto; justify-content: center; }
}
"""

_GPS_JS = """
export default function(component) {
    const { data, setTriggerValue, parentElement } = component;
    const cfg = data || {};
    const wrap = document.createElement('div');
    wrap.className = 'mf-gps-box';
    parentElement.innerHTML = '';
    parentElement.appendChild(wrap);

    const hasPerm = Boolean(cfg.permission_granted);
    const hasLat = typeof cfg.lat === 'number' && !Number.isNaN(cfg.lat);
    const hasLon = typeof cfg.lon === 'number' && !Number.isNaN(cfg.lon);
    const modeSource = cfg.source || 'preset';
    const accuracyTxt = (typeof cfg.accuracy === 'number' && cfg.accuracy > 0) ? ` (±${Math.round(cfg.accuracy)} m)` : '';
    const errMsg = cfg.error_message || '';
    const labelTxt = cfg.area_label || 'Bengaluru Central';

    let pillClass = 'mf-gps-pill-wait';
    let pillText = 'Location: Manual / Fallback';
    if (errMsg && !hasPerm) {
        pillClass = 'mf-gps-pill-err';
        pillText = 'GPS Permission Denied / Unavailable';
    } else if (hasPerm && modeSource === 'gps') {
        pillClass = 'mf-gps-pill-ok';
        pillText = 'Live GPS Active';
    } else if (modeSource === 'area_pin') {
        pillClass = 'mf-gps-pill-wait';
        pillText = 'Area / PIN Resolved';
    }

    const coordLine = (hasLat && hasLon)
        ? `Lat: ${Number(cfg.lat).toFixed(6)}, Lon: ${Number(cfg.lon).toFixed(6)}${accuracyTxt} · ${labelTxt}`
        : 'Waiting for location selection';

    wrap.innerHTML = `
      <div class="mf-gps-top">
        <div class="mf-gps-info">
          <div class="mf-gps-title-row">
            <span class="mf-gps-title">🛰️ Live GPS Location</span>
            <span class="mf-gps-pill ${pillClass}">${pillText}</span>
          </div>
          <div class="mf-gps-coords" data-role="coords"></div>
        </div>
        <div class="mf-gps-actions">
          <button type="button" class="mf-gps-btn mf-gps-btn-primary" data-act="detect">📍 Detect My Location</button>
          <button type="button" class="mf-gps-btn mf-gps-btn-secondary" data-act="refresh">🔄 Refresh Location</button>
          ${hasPerm ? '<button type="button" class="mf-gps-btn mf-gps-btn-ghost" data-act="clear">✖ Clear GPS</button>' : ''}
        </div>
      </div>
      <div class="mf-gps-controls-row">
        <label class="mf-gps-consent-label">
          <input type="checkbox" data-role="livewatch" ${cfg.auto_watch ? 'checked' : ''} />
          <span>Continuous live GPS updates while browsing (requires browser permission)</span>
        </label>
        <span>${cfg.save_consent ? 'Consent: Save GPS for session' : 'Privacy: Coordinates stay in browser unless consented'}</span>
      </div>
      <div class="mf-gps-banner" data-role="banner"></div>
    `;

    const coordsEl = wrap.querySelector('[data-role="coords"]');
    coordsEl.textContent = coordLine;

    const bannerEl = wrap.querySelector('[data-role="banner"]');
    const detectBtn = wrap.querySelector('[data-act="detect"]');
    const refreshBtn = wrap.querySelector('[data-act="refresh"]');
    const clearBtn = wrap.querySelector('[data-act="clear"]');
    const watchChk = wrap.querySelector('[data-role="livewatch"]');

    const showLoading = (msg) => {
        bannerEl.className = 'mf-gps-banner mf-gps-banner-loading';
        bannerEl.innerHTML = '<div class="mf-gps-spinner"></div><span></span>';
        bannerEl.querySelector('span').textContent = msg;
        if (detectBtn) detectBtn.disabled = true;
        if (refreshBtn) refreshBtn.disabled = true;
    };

    const showError = (msg) => {
        bannerEl.className = 'mf-gps-banner mf-gps-banner-error';
        bannerEl.textContent = msg;
        if (detectBtn) detectBtn.disabled = false;
        if (refreshBtn) refreshBtn.disabled = false;
    };

    if (errMsg && !bannerEl.textContent) {
        showError(errMsg);
    }

    const emitPosition = (pos, actionName) => {
        if (detectBtn) detectBtn.disabled = false;
        if (refreshBtn) refreshBtn.disabled = false;
        bannerEl.className = 'mf-gps-banner';
        bannerEl.textContent = '';
        setTriggerValue('gps_event', {
            action: actionName,
            permission_granted: true,
            lat: Number(pos.coords.latitude),
            lon: Number(pos.coords.longitude),
            accuracy: Number(pos.coords.accuracy || 0),
            timestamp: Number(pos.timestamp || Date.now()),
            nonce: Date.now(),
        });
    };

    const emitGeoError = (err, actionName) => {
        let code = err && typeof err.code === 'number' ? err.code : 2;
        let friendly = 'Unable to acquire GPS location. Please use Area / City / PIN search below.';
        if (code === 1) {
            friendly = 'Location permission was denied. Click the lock/location icon next to the browser URL bar to allow Location for MediFind AI, or enter your Area / PIN code below.';
        } else if (code === 2) {
            friendly = 'GPS location is currently unavailable from your device or network. Try clicking Refresh Location or enter your Area / PIN code below.';
        } else if (code === 3) {
            friendly = 'GPS detection timed out before a fix was received. Click Refresh Location or search by Area / PIN code below.';
        }
        showError(friendly);
        setTriggerValue('gps_event', {
            action: actionName + '_error',
            permission_granted: code === 1 ? false : hasPerm,
            error_code: code,
            error_message: friendly,
            nonce: Date.now(),
        });
    };

    const triggerGeolocation = (actionName, maximumAgeMs) => {
        if (!navigator.geolocation) {
            const msg = 'Browser Geolocation API is not supported in this browser or context (requires HTTPS or localhost). Search by Area / PIN code below.';
            showError(msg);
            setTriggerValue('gps_event', {
                action: 'unsupported',
                permission_granted: false,
                error_code: 0,
                error_message: msg,
                nonce: Date.now(),
            });
            return;
        }
        showLoading('Requesting location permission and fetching high-accuracy GPS coordinates...');
        navigator.geolocation.getCurrentPosition(
            (pos) => emitPosition(pos, actionName),
            (err) => emitGeoError(err, actionName),
            { enableHighAccuracy: true, timeout: 12000, maximumAge: maximumAgeMs }
        );
    };

    if (detectBtn) {
        detectBtn.onclick = () => triggerGeolocation('detect', 15000);
    }
    if (refreshBtn) {
        refreshBtn.onclick = () => triggerGeolocation('refresh', 0);
    }
    if (clearBtn) {
        clearBtn.onclick = () => {
            setTriggerValue('gps_event', {
                action: 'clear',
                permission_granted: false,
                nonce: Date.now(),
            });
        };
    }

    let watchId = null;
    let lastWatchSent = 0;
    let lastLat = hasLat ? cfg.lat : null;
    let lastLon = hasLon ? cfg.lon : null;

    const startWatching = () => {
        if (!navigator.geolocation || watchId !== null) return;
        watchId = navigator.geolocation.watchPosition(
            (pos) => {
                const now = Date.now();
                const nLat = Number(pos.coords.latitude);
                const nLon = Number(pos.coords.longitude);
                const movedEnough = lastLat === null || lastLon === null || Math.abs(nLat - lastLat) > 0.00018 || Math.abs(nLon - lastLon) > 0.00018;
                if (now - lastWatchSent >= 4000 && movedEnough) {
                    lastWatchSent = now;
                    lastLat = nLat;
                    lastLon = nLon;
                    emitPosition(pos, 'watch');
                }
            },
            (err) => {
                if (err && err.code === 1) {
                    emitGeoError(err, 'watch');
                }
            },
            { enableHighAccuracy: true, timeout: 15000, maximumAge: 3000 }
        );
    };

    const stopWatching = () => {
        if (watchId !== null && navigator.geolocation) {
            navigator.geolocation.clearWatch(watchId);
            watchId = null;
        }
    };

    if (watchChk) {
        watchChk.onchange = () => {
            const enabled = Boolean(watchChk.checked);
            setTriggerValue('gps_event', {
                action: 'toggle_watch',
                auto_watch: enabled,
                permission_granted: hasPerm,
                nonce: Date.now(),
            });
            if (enabled) startWatching(); else stopWatching();
        };
    }

    if (cfg.auto_watch) {
        startWatching();
    }

    // Automatically fetch lat/lon once when permission is already 'granted' and user hasn't explicitly disabled GPS
    if (cfg.auto_fetch_if_granted && !window.__mfGpsAutoFetched && navigator.geolocation && navigator.permissions && navigator.permissions.query) {
        navigator.permissions.query({ name: 'geolocation' }).then((status) => {
            if (status && status.state === 'granted' && !window.__mfGpsAutoFetched) {
                window.__mfGpsAutoFetched = true;
                triggerGeolocation('auto_gps', 30000);
            }
        }).catch(() => {});
    }

    return () => {
        stopWatching();
    };
}
"""

_MAP_CSS = """
.mf-gmap-box {
    background: #FFFFFF;
    border: 1.5px solid #DCE6F2;
    border-radius: 14px;
    overflow: hidden;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.05);
    font-family: "Segoe UI", "Inter", system-ui, sans-serif;
    width: 100%;
    box-sizing: border-box;
}
.mf-gmap-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 0.5rem;
    padding: 0.58rem 0.9rem;
    background: linear-gradient(90deg, #F8FBFF 0%, #ECFDF5 100%);
    border-bottom: 1px solid #DCE6F2;
    font-size: 0.84rem;
    font-weight: 700;
    color: #0B2545;
}
.mf-gmap-badge-google {
    background: #DBEAFE;
    color: #1E40AF;
    border: 1px solid #93C5FD;
    padding: 0.14rem 0.55rem;
    border-radius: 999px;
    font-size: 0.74rem;
}
.mf-gmap-badge-osm {
    background: #FEF3C7;
    color: #92400E;
    border: 1px solid #FCD34D;
    padding: 0.14rem 0.55rem;
    border-radius: 999px;
    font-size: 0.74rem;
}
.mf-gmap-legend {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    font-size: 0.77rem;
    font-weight: 600;
    color: #334155;
}
.mf-dot-blue { display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: #1D4ED8; border: 2px solid #FFFFFF; box-shadow: 0 0 0 1px #1D4ED8; margin-right: 4px; }
.mf-dot-green { display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: #0E9F6E; border: 2px solid #FFFFFF; box-shadow: 0 0 0 1px #0E9F6E; margin-right: 4px; }
.mf-gmap-alert {
    padding: 0.52rem 0.85rem;
    font-size: 0.82rem;
    font-weight: 600;
    background: #FFFBEB;
    color: #92400E;
    border-bottom: 1px solid #FDE68A;
    display: none;
}
.mf-gmap-canvas {
    width: 100%;
    height: 360px;
    min-height: 280px;
    background: #E8F1FA;
    position: relative;
}
.mf-gmap-popup-btn {
    display: inline-block;
    margin-top: 6px;
    padding: 4px 10px;
    border-radius: 7px;
    font-size: 12px;
    font-weight: 700;
    text-decoration: none;
    cursor: pointer;
}
.mf-gmap-popup-dir { background: #0E5CD6; color: #FFFFFF !important; margin-right: 6px; }
.mf-gmap-popup-rte { background: #ECFDF5; color: #065F46 !important; border: 1px solid #6EE7B7; }
@media (max-width: 640px) {
    .mf-gmap-canvas { height: 280px; }
}
"""

_MAP_JS = """
function ensureLeafletLoaded() {
    if (window.L && typeof window.L.map === 'function') {
        return Promise.resolve(window.L);
    }
    if (window.__mfLeafletPromise) {
        return window.__mfLeafletPromise;
    }
    window.__mfLeafletPromise = new Promise((resolve, reject) => {
        if (!document.getElementById('mf-leaflet-css')) {
            const link = document.createElement('link');
            link.id = 'mf-leaflet-css';
            link.rel = 'stylesheet';
            link.href = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css';
            document.head.appendChild(link);
        }
        const script = document.createElement('script');
        script.id = 'mf-leaflet-js';
        script.src = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js';
        script.async = true;
        script.onload = () => (window.L ? resolve(window.L) : reject(new Error('Leaflet failed to initialize')));
        script.onerror = () => reject(new Error('Unable to load OpenStreetMap Leaflet assets'));
        document.head.appendChild(script);
    });
    return window.__mfLeafletPromise;
}

function ensureGoogleMapsLoaded(apiKey) {
    if (window.google && window.google.maps && typeof window.google.maps.Map === 'function') {
        return Promise.resolve(window.google.maps);
    }
    if (window.__mfGmapsError) {
        return Promise.reject(new Error(window.__mfGmapsError));
    }
    if (window.__mfGmapsPromise && window.__mfGmapsKey === apiKey) {
        return window.__mfGmapsPromise;
    }
    window.__mfGmapsKey = apiKey;
    window.gm_authFailure = () => {
        window.__mfGmapsError = 'Google Maps API key rejected (gm_authFailure). Check GOOGLE_MAPS_API_KEY restrictions/billing in .env.';
    };
    window.__mfGmapsPromise = new Promise((resolve, reject) => {
        const prev = document.getElementById('mf-google-maps-sdk');
        if (prev) prev.remove();
        window.__mfGmapsReadyCb = () => {
            if (window.google && window.google.maps) {
                resolve(window.google.maps);
            } else {
                reject(new Error('Google Maps JS failed to initialize.'));
            }
        };
        const s = document.createElement('script');
        s.id = 'mf-google-maps-sdk';
        s.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(apiKey)}&callback=__mfGmapsReadyCb`;
        s.async = true;
        s.defer = true;
        s.onerror = () => reject(new Error('Unable to load Google Maps JavaScript API script.'));
        document.head.appendChild(s);
    });
    return window.__mfGmapsPromise;
}

function escapeHtml(str) {
    return String(str || '').replace(/[&<>"']/g, (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
}

export default function(component) {
    const { data, setTriggerValue, parentElement } = component;
    const cfg = data || {};
    const heightPx = Number(cfg.height || 360);
    const centerLat = Number(cfg.center_lat || 12.9716);
    const centerLon = Number(cfg.center_lon || 77.5946);
    const accuracyM = Number(cfg.accuracy_meters || 0);
    const pharmacies = Array.isArray(cfg.pharmacies) ? cfg.pharmacies : [];
    const route = cfg.route || null;
    const apiKey = String(cfg.api_key || '').trim();
    const zoom = Number(cfg.zoom || 13);

    const box = document.createElement('div');
    box.className = 'mf-gmap-box';
    box.innerHTML = `
      <div class="mf-gmap-header">
        <div>
          <span class="${apiKey ? 'mf-gmap-badge-google' : 'mf-gmap-badge-osm'}" data-role="provider-badge">
            ${apiKey ? 'Google Maps API' : 'OpenStreetMap Fallback (Add GOOGLE_MAPS_API_KEY in .env)'}
          </span>
        </div>
        <div class="mf-gmap-legend">
          <span><i class="mf-dot-blue"></i>Your Location</span>
          <span><i class="mf-dot-green"></i>Pharmacies (${pharmacies.length})</span>
        </div>
      </div>
      <div class="mf-gmap-alert" data-role="alert"></div>
      <div class="mf-gmap-canvas" data-role="canvas" style="height:${heightPx}px;"></div>
    `;
    parentElement.innerHTML = '';
    parentElement.appendChild(box);

    const canvas = box.querySelector('[data-role="canvas"]');
    const alertEl = box.querySelector('[data-role="alert"]');
    const badgeEl = box.querySelector('[data-role="provider-badge"]');

    let disposed = false;
    let leafletMap = null;

    const showAlert = (txt) => {
        if (!txt) return;
        alertEl.style.display = 'block';
        alertEl.textContent = txt;
    };

    const popupHtmlForPharmacy = (ph) => {
        const gDir = ph.google_directions_url || `https://www.google.com/maps/dir/?api=1&origin=${centerLat},${centerLon}&destination=${ph.latitude},${ph.longitude}&travelmode=driving`;
        const distTxt = ph.distance_label ? escapeHtml(ph.distance_label) + ' away' : '';
        return `
          <div style="font-family:Segoe UI,sans-serif;min-width:190px;max-width:260px;line-height:1.4;">
            <div style="font-weight:800;color:#0B2545;font-size:13.5px;">#${ph.rank || ''} ${escapeHtml(ph.name)}</div>
            <div style="font-size:12px;color:#334155;margin-top:2px;">${escapeHtml(ph.address)}</div>
            <div style="font-size:12px;color:#0F172A;margin-top:3px;">
              <b>PIN:</b> ${escapeHtml(ph.pincode || '—')} · <b>Tel:</b> ${escapeHtml(ph.contact_number || 'N/A')}<br/>
              <b>Distance:</b> ${distTxt}
            </div>
            <div>
              <a class="mf-gmap-popup-btn mf-gmap-popup-dir" href="${escapeHtml(gDir)}" target="_blank" rel="noopener">🧭 Get Directions</a>
            </div>
          </div>
        `;
    };

    const renderLeafletFallback = (warningText) => {
        if (warningText) {
            badgeEl.className = 'mf-gmap-badge-osm';
            badgeEl.textContent = 'OpenStreetMap Fallback Active';
            showAlert(warningText);
        }
        ensureLeafletLoaded().then((L) => {
            if (disposed) return;
            leafletMap = L.map(canvas, { zoomControl: true }).setView([centerLat, centerLon], zoom);
            L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
                maxZoom: 19,
                attribution: '&copy; OpenStreetMap contributors',
            }).addTo(leafletMap);

            // Blue User GPS Location Marker & Accuracy Halo
            const userCircle = L.circleMarker([centerLat, centerLon], {
                radius: 9,
                color: '#FFFFFF',
                weight: 3,
                fillColor: '#1D4ED8',
                fillOpacity: 1,
            }).addTo(leafletMap);
            userCircle.bindPopup(`<b>Your Current Location</b><br/>Lat: ${centerLat.toFixed(6)}, Lon: ${centerLon.toFixed(6)}<br/>${escapeHtml(cfg.user_label || '')}`);

            if (accuracyM > 0 && accuracyM < 3000) {
                L.circle([centerLat, centerLon], {
                    radius: Math.max(40, accuracyM),
                    color: '#2563EB',
                    weight: 1,
                    fillColor: '#60A5FA',
                    fillOpacity: 0.18,
                }).addTo(leafletMap);
            }

            const bounds = [[centerLat, centerLon]];
            pharmacies.forEach((ph) => {
                const lat = Number(ph.latitude);
                const lon = Number(ph.longitude);
                if (Number.isNaN(lat) || Number.isNaN(lon)) return;
                bounds.push([lat, lon]);
                const marker = L.circleMarker([lat, lon], {
                    radius: route && Number(route.pharmacy_id) === Number(ph.pharmacy_id) ? 10 : 8,
                    color: '#FFFFFF',
                    weight: 2.5,
                    fillColor: '#0E9F6E',
                    fillOpacity: 0.96,
                }).addTo(leafletMap);
                marker.bindPopup(popupHtmlForPharmacy(ph));
                marker.bindTooltip(`#${ph.rank || ''} ${ph.name} (${ph.distance_label || ''})`, { direction: 'top' });
            });

            if (route && Array.isArray(route.points) && route.points.length >= 2) {
                const poly = L.polyline(route.points, { color: '#0E5CD6', weight: 5, opacity: 0.9 }).addTo(leafletMap);
                leafletMap.fitBounds(poly.getBounds(), { padding: [32, 32] });
            } else if (bounds.length > 1) {
                leafletMap.fitBounds(bounds, { padding: [28, 28], maxZoom: 15 });
            }
        }).catch((err) => {
            if (!disposed) {
                showAlert('Map tiles unavailable offline (' + (err && err.message ? err.message : 'network error') + '). Use Get Directions buttons below.');
                canvas.innerHTML = `<div style="padding:1.25rem;color:#1E293B;font-size:0.9rem;"><b>Center:</b> ${centerLat.toFixed(6)}, ${centerLon.toFixed(6)} · <b>${pharmacies.length}</b> pharmacies located.</div>`;
            }
        });
    };

    if (apiKey) {
        ensureGoogleMapsLoaded(apiKey).then((gmaps) => {
            if (disposed) return;
            if (window.__mfGmapsError) {
                renderLeafletFallback(window.__mfGmapsError);
                return;
            }
            const gmap = new gmaps.Map(canvas, {
                center: { lat: centerLat, lng: centerLon },
                zoom,
                zoomControl: true,
                mapTypeControl: true,
                fullscreenControl: true,
                streetViewControl: false,
                gestureHandling: 'greedy',
            });

            // Blue User Location Marker
            const userMarker = new gmaps.Marker({
                position: { lat: centerLat, lng: centerLon },
                map: gmap,
                title: 'Your Current Location',
                icon: {
                    path: gmaps.SymbolPath.CIRCLE,
                    scale: 10,
                    fillColor: '#1D4ED8',
                    fillOpacity: 1,
                    strokeColor: '#FFFFFF',
                    strokeWeight: 3,
                },
                zIndex: 999,
            });
            const infoWin = new gmaps.InfoWindow();
            userMarker.addListener('click', () => {
                infoWin.setContent(`<b>Your Current Location</b><br/>Lat: ${centerLat.toFixed(6)}, Lon: ${centerLon.toFixed(6)}`);
                infoWin.open(gmap, userMarker);
            });

            if (accuracyM > 0 && accuracyM < 3000) {
                new gmaps.Circle({
                    map: gmap,
                    center: { lat: centerLat, lng: centerLon },
                    radius: Math.max(40, accuracyM),
                    strokeColor: '#2563EB',
                    strokeWeight: 1,
                    fillColor: '#60A5FA',
                    fillOpacity: 0.16,
                });
            }

            const bounds = new gmaps.LatLngBounds({ lat: centerLat, lng: centerLon });
            pharmacies.forEach((ph) => {
                const lat = Number(ph.latitude);
                const lon = Number(ph.longitude);
                if (Number.isNaN(lat) || Number.isNaN(lon)) return;
                const pos = { lat, lng: lon };
                bounds.extend(pos);
                const marker = new gmaps.Marker({
                    position: pos,
                    map: gmap,
                    title: `${ph.name} (${ph.distance_label || ''})`,
                    label: ph.rank ? { text: String(ph.rank), color: '#FFFFFF', fontWeight: 'bold', fontSize: '11px' } : undefined,
                    icon: {
                        path: gmaps.SymbolPath.CIRCLE,
                        scale: 13,
                        fillColor: '#0E9F6E',
                        fillOpacity: 0.96,
                        strokeColor: '#FFFFFF',
                        strokeWeight: 2.5,
                    },
                });
                marker.addListener('click', () => {
                    infoWin.setContent(popupHtmlForPharmacy(ph));
                    infoWin.open(gmap, marker);
                });
            });

            if (route && route.dest_lat && route.dest_lon) {
                const dService = new gmaps.DirectionsService();
                const dRenderer = new gmaps.DirectionsRenderer({ map: gmap, suppressMarkers: true });
                dService.route(
                    {
                        origin: { lat: centerLat, lng: centerLon },
                        destination: { lat: Number(route.dest_lat), lng: Number(route.dest_lon) },
                        travelMode: gmaps.TravelMode.DRIVING,
                    },
                    (res, status) => {
                        if (status === 'OK' && res) {
                            dRenderer.setDirections(res);
                        } else if (Array.isArray(route.points) && route.points.length >= 2) {
                            new gmaps.Polyline({
                                map: gmap,
                                path: route.points.map((p) => ({ lat: p[0], lng: p[1] })),
                                strokeColor: '#0E5CD6',
                                strokeOpacity: 0.9,
                                strokeWeight: 5,
                            });
                        }
                    }
                );
            } else if (pharmacies.length > 0) {
                gmap.fitBounds(bounds, 40);
            }
        }).catch((err) => {
            if (!disposed) {
                renderLeafletFallback((err && err.message) || 'Google Maps API failed to load — showing OpenStreetMap fallback.');
            }
        });
    } else {
        renderLeafletFallback('');
    }

    return () => {
        disposed = true;
        if (leafletMap && typeof leafletMap.remove === 'function') {
            try { leafletMap.remove(); } catch (e) {}
            leafletMap = null;
        }
    };
}
"""

_GPS_COMPONENT = st.components.v2.component(
    "medifind_live_gps_locator",
    css=_GPS_CSS,
    js=_GPS_JS,
    isolate_styles=False,
)

_MAP_COMPONENT = st.components.v2.component(
    "medifind_google_or_osm_map",
    css=_MAP_CSS,
    js=_MAP_JS,
    isolate_styles=False,
)


def render_gps_locator_widget(
    *,
    key: str,
    lat: Optional[float],
    lon: Optional[float],
    accuracy: float = 0.0,
    permission_granted: bool = False,
    source: str = "preset",
    area_label: str = "",
    error_message: str = "",
    auto_watch: bool = False,
    auto_fetch_if_granted: bool = True,
    save_consent: bool = False,
) -> Optional[dict[str, Any]]:
    """Mount Live GPS Locator widget and return emitted gps_event dict when user interacts."""
    res = _GPS_COMPONENT(
        key=key,
        data={
            "lat": float(lat) if lat is not None else None,
            "lon": float(lon) if lon is not None else None,
            "accuracy": float(accuracy or 0.0),
            "permission_granted": bool(permission_granted),
            "source": str(source or "preset"),
            "area_label": str(area_label or ""),
            "error_message": str(error_message or ""),
            "auto_watch": bool(auto_watch),
            "auto_fetch_if_granted": bool(auto_fetch_if_granted),
            "save_consent": bool(save_consent),
        },
        on_gps_event_change=lambda: None,
    )
    return getattr(res, "gps_event", None) if res is not None else None


def render_interactive_map_widget(
    *,
    key: str,
    api_key: str,
    center_lat: float,
    center_lon: float,
    pharmacies: list[dict[str, Any]],
    accuracy_meters: float = 0.0,
    user_label: str = "",
    route: Optional[dict[str, Any]] = None,
    zoom: int = 13,
    height: int = 360,
) -> Optional[dict[str, Any]]:
    """Mount Google Maps JS API (or OpenStreetMap Leaflet fallback) interactive map."""
    safe_pharmacies = [
        {
            "rank": idx,
            "pharmacy_id": int(ph["pharmacy_id"]),
            "name": str(ph.get("name") or "Pharmacy"),
            "address": str(ph.get("address") or ""),
            "pincode": str(ph.get("pincode") or ""),
            "contact_number": str(ph.get("contact_number") or ""),
            "latitude": float(ph["latitude"]),
            "longitude": float(ph["longitude"]),
            "distance_label": str(ph.get("distance_label") or f"{ph.get('distance_km', 0)} km"),
            "google_directions_url": str(ph.get("google_directions_url") or ""),
        }
        for idx, ph in enumerate(pharmacies, start=1)
        if ph.get("latitude") is not None and ph.get("longitude") is not None
    ]
    res = _MAP_COMPONENT(
        key=key,
        data={
            "api_key": str(api_key or "").strip(),
            "center_lat": float(center_lat),
            "center_lon": float(center_lon),
            "accuracy_meters": float(accuracy_meters or 0.0),
            "user_label": str(user_label or ""),
            "pharmacies": safe_pharmacies,
            "route": route,
            "zoom": int(zoom),
            "height": int(height),
        },
        on_map_action_change=lambda: None,
    )
    return getattr(res, "map_action", None) if res is not None else None
