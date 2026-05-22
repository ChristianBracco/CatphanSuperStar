/**
 * ctp682_widget.js — Interactive CTP682 widget for Electron frontend
 *
 * Replicates the Tkinter Ctp682RoiReviewWidget functionality:
 * - Canvas with DICOM image + ROI overlay
 * - Drag ROI positions
 * - Rotation slider
 * - Mirror H toggle
 * - Mode selector (ROI / Ramp / Bead Ramp / PSF)
 * - WL/WW sliders
 * - Live HU measurement table
 * - Confirm button → full analysis
 */

"use strict";

// CTP682 widget state
const ctp682State = {
  initialized: false,
  center: [0, 0],
  positions: [],
  rotation: 0,
  flipH: false,
  mode: "roi", // roi | ramp | bead_ramp | psf
  psfPinType: "bead_0.28",
  psfPins: [],
  rampCorners: [],
  beadRampRects: [[], []],
  beadRampIdx: 0,
  wl: 40,
  ww: 400,
  imageShape: { height: 512, width: 512 },
  pixelSpacing: 0.5,
  roiRadiusPx: 7,
  huNominal: {},
  insertPositions: [],
  imageB64: null,
  dragIdx: null,
  confirmed: false,
};


/**
 * Initialize the CTP682 interactive widget inside the given container element.
 */
async function initCtp682Widget(containerEl) {
  containerEl.innerHTML = `
    <div class="ctp682-widget">
      <div class="ctp682-toolbar">
        <div class="ctp682-modes">
          <label class="mode-btn active" data-mode="roi">
            <input type="radio" name="ctp682mode" value="roi" checked /> ROI
          </label>
          <label class="mode-btn" data-mode="ramp">
            <input type="radio" name="ctp682mode" value="ramp" /> Ramp Wire
          </label>
          <label class="mode-btn" data-mode="bead_ramp">
            <input type="radio" name="ctp682mode" value="bead_ramp" /> Bead Ramp
          </label>
          <label class="mode-btn" data-mode="psf">
            <input type="radio" name="ctp682mode" value="psf" /> PSF/MTF
          </label>
        </div>
        <div class="ctp682-psf-types hidden" id="ctp682-psf-types">
          <label><input type="radio" name="psftype" value="bead_0.28" checked /> Bead 0.28</label>
          <label><input type="radio" name="psftype" value="wire_0.05" /> Wire 0.05</label>
          <label><input type="radio" name="psftype" value="bead_0.18" /> Bead 0.18</label>
          <button class="btn btn-xs" id="btn-clear-psf">Reset PSF</button>
        </div>
      </div>

      <div class="ctp682-controls">
        <div class="ctp682-sliders">
          <label>Rot: <input type="range" id="ctp682-rot" min="-180" max="180" step="0.5" value="0" />
            <span id="ctp682-rot-val">0°</span></label>
          <button class="btn btn-xs" id="btn-mirror-h">Mirror H: OFF</button>
          <label>WL: <input type="range" id="ctp682-wl" min="-1100" max="1100" step="1" value="40" />
            <span id="ctp682-wl-val">40</span></label>
          <label>WW: <input type="range" id="ctp682-ww" min="1" max="3000" step="1" value="400" />
            <span id="ctp682-ww-val">400</span></label>
        </div>
        <div class="ctp682-actions">
          <button class="btn btn-sm btn-primary" id="btn-ctp682-auto">Auto Place</button>
        </div>
      </div>

      <div class="ctp682-main">
        <div class="ctp682-canvas-wrap">
          <img id="ctp682-img" src="" alt="CTP682" />
          <canvas id="ctp682-canvas"></canvas>
        </div>
        <div class="ctp682-table-wrap">
          <div class="ctp682-status" id="ctp682-status">Inizializzazione...</div>
          <table class="ctp682-table" id="ctp682-roi-table">
            <thead>
              <tr><th>Materiale</th><th>HU mis.</th><th>HU nom.</th><th>ΔHU</th><th>Esito</th></tr>
            </thead>
            <tbody id="ctp682-roi-tbody"></tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  // Wire up events
  _ctp682BindEvents();

  // Call API to initialize
  try {
    const data = await apiFetch("/api/ctp682/init", { method: "POST", body: "{}" });
    ctp682State.initialized = true;
    ctp682State.center = data.center;
    ctp682State.positions = data.positions;
    ctp682State.imageShape = data.image_shape;
    ctp682State.pixelSpacing = data.pixel_spacing_mm;
    ctp682State.roiRadiusPx = data.roi_radius_px;
    ctp682State.huNominal = data.hu_nominal;
    ctp682State.insertPositions = data.insert_positions;
    ctp682State.wl = data.wl;
    ctp682State.ww = data.ww;
    ctp682State.imageB64 = data.image;

    // Set slider values
    document.getElementById("ctp682-wl").value = data.wl;
    document.getElementById("ctp682-ww").value = data.ww;
    document.getElementById("ctp682-wl-val").textContent = data.wl;
    document.getElementById("ctp682-ww-val").textContent = data.ww;

    _ctp682UpdateImage(data.image);
    _ctp682UpdateTable();
    _ctp682SetStatus(`Inizializzato — ${data.positions.length} ROI posizionate`);
  } catch (e) {
    _ctp682SetStatus(`Errore init: ${e.message}`);
  }
}


function _ctp682BindEvents() {
  // Mode selector
  document.querySelectorAll('input[name="ctp682mode"]').forEach((r) => {
    r.addEventListener("change", () => {
      ctp682State.mode = r.value;
      document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
      r.closest(".mode-btn").classList.add("active");
      const psfPanel = document.getElementById("ctp682-psf-types");
      psfPanel.classList.toggle("hidden", r.value !== "psf");
      _ctp682SetStatus(_ctp682ModeHint());
    });
  });

  // PSF pin type
  document.querySelectorAll('input[name="psftype"]').forEach((r) => {
    r.addEventListener("change", () => { ctp682State.psfPinType = r.value; });
  });

  // Clear PSF
  document.getElementById("btn-clear-psf")?.addEventListener("click", async () => {
    await apiFetch("/api/ctp682/set-psf-pins", {
      method: "POST", body: JSON.stringify({ action: "clear" })
    });
    ctp682State.psfPins = [];
    _ctp682DrawOverlay();
    _ctp682SetStatus("PSF pins resettati");
  });

  // Rotation slider
  const rotSlider = document.getElementById("ctp682-rot");
  rotSlider?.addEventListener("input", (e) => {
    document.getElementById("ctp682-rot-val").textContent = `${e.target.value}°`;
  });
  rotSlider?.addEventListener("change", async (e) => {
    ctp682State.rotation = parseFloat(e.target.value);
    await _ctp682ApplyRotation();
  });

  // Mirror H
  document.getElementById("btn-mirror-h")?.addEventListener("click", async () => {
    ctp682State.flipH = !ctp682State.flipH;
    const btn = document.getElementById("btn-mirror-h");
    btn.textContent = `Mirror H: ${ctp682State.flipH ? "ON" : "OFF"}`;
    btn.classList.toggle("active", ctp682State.flipH);
    await _ctp682ApplyRotation();
  });

  // WL/WW sliders
  document.getElementById("ctp682-wl")?.addEventListener("input", (e) => {
    document.getElementById("ctp682-wl-val").textContent = e.target.value;
  });
  document.getElementById("ctp682-ww")?.addEventListener("input", (e) => {
    document.getElementById("ctp682-ww-val").textContent = e.target.value;
  });
  document.getElementById("ctp682-wl")?.addEventListener("change", () => _ctp682RefreshImage());
  document.getElementById("ctp682-ww")?.addEventListener("change", () => _ctp682RefreshImage());

  // Auto place
  document.getElementById("btn-ctp682-auto")?.addEventListener("click", async () => {
    try {
      const data = await apiFetch("/api/ctp682/init", { method: "POST", body: "{}" });
      ctp682State.positions = data.positions;
      ctp682State.center = data.center;
      ctp682State.rotation = 0;
      document.getElementById("ctp682-rot").value = 0;
      document.getElementById("ctp682-rot-val").textContent = "0°";
      _ctp682UpdateImage(data.image);
      _ctp682UpdateTable();
      _ctp682SetStatus("ROI riposizionate automaticamente");
    } catch (e) {
      _ctp682SetStatus(`Errore auto: ${e.message}`);
    }
  });

  // Canvas interactions
  const canvas = document.getElementById("ctp682-canvas");
  if (canvas) {
    canvas.addEventListener("mousedown", _ctp682OnMouseDown);
    canvas.addEventListener("mousemove", _ctp682OnMouseMove);
    canvas.addEventListener("mouseup", _ctp682OnMouseUp);
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  }

  // Sync canvas size with image
  const img = document.getElementById("ctp682-img");
  if (img) {
    img.onload = () => _ctp682SyncCanvas();
    new ResizeObserver(() => _ctp682SyncCanvas()).observe(img);
  }
}

function _ctp682ModeHint() {
  switch (ctp682State.mode) {
    case "roi": return "Drag per spostare ROI. Click su area vuota per aggiungere.";
    case "ramp": return "Click 2 punti per definire il rettangolo rampa wire.";
    case "bead_ramp": return "Click 2 punti per ogni rettangolo bead (2 rettangoli).";
    case "psf": return "Click per posizionare pin PSF. Ctrl+Click per rimuovere.";
    default: return "";
  }
}


// ─── Canvas interaction handlers ─────────────────────────────────────────────

function _ctp682CanvasToNorm(e) {
  const canvas = document.getElementById("ctp682-canvas");
  const rect = canvas.getBoundingClientRect();
  return {
    x: (e.clientX - rect.left) / Math.max(rect.width, 1),
    y: (e.clientY - rect.top) / Math.max(rect.height, 1),
  };
}

function _ctp682NormToPixel(nx, ny) {
  return {
    row: Math.round(ny * (ctp682State.imageShape.height - 1)),
    col: Math.round(nx * (ctp682State.imageShape.width - 1)),
  };
}

function _ctp682FindNearestRoi(nx, ny) {
  const { row, col } = _ctp682NormToPixel(nx, ny);
  let bestIdx = -1, bestDist = Infinity;
  ctp682State.positions.forEach((p, i) => {
    const d = Math.hypot(p.row - row, p.col - col);
    if (d < bestDist) { bestDist = d; bestIdx = i; }
  });
  const hitRadius = ctp682State.roiRadiusPx + 15;
  return bestDist <= hitRadius ? bestIdx : -1;
}

function _ctp682OnMouseDown(e) {
  if (e.button === 2) return; // ignore right click
  const { x, y } = _ctp682CanvasToNorm(e);

  if (ctp682State.mode === "roi") {
    const idx = _ctp682FindNearestRoi(x, y);
    if (idx >= 0) {
      ctp682State.dragIdx = idx;
    }
  } else if (ctp682State.mode === "ramp") {
    ctp682State.rampCorners.push([x, y]);
    if (ctp682State.rampCorners.length >= 2) {
      _ctp682SendRamp();
    }
    _ctp682DrawOverlay();
  } else if (ctp682State.mode === "bead_ramp") {
    const idx = ctp682State.beadRampIdx;
    ctp682State.beadRampRects[idx].push([x, y]);
    if (ctp682State.beadRampRects[idx].length >= 2) {
      if (idx === 0) {
        ctp682State.beadRampIdx = 1;
        _ctp682SetStatus("Bead Ramp 1 definita. Ora definisci Ramp 2 (2 click).");
      } else {
        _ctp682SendBeadRamps();
      }
    }
    _ctp682DrawOverlay();
  } else if (ctp682State.mode === "psf") {
    const action = e.ctrlKey || e.altKey ? "remove" : "add";
    _ctp682SendPsfPin(action, x, y);
  }
}

function _ctp682OnMouseMove(e) {
  if (ctp682State.dragIdx === null) return;
  const { x, y } = _ctp682CanvasToNorm(e);
  const { row, col } = _ctp682NormToPixel(x, y);
  ctp682State.positions[ctp682State.dragIdx].row = row;
  ctp682State.positions[ctp682State.dragIdx].col = col;
  _ctp682DrawOverlay();
}

async function _ctp682OnMouseUp(e) {
  if (ctp682State.dragIdx === null) return;
  const { x, y } = _ctp682CanvasToNorm(e);
  const idx = ctp682State.dragIdx;
  ctp682State.dragIdx = null;

  // Send move to API
  try {
    const data = await apiFetch("/api/ctp682/move-roi", {
      method: "POST",
      body: JSON.stringify({ roi_index: idx, click_x: x, click_y: y }),
    });
    if (data.positions) {
      ctp682State.positions = data.positions;
      _ctp682UpdateTable();
    }
    if (data.image) _ctp682UpdateImage(data.image);
  } catch (err) {
    _ctp682SetStatus(`Errore move: ${err.message}`);
  }
}

// ─── API calls ───────────────────────────────────────────────────────────────

async function _ctp682ApplyRotation() {
  try {
    _ctp682SetStatus("Rotazione...");
    const data = await apiFetch("/api/ctp682/rotate", {
      method: "POST",
      body: JSON.stringify({
        rotation: ctp682State.rotation,
        flip_h: ctp682State.flipH,
      }),
    });
    ctp682State.positions = data.positions;
    if (data.image) _ctp682UpdateImage(data.image);
    _ctp682UpdateTable();
    _ctp682SetStatus(`Rot=${ctp682State.rotation}° Flip=${ctp682State.flipH ? "ON" : "OFF"}`);
  } catch (e) {
    _ctp682SetStatus(`Errore rotazione: ${e.message}`);
  }
}

async function _ctp682RefreshImage() {
  const wl = parseInt(document.getElementById("ctp682-wl").value) || 40;
  const ww = parseInt(document.getElementById("ctp682-ww").value) || 400;
  ctp682State.wl = wl;
  ctp682State.ww = ww;
  try {
    const data = await apiFetch("/api/ctp682/image", {
      method: "POST",
      body: JSON.stringify({ wl, ww }),
    });
    if (data.image) _ctp682UpdateImage(data.image);
  } catch (e) {
    _ctp682SetStatus(`Errore immagine: ${e.message}`);
  }
}

async function _ctp682SendRamp() {
  try {
    const data = await apiFetch("/api/ctp682/set-ramp", {
      method: "POST",
      body: JSON.stringify({ corners: ctp682State.rampCorners }),
    });
    _ctp682SetStatus(
      `Ramp: spessore=${data.thickness_mm}mm (nom=${data.nominal_mm}mm) ${data.passed ? "PASS" : "FAIL"}`
    );
    ctp682State.rampCorners = [];
  } catch (e) {
    _ctp682SetStatus(`Errore ramp: ${e.message}`);
    ctp682State.rampCorners = [];
  }
}

async function _ctp682SendBeadRamps() {
  try {
    const data = await apiFetch("/api/ctp682/set-bead-ramps", {
      method: "POST",
      body: JSON.stringify({
        rects: ctp682State.beadRampRects,
        spacing_z_mm: 1.0,
      }),
    });
    _ctp682SetStatus(
      `Bead: R1=${data.ramp1_thickness_mm}mm (${data.ramp1_n_peaks}pk) ` +
      `R2=${data.ramp2_thickness_mm}mm (${data.ramp2_n_peaks}pk) ` +
      `Media=${data.mean_thickness_mm}mm`
    );
    ctp682State.beadRampRects = [[], []];
    ctp682State.beadRampIdx = 0;
  } catch (e) {
    _ctp682SetStatus(`Errore bead: ${e.message}`);
    ctp682State.beadRampRects = [[], []];
    ctp682State.beadRampIdx = 0;
  }
}

async function _ctp682SendPsfPin(action, x, y) {
  try {
    const data = await apiFetch("/api/ctp682/set-psf-pins", {
      method: "POST",
      body: JSON.stringify({
        action,
        pin_type: ctp682State.psfPinType,
        click_x: x,
        click_y: y,
      }),
    });
    ctp682State.psfPins = data.psf_pins;
    _ctp682DrawOverlay();
    _ctp682SetStatus(`PSF: ${data.n_pins} pin posizionati`);
  } catch (e) {
    _ctp682SetStatus(`Errore PSF: ${e.message}`);
  }
}



// ─── Rendering helpers ───────────────────────────────────────────────────────

function _ctp682UpdateImage(b64) {
  const img = document.getElementById("ctp682-img");
  if (img && b64) {
    img.src = b64;
    ctp682State.imageB64 = b64;
  }
}

function _ctp682SyncCanvas() {
  const img = document.getElementById("ctp682-img");
  const canvas = document.getElementById("ctp682-canvas");
  if (!img || !canvas) return;
  canvas.width = img.clientWidth;
  canvas.height = img.clientHeight;
  canvas.style.width = `${img.clientWidth}px`;
  canvas.style.height = `${img.clientHeight}px`;
  _ctp682DrawOverlay();
}

function _ctp682DrawOverlay() {
  const canvas = document.getElementById("ctp682-canvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const sh = ctp682State.imageShape;
  const sx = canvas.width / Math.max(sh.width, 1);
  const sy = canvas.height / Math.max(sh.height, 1);

  // Draw center cross
  const [cy, cx] = ctp682State.center;
  _drawCross682(ctx, cx * sx, cy * sy, "cyan");

  // Draw ROIs
  const colors = ["#e63946", "#2a9d8f", "#e9c46a", "#457b9d", "#f4a261",
                  "#264653", "#a8dadc", "#e76f51", "#606c38", "#dda15e"];
  ctp682State.positions.forEach((p, i) => {
    const color = colors[i % colors.length];
    const x = p.col * sx;
    const y = p.row * sy;
    const r = ctp682State.roiRadiusPx * ((sx + sy) / 2);

    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, y, Math.max(3, r), 0, Math.PI * 2);
    ctx.stroke();

    // Label
    ctx.font = "10px Segoe UI";
    ctx.fillStyle = color;
    ctx.textAlign = "center";
    ctx.fillText(p.name || "", x, y - r - 4);
    ctx.fillText(`${(p.mean_hu || 0).toFixed(0)} HU`, x, y + r + 12);
    ctx.restore();
  });

  // Draw PSF pins
  const psfColors = { "bead_0.28": "#e879f9", "wire_0.05": "#fb923c", "bead_0.18": "#38bdf8" };
  ctp682State.psfPins.forEach((pin) => {
    const color = psfColors[pin.type] || "#e879f9";
    const x = pin.col * sx;
    const y = pin.row * sy;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, y, 6, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x - 3, y); ctx.lineTo(x + 3, y);
    ctx.moveTo(x, y - 3); ctx.lineTo(x, y + 3);
    ctx.stroke();
    ctx.restore();
  });

  // Draw ramp corners (in progress)
  if (ctp682State.rampCorners.length === 1) {
    const [nx, ny] = ctp682State.rampCorners[0];
    ctx.save();
    ctx.fillStyle = "#a3e635";
    ctx.beginPath();
    ctx.arc(nx * canvas.width, ny * canvas.height, 5, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  // Draw bead ramp rects (in progress)
  ctp682State.beadRampRects.forEach((rect, ri) => {
    if (rect.length >= 2) {
      const color = ri === 0 ? "#fb923c" : "#38bdf8";
      const [x0, y0] = [rect[0][0] * canvas.width, rect[0][1] * canvas.height];
      const [x1, y1] = [rect[1][0] * canvas.width, rect[1][1] * canvas.height];
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.strokeRect(Math.min(x0, x1), Math.min(y0, y1),
                     Math.abs(x1 - x0), Math.abs(y1 - y0));
      ctx.restore();
    }
  });
}

function _drawCross682(ctx, x, y, color) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(x - 10, y); ctx.lineTo(x + 10, y);
  ctx.moveTo(x, y - 10); ctx.lineTo(x, y + 10);
  ctx.stroke();
  ctx.restore();
}

function _ctp682UpdateTable() {
  const tbody = document.getElementById("ctp682-roi-tbody");
  if (!tbody) return;

  tbody.innerHTML = ctp682State.positions.map((p) => {
    const nom = p.nom_hu ?? "–";
    const delta = p.delta_hu != null ? `${p.delta_hu > 0 ? "+" : ""}${p.delta_hu.toFixed(1)}` : "–";
    const passed = p.passed === true ? '<span class="pass">✓</span>'
                 : p.passed === false ? '<span class="fail">✗</span>' : "–";
    return `<tr>
      <td>${p.name || "?"}</td>
      <td>${(p.mean_hu || 0).toFixed(1)}</td>
      <td>${nom}</td>
      <td>${delta}</td>
      <td>${passed}</td>
    </tr>`;
  }).join("");
}

function _ctp682SetStatus(msg) {
  const el = document.getElementById("ctp682-status");
  if (el) el.textContent = msg;
}
