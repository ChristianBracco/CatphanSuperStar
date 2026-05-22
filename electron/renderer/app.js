/**
 * app.js – Catphan QC Analyzer renderer
 *
 * Manages the 5-step workflow:
 *   1. Load DICOM (folder picker + model selection)
 *   2. Slice selector (thumbnail grid, module assignment)
 *   3. QC info form
 *   4. Analysis (calls Python API, shows results per module)
 *   5. Report (summary cards + images)
 */

"use strict";

// â”€â”€â”€ Constants â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

const API_BASE = "http://127.0.0.1:8700";

const MODULE_COLORS_700 = {
  ctp682: "#e63946",
  ctp714: "#2a9d8f",
  ctp515: "#e9c46a",
  ctp712: "#457b9d",
};
const MODULE_COLORS_600 = {
  ctp404: "#e63946",
  ctp591: "#2a9d8f",
  ctp528: "#e9c46a",
  ctp515: "#f4a261",
  ctp486: "#457b9d",
};
const MODULE_LABELS_700 = {
  ctp682: "CTP682 – Sensitometria",
  ctp714: "CTP714 – MTF / Risoluzione",
  ctp515: "CTP515 – Low Contrast",
  ctp712: "CTP712 – Uniformità",
};
const MODULE_LABELS_600 = {
  ctp404: "CTP404 – Sensitometria",
  ctp591: "CTP591 – Slice Thickness",
  ctp528: "CTP528 – MTF / Risoluzione",
  ctp515: "CTP515 – Low Contrast",
  ctp486: "CTP486 – Uniformità",
};

// â”€â”€â”€ App state â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

const state = {
  currentStep: 1,
  inputDir: "",
  outputDir: "",
  phantomModel: "Catphan 700",
  apiPort: 8700,
  config: {},

  // Step 2
  slices: [],
  assignments: {},       // { module: sliceIndex }
  suggestedAssignments: {},
  dicomMeta: {},
  activeModule: null,    // which module is being assigned
  wl: 700,
  ww: 1500,

  // Step 4 / 5
  results: null,
  images: null,
  overlays: {},
  htmlReportPath: null,
};

// â”€â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function moduleColors() {
  return state.phantomModel.includes("600") ? MODULE_COLORS_600 : MODULE_COLORS_700;
}
function moduleLabels() {
  return state.phantomModel.includes("600") ? MODULE_LABELS_600 : MODULE_LABELS_700;
}
function moduleOrder() {
  return Object.keys(moduleLabels());
}

function setStatus(msg) {
  document.getElementById("status-msg").textContent = msg;
}

function showStep(n) {
  document.querySelectorAll(".step-panel").forEach((p) => p.classList.remove("active"));
  document.getElementById(`step-${n}`).classList.add("active");

  document.querySelectorAll(".step").forEach((el) => {
    const s = parseInt(el.dataset.step);
    el.classList.remove("active", "done");
    if (s === n) el.classList.add("active");
    else if (s < n) el.classList.add("done");
  });

  state.currentStep = n;
}

function fmt(v, decimals = 2) {
  if (v === null || v === undefined) return "–";
  const n = parseFloat(v);
  if (isNaN(n)) return "–";
  return n.toFixed(decimals);
}

function passIcon(passed) {
  if (passed === null || passed === undefined) return '<span class="na">–</span>';
  return passed
    ? '<span class="pass">âœ“ Pass</span>'
    : '<span class="fail">âœ— Fail</span>';
}

async function apiFetch(path, opts = {}) {
  const port = state.apiPort || 8700;
  const url = `http://127.0.0.1:${port}${path}`;
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || err.message || `HTTP ${res.status}`);
  }
  return res.json();
}

// â”€â”€â”€ Grid size config â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

const GRID_SIZES = {
  S:  { minPx: 80,  label: "S" },
  M:  { minPx: 120, label: "M" },
  L:  { minPx: 180, label: "L" },
  XL: { minPx: 260, label: "XL" },
};
let currentGridSize = "M";

function applyGridSize(size) {
  currentGridSize = size;
  const { minPx } = GRID_SIZES[size];
  const grid = document.getElementById("slice-grid");
  if (grid) grid.style.gridTemplateColumns = `repeat(auto-fill, minmax(${minPx}px, 1fr))`;
  document.querySelectorAll(".size-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.size === size);
  });
}

async function checkApiHealth() {
  const badge = document.getElementById("api-status");
  // Use hardcoded port as fallback – state.apiPort may not be set yet
  const port = state.apiPort || 8700;
  try {
    const res = await fetch(`http://127.0.0.1:${port}/health`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    badge.textContent = "API OK";
    badge.className = "badge badge-ok";
    return true;
  } catch (_) {
    badge.textContent = "API offline";
    badge.className = "badge badge-err";
    return false;
  }
}

// Poll until API is ready (Electron spawns Python, may take a few seconds)
async function waitForApi() {
  const badge = document.getElementById("api-status");
  badge.textContent = "API avvio–¦";
  badge.className = "badge badge-warn";
  // Give Python a moment to start before first check
  await new Promise((r) => setTimeout(r, 1000));
  for (let i = 0; i < 50; i++) {
    if (await checkApiHealth()) return true;
    await new Promise((r) => setTimeout(r, 500));
  }
  badge.textContent = "API non disponibile";
  badge.className = "badge badge-err";
  return false;
}

// â”€â”€â”€ Step 1: Load DICOM â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function initStep1() {
  const btnInput  = document.getElementById("btn-pick-input");
  const btnOutput = document.getElementById("btn-pick-output");
  const lblInput  = document.getElementById("lbl-input");
  const lblOutput = document.getElementById("lbl-output");
  const btnLoad   = document.getElementById("btn-load-dicom");
  const progress  = document.getElementById("load-progress");
  const loadMsg   = document.getElementById("load-msg");

  function updateLoadBtn() {
    btnLoad.disabled = !(state.inputDir && state.outputDir);
  }

  btnInput.addEventListener("click", async () => {
    const dir = await window.electronAPI.pickFolder({
      title: "Seleziona cartella DICOM",
      defaultPath: state.inputDir || undefined,
    });
    if (dir) {
      state.inputDir = dir;
      lblInput.textContent = dir;
      lblInput.title = dir;
      state.config.last_input_dir = dir;
      window.electronAPI.saveConfig(state.config);
      updateLoadBtn();
    }
  });

  btnOutput.addEventListener("click", async () => {
    const dir = await window.electronAPI.pickFolder({
      title: "Seleziona cartella output",
      defaultPath: state.outputDir || undefined,
    });
    if (dir) {
      state.outputDir = dir;
      lblOutput.textContent = dir;
      lblOutput.title = dir;
      state.config.last_output_dir = dir;
      window.electronAPI.saveConfig(state.config);
      updateLoadBtn();
    }
  });

  document.querySelectorAll('input[name="phantom"]').forEach((r) => {
    r.addEventListener("change", () => {
      state.phantomModel = r.value;
      state.config.last_phantom_model = r.value;
      window.electronAPI.saveConfig(state.config);
      document.getElementById("phantom-badge").textContent = r.value;
    });
  });

  btnLoad.addEventListener("click", async () => {
    btnLoad.disabled = true;
    progress.classList.remove("hidden");
    loadMsg.textContent = "Caricamento DICOM–¦";
    setStatus("Caricamento DICOM in corso–¦");

    try {
      const data = await apiFetch("/api/load-dicom", {
        method: "POST",
        body: JSON.stringify({
          input_dir: state.inputDir,
          phantom_model: state.phantomModel,
        }),
      });

      state.slices = data.slices;
      state.suggestedAssignments = data.suggested_assignments || {};
      state.assignments = { ...state.suggestedAssignments };
      state.dicomMeta = data.dicom_meta || {};

      setStatus(`Caricate ${data.n_slices} slice – ${state.phantomModel}`);
      progress.classList.add("hidden");
      btnLoad.disabled = false;

      buildStep2();
      showStep(2);
    } catch (e) {
      progress.classList.add("hidden");
      btnLoad.disabled = false;
      setStatus(`Errore: ${e.message}`);
      alert(`Errore caricamento DICOM:\n${e.message}`);
    }
  });
}

// â”€â”€â”€ Step 2: Slice Selector â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function buildStep2() {
  const colors = moduleColors();
  const labels = moduleLabels();
  const order  = moduleOrder();

  // Title
  document.getElementById("slice-title").textContent =
    `Selezione Slice – ${state.phantomModel} (${state.slices.length} slice)`;

  // DICOM meta summary
  const m = state.dicomMeta;
  document.getElementById("dicom-meta-summary").textContent =
    [m.manufacturer, m.model_name, m.kvp ? `${m.kvp}kV` : ""].filter(Boolean).join(" · ");

  // Module legend
  const legend = document.getElementById("module-legend");
  legend.innerHTML = "";
  order.forEach((mod) => {
    const color = colors[mod];
    const assignedIdx = state.assignments[mod];
    const assignedLoc = assignedIdx !== undefined
      ? `z=${state.slices[assignedIdx]?.slice_location?.toFixed(1)}mm`
      : "– clicca una slice";

    const item = document.createElement("div");
    item.className = "legend-item" + (state.activeModule === mod ? " active" : "");
    item.style.color = color;
    item.dataset.module = mod;
    item.innerHTML = `
      <span class="legend-dot" style="background:${color}"></span>
      <span>${labels[mod]}</span>
      <span class="legend-assigned" id="legend-assigned-${mod}">${assignedLoc}</span>
    `;
    item.title = `Clicca per selezionare ${labels[mod]}, poi clicca una slice`;
    item.addEventListener("click", () => {
      state.activeModule = mod;
      document.querySelectorAll(".legend-item").forEach((el) => el.classList.remove("active"));
      item.classList.add("active");
      setStatus(`Modulo attivo: ${labels[mod]} – clicca una slice per assegnare`);
    });
    legend.appendChild(item);
  });

  // Set first module as active
  if (!state.activeModule) state.activeModule = order[0];
  const firstItem = legend.querySelector(`[data-module="${state.activeModule}"]`);
  if (firstItem) firstItem.classList.add("active");

  // Confirm button
  const btnConfirm = document.getElementById("btn-confirm-slices");
  btnConfirm.disabled = false;
  btnConfirm.onclick = () => {
    buildStep3();
    showStep(3);
  };

  // WL/WW controls + presets
  const wlInput = document.getElementById("wl-input");
  const wwInput = document.getElementById("ww-input");

  async function applyWLWW() {
    const wl = parseFloat(wlInput.value) || 700;
    const ww = parseFloat(wwInput.value) || 1500;
    state.wl = wl;
    state.ww = ww;

    // Mark active preset
    document.querySelectorAll(".preset-btn").forEach((b) => {
      b.classList.toggle(
        "active",
        parseFloat(b.dataset.wl) === wl && parseFloat(b.dataset.ww) === ww
      );
    });

    setStatus("Aggiornamento thumbnails–¦");
    try {
      const data = await apiFetch("/api/thumbnails", {
        method: "POST",
        body: JSON.stringify({ wl, ww }),
      });
      // Update cached thumbnails
      data.thumbnails.forEach(({ index, thumbnail }) => {
        if (state.slices[index]) state.slices[index].thumbnail = thumbnail;
      });
      renderSliceGrid();
      setStatus(`WL=${wl} WW=${ww} applicato`);
    } catch (e) {
      setStatus(`Errore WL/WW: ${e.message}`);
    }
  }

  document.getElementById("btn-refresh-thumbs").addEventListener("click", applyWLWW);

  // Reset modules button
  document.getElementById("btn-reset-modules").addEventListener("click", () => {
    state.assignments = {};
    state.activeModule = null;
    const order = moduleOrder();
    if (order.length > 0) {
      state.activeModule = order[0];
    }
    buildStep2();
    setStatus("Selezione moduli resettata");
  });

  // Preset buttons
  document.querySelectorAll(".preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      wlInput.value = btn.dataset.wl;
      wwInput.value = btn.dataset.ww;
      applyWLWW();
    });
  });

  // Mark CT preset as active by default
  document.querySelectorAll(".preset-btn").forEach((b) => {
    if (parseFloat(b.dataset.wl) === state.wl && parseFloat(b.dataset.ww) === state.ww) {
      b.classList.add("active");
    }
  });

  // Size buttons
  document.querySelectorAll(".size-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyGridSize(btn.dataset.size));
  });
  applyGridSize(currentGridSize);

  // Z-range hint
  const hint = document.getElementById("wlww-hint");
  if (hint && state.slices.length > 0) {
    const zMin = state.slices[0].slice_location;
    const zMax = state.slices[state.slices.length - 1].slice_location;
    hint.textContent = `#0=z${zMin}mm â†’ #${state.slices.length - 1}=z${zMax}mm  ·  Clicca thumbnail per assegnare modulo attivo`;
  }

  renderSliceGrid();
}

function renderSliceGrid() {
  const grid   = document.getElementById("slice-grid");
  const colors = moduleColors();

  grid.innerHTML = "";

  // Slices are already sorted ascending by z from the API (index 0 = lowest z)
  state.slices.forEach((sl, idx) => {
    const assignedMod = Object.entries(state.assignments).find(([, v]) => v === idx)?.[0];
    const color = assignedMod ? colors[assignedMod] : null;

    const thumb = document.createElement("div");
    thumb.className = "slice-thumb" + (assignedMod ? " assigned" : "");
    if (color) thumb.style.setProperty("--module-color", color);

    const badgeHtml = assignedMod
      ? `<div class="thumb-badge" style="background:${color}">${assignedMod.toUpperCase()}</div>`
      : "";

    thumb.innerHTML = `
      <img src="${sl.thumbnail}" alt="slice ${idx}" loading="lazy" />
      <div class="thumb-info">#${idx} z=${sl.slice_location}mm</div>
      ${badgeHtml}
    `;

    thumb.title = `#${idx}  z=${sl.slice_location}mm`;

    thumb.addEventListener("click", async () => {
      if (!state.activeModule) return;

      // Assign this slice to the active module
      state.assignments[state.activeModule] = idx;
      updateLegendAssigned(state.activeModule, sl.slice_location);

      // â”€â”€ Auto-suggest other modules from this reference slice â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
      try {
        const data = await apiFetch("/api/suggest-from-slice", {
          method: "POST",
          body: JSON.stringify({
            reference_index: idx,
            reference_module: state.activeModule,
          }),
        });

        const order = moduleOrder();
        let autoCount = 0;
        order.forEach((mod) => {
          if (mod === state.activeModule) return;
          // Only fill modules that haven't been manually assigned yet
          if (state.assignments[mod] === undefined) {
            const s = data.suggestions[mod];
            if (s) {
              state.assignments[mod] = s.index;
              updateLegendAssigned(mod, s.slice_location);
              autoCount++;
            }
          }
        });

        if (autoCount > 0) {
          setStatus(`${state.activeModule.toUpperCase()} assegnato – ${autoCount} moduli auto-suggeriti per z-offset`);
        } else {
          setStatus(`${state.activeModule.toUpperCase()} assegnato a z=${sl.slice_location}mm`);
        }
      } catch (e) {
        setStatus(`${state.activeModule.toUpperCase()} assegnato (auto-suggest fallito: ${e.message})`);
      }

      // Advance active module to next unassigned one
      const order = moduleOrder();
      const nextMod = order.find(
        (m) => m !== state.activeModule && state.assignments[m] === undefined
      );
      if (nextMod) {
        state.activeModule = nextMod;
        document.querySelectorAll(".legend-item").forEach((el) => el.classList.remove("active"));
        const nextItem = document.querySelector(`[data-module="${nextMod}"]`);
        if (nextItem) nextItem.classList.add("active");
      } else {
        // All assigned – highlight confirm button
        const btnConfirm = document.getElementById("btn-confirm-slices");
        if (btnConfirm) {
          btnConfirm.style.animation = "pulse 0.6s ease 2";
          setStatus("Tutte le slice assegnate – clicca 'Conferma Selezione' per continuare");
        }
      }

      renderSliceGrid();
    });

    grid.appendChild(thumb);
  });
}

function updateLegendAssigned(mod, loc) {
  const el = document.getElementById(`legend-assigned-${mod}`);
  if (el) el.textContent = `z=${loc.toFixed(1)}mm`;
}

// â”€â”€â”€ Step 3: QC Info Form â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function buildStep3() {
  // Set today's date
  const today = new Date().toISOString().slice(0, 10);
  document.getElementById("info-data").value = today;

  // Show DICOM meta card
  const m = state.dicomMeta;
  const metaCard = document.getElementById("dicom-meta-card");
  const metaGrid = document.getElementById("dicom-meta-grid");
  if (m && Object.keys(m).length > 0) {
    metaCard.classList.remove("hidden");
    const rows = [
      ["Produttore",    m.manufacturer],
      ["Modello",       m.model_name],
      ["Istituzione",   m.institution_name],
      ["kVp",           m.kvp ? `${m.kvp} kV` : "–"],
      ["Spessore slice",m.slice_thickness_mm ? `${m.slice_thickness_mm} mm` : "–"],
      ["Pixel spacing", m.pixel_spacing_mm ? `${m.pixel_spacing_mm} mm` : "–"],
      ["Data studio",   m.study_date || "–"],
      ["Protocollo",    m.protocol_name || "–"],
      ["Serie",         m.series_description || "–"],
    ];
    metaGrid.innerHTML = rows
      .map(([k, v]) => `<span class="meta-key">${k}</span><span class="meta-val">${v || "–"}</span>`)
      .join("");
  }

  document.getElementById("btn-confirm-info").onclick = () => {
    runAnalysis();
  };
}

// â”€â”€â”€ Step 4: Analysis â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

async function runAnalysis() {
  showStep(4);

  const meta = {
    data_controllo: document.getElementById("info-data").value,
    tipo_controllo: document.querySelector('input[name="tipo"]:checked')?.value || "Costanza",
    presidio:       document.getElementById("info-presidio").value,
    sala:           document.getElementById("info-sala").value,
    operatori:      document.getElementById("info-operatori").value,
    note:           document.getElementById("info-note").value || null,
    phantom_model:  state.phantomModel,
    input_dir:      state.inputDir,
  };

  const assignments = Object.entries(state.assignments).map(([module, slice_index]) => ({
    module,
    slice_index,
  }));

  // Build tabs
  const labels = moduleLabels();
  const colors = moduleColors();
  const order  = moduleOrder();

  const tabBar     = document.getElementById("module-tabs");
  const tabContent = document.getElementById("module-tab-content");
  tabBar.innerHTML = "";
  tabContent.innerHTML = "";

  order.forEach((mod, i) => {
    // Tab button
    const btn = document.createElement("button");
    btn.className = "tab-btn" + (i === 0 ? " active" : "");
    btn.dataset.module = mod;
    btn.textContent = labels[mod];
    btn.style.borderBottomColor = i === 0 ? colors[mod] : "transparent";
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => {
        b.classList.remove("active");
        b.style.borderBottomColor = "transparent";
      });
      btn.classList.add("active");
      btn.style.borderBottomColor = colors[mod];
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      document.getElementById(`pane-${mod}`).classList.add("active");
    });
    tabBar.appendChild(btn);

    // Tab pane
    const pane = document.createElement("div");
    pane.className = "tab-pane" + (i === 0 ? " active" : "");
    pane.id = `pane-${mod}`;
    pane.innerHTML = `
      <div class="module-card">
        <div class="module-card-header">
          <h3 style="color:${colors[mod]}">${labels[mod]}</h3>
          <span class="module-status-badge status-idle" id="status-${mod}">In attesa</span>
        </div>
        <div id="content-${mod}">
          <div class="progress-area">
            <div class="spinner"></div>
            <span>Analisi in corso–¦</span>
          </div>
        </div>
      </div>
    `;
    tabContent.appendChild(pane);
  });

  document.getElementById("analysis-title").textContent =
    `Analisi ${state.phantomModel} – in corso–¦`;

  const progressBar  = document.getElementById("analysis-progress-bar");
  const progressFill = document.getElementById("analysis-progress-fill");
  progressBar.classList.remove("hidden");
  progressFill.style.width = "10%";
  setStatus("Analisi in corso–¦");

  try {
    progressFill.style.width = "30%";

    const data = await apiFetch("/api/run-analysis", {
      method: "POST",
      body: JSON.stringify({
        output_dir: state.outputDir,
        assignments,
        meta_info: meta,
      }),
    });

    progressFill.style.width = "100%";
    state.results = data.results;
    state.images  = data.images;
    state.overlays = data.overlays || {};
    state.htmlReportPath = data.html_report_path;

    // Populate each tab
    order.forEach((mod) => {
      const modResults = data.results?.[mod];
      const modImage   = data.images?.[mod];
      renderModuleTab(mod, modResults, modImage, data.overlays?.[mod]);
    });

    document.getElementById("analysis-title").textContent =
      `Analisi ${state.phantomModel} – Completata âœ“`;

    const btnReport = document.getElementById("btn-go-report");
    btnReport.classList.remove("hidden");
    btnReport.onclick = () => {
      buildStep5(data);
      showStep(5);
    };

    setStatus(`Analisi completata – ${data.modules_analyzed?.length || 0} moduli`);

  } catch (e) {
    progressFill.style.width = "0%";
    document.getElementById("analysis-title").textContent = "Errore analisi";
    setStatus(`Errore: ${e.message}`);

    order.forEach((mod) => {
      const badge = document.getElementById(`status-${mod}`);
      const content = document.getElementById(`content-${mod}`);
      if (badge) { badge.textContent = "Errore"; badge.className = "module-status-badge status-error"; }
      if (content) content.innerHTML = `<div class="error-msg">${e.message}</div>`;
    });
  }
}

// â”€â”€â”€ Module tab renderers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function renderModuleTab(mod, results, imageB64, overlay) {
  const badge   = document.getElementById(`status-${mod}`);
  const content = document.getElementById(`content-${mod}`);
  const tabBtn  = document.querySelector(`.tab-btn[data-module="${mod}"]`);

  if (!results) {
    if (badge)  { badge.textContent = "Non eseguito"; badge.className = "module-status-badge status-idle"; }
    if (content) content.innerHTML = `<p style="color:var(--text-dim);font-size:13px">Nessun risultato disponibile per questo modulo.</p>`;
    return;
  }

  if (badge)  { badge.textContent = "Completato"; badge.className = "module-status-badge status-done"; }
  if (tabBtn) tabBtn.classList.add("done");

  let html = "";

  switch (mod) {
    case "ctp682":
      // Use interactive widget instead of static render
      if (content) {
        content.innerHTML = '<div id="ctp682-widget-container"></div>';
        setTimeout(() => {
          const container = document.getElementById("ctp682-widget-container");
          if (container && typeof initCtp682Widget === "function") {
            initCtp682Widget(container);
          }
        }, 100);
      }
      return;
    case "ctp714": html = renderCtp714(results); break;
    case "ctp515": html = renderCtp515(results); break;
    case "ctp712": html = renderCtp712(results); break;
    case "ctp404": html = renderCtp404(results); break;
    case "ctp591": html = renderCtp591(results); break;
    case "ctp528": html = renderCtp528(results); break;
    case "ctp486": html = renderCtp486(results); break;
    default:       html = `<pre style="font-size:11px;color:var(--text-dim)">${JSON.stringify(results, null, 2)}</pre>`;
  }

  if (imageB64) {
    const isInteractive = ["ctp682", "ctp714", "ctp515", "ctp712"].includes(mod);

    if (isInteractive) {
      html += `<div class="module-image-wrap" style="margin-top:16px">
        <div class="interactive-image-frame">
          <img id="img-${mod}" src="${imageB64}" alt="${mod} plot" />
          <canvas id="canvas-${mod}" class="interactive-overlay"></canvas>
        </div>
        <div class="interactive-toolbar">
          <span id="interactive-status-${mod}" class="interactive-status">${interactiveHint(mod)}</span>
          <button class="btn btn-sm btn-secondary" id="btn-overlay-${mod}">Ridisegna overlay</button>
        </div>
      </div>`;

      setTimeout(() => setupInteractiveImage(mod, results, overlay), 100);
    } else {
      html += `<div class="module-image-wrap" style="margin-top:16px">
        <img src="${imageB64}" alt="${mod} plot" />
      </div>`;
    }
  }

  if (content) content.innerHTML = html;
}

function interactiveStep(mod) {
  return {
    ctp682: "roi_selection",
    ctp714: "gauge_selection",
    ctp515: "visibility_confirmation",
    ctp712: "position_verification",
  }[mod] || "selection";
}

function interactiveHint(mod) {
  return {
    ctp682: "Clic: sposta la ROI inserto piu vicina. Ctrl/Alt+Clic elimina dove supportato.",
    ctp714: "Clic: aggiunge o sposta una ROI gauge. Ctrl/Alt+Clic elimina il gauge vicino.",
    ctp515: "Clic: aggiunge o sposta una ROI low contrast. Ctrl/Alt+Clic elimina la ROI vicina.",
    ctp712: "Clic: ridefinisce il centro phantom e ricalcola le 5 ROI.",
  }[mod] || "Clicca sull'immagine per aggiornare la selezione.";
}

function setInteractiveStatus(mod, message) {
  const el = document.getElementById(`interactive-status-${mod}`);
  if (el) el.textContent = message;
}

function setupInteractiveImage(mod, results, overlay) {
  const img = document.getElementById(`img-${mod}`);
  const canvas = document.getElementById(`canvas-${mod}`);
  const btnOverlay = document.getElementById(`btn-overlay-${mod}`);
  if (!img || !canvas) return;

  state.overlays[mod] = overlay || state.overlays[mod] || null;
  const sync = () => syncInteractiveCanvas(mod);
  img.onload = sync;
  if (img.complete) sync();
  window.addEventListener("resize", sync, { passive: true });
  if (btnOverlay) btnOverlay.addEventListener("click", sync);

  canvas.addEventListener("click", async (e) => {
    const rect = canvas.getBoundingClientRect();
    const normX = (e.clientX - rect.left) / Math.max(rect.width, 1);
    const normY = (e.clientY - rect.top) / Math.max(rect.height, 1);

    try {
      setInteractiveStatus(mod, "Aggiornamento interattivo...");
      const resp = await apiFetch("/api/interactive-step", {
        method: "POST",
        body: JSON.stringify({
          module: mod,
          step: interactiveStep(mod),
          action: e.altKey || e.ctrlKey ? "delete" : "move",
          click_x: Math.max(0, Math.min(1, normX)),
          click_y: Math.max(0, Math.min(1, normY)),
          image_width: canvas.width,
          image_height: canvas.height,
        }),
      });

      const updatedResults = resp.result?.[mod] || results;
      state.results[mod] = updatedResults;
      if (resp.image) state.images[mod] = resp.image;
      if (resp.overlay) state.overlays[mod] = resp.overlay;
      renderModuleTab(mod, updatedResults, state.images[mod], state.overlays[mod]);
      setInteractiveStatus(mod, "Aggiornato");
    } catch (err) {
      console.error(`[${mod}] Interactive step error:`, err);
      setInteractiveStatus(mod, `Errore: ${err.message}`);
    }
  });
}

function syncInteractiveCanvas(mod) {
  const img = document.getElementById(`img-${mod}`);
  const canvas = document.getElementById(`canvas-${mod}`);
  if (!img || !canvas) return;
  canvas.width = img.clientWidth;
  canvas.height = img.clientHeight;
  canvas.style.width = `${img.clientWidth}px`;
  canvas.style.height = `${img.clientHeight}px`;
  drawOverlay(mod);
}

function drawOverlay(mod) {
  const canvas = document.getElementById(`canvas-${mod}`);
  const overlay = state.overlays[mod];
  if (!canvas || !overlay) return;

  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const shape = overlay.image_shape || {};
  const sx = canvas.width / Math.max(shape.width || 1, 1);
  const sy = canvas.height / Math.max(shape.height || 1, 1);

  if (overlay.phantom_center_rc) {
    const [row, col] = overlay.phantom_center_rc;
    drawCross(ctx, col * sx, row * sy, "#ffffff");
  }

  (overlay.rois || []).forEach((roi) => {
    if (!roi.center_rc) return;
    const [row, col] = roi.center_rc;
    const color = roi.visible === false || roi.passed === false ? "#ef4444" : "#22c55e";
    drawCircle(ctx, col * sx, row * sy, (roi.radius_px || 5) * ((sx + sy) / 2), color, roi.name || "");
  });

  (overlay.gauges || []).forEach((g) => {
    const x0 = (g.x0 || 0) * sx;
    const y0 = (g.y0 || 0) * sy;
    const x1 = (g.x1 || 0) * sx;
    const y1 = (g.y1 || 0) * sy;
    drawRect(ctx, x0, y0, x1 - x0, y1 - y0, "#60a5fa", `G${g.roi_id || ""}`);
  });
}

function drawCircle(ctx, x, y, r, color, label) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(x, y, Math.max(3, r), 0, Math.PI * 2);
  ctx.stroke();
  if (label) drawLabel(ctx, label, x + r + 4, y - r - 4, color);
  ctx.restore();
}

function drawCross(ctx, x, y, color) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(x - 8, y); ctx.lineTo(x + 8, y);
  ctx.moveTo(x, y - 8); ctx.lineTo(x, y + 8);
  ctx.stroke();
  ctx.restore();
}

function drawRect(ctx, x, y, w, h, color, label) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.strokeRect(x, y, w, h);
  if (label) drawLabel(ctx, label, x + 4, y - 4, color);
  ctx.restore();
}

function drawLabel(ctx, text, x, y, color) {
  ctx.font = "11px Segoe UI, sans-serif";
  const pad = 3;
  const metrics = ctx.measureText(text);
  ctx.fillStyle = "rgba(10, 15, 26, .82)";
  ctx.fillRect(x - pad, y - 12, metrics.width + pad * 2, 15);
  ctx.fillStyle = color;
  ctx.fillText(text, x, y);
}

function tableWrap(rows) {
  return `<table class="results-table">
    <thead><tr><th>Parametro</th><th>Valore</th><th>Esito</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

function tr(label, value, passed) {
  return `<tr>
    <td>${label}</td>
    <td>${value}</td>
    <td>${passIcon(passed)}</td>
  </tr>`;
}

function renderCtp682(r) {
  let rows = "";
  rows += tr("Slope linearitÃ  HU",    fmt(r.linearity_slope, 4),     null);
  rows += tr("RÂ² linearitÃ ",          fmt(r.linearity_r_squared, 4), r.linearity_passed);
  rows += tr("Spessore medio (mm)",   fmt(r.mean_thickness, 2),      r.thickness_passed);
  rows += tr("Energia effettiva keV", fmt(r.effective_kev, 1),       null);
  rows += tr("Pixel spacing (mm)",    fmt(r.pixel_spacing_mm, 4),    null);

  let insertHtml = "";
  if (r.roi_list?.length) {
    insertHtml = `<h4 style="margin-top:16px;font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:.4px">ROI Inserti</h4>
    <table class="results-table">
      <thead><tr><th>Materiale</th><th>HU misurato</th><th>HU nominale</th><th>Esito</th></tr></thead>
      <tbody>
        ${r.roi_list.map((roi) => `<tr>
          <td>${roi.name}</td>
          <td>${fmt(roi.mean_hu, 1)}</td>
          <td>${fmt(roi.nominal_hu, 1)}</td>
          <td>${passIcon(roi.passed)}</td>
        </tr>`).join("")}
      </tbody>
    </table>`;
  }
  return tableWrap(rows) + insertHtml;
}

function renderCtp714(r) {
  let rows = "";
  rows += tr("MTF 50% (lp/cm)", fmt(r.mtf_50, 2), null);
  rows += tr("MTF 10% (lp/cm)", fmt(r.mtf_10, 2), null);

  let gaugeHtml = "";
  if (r.gauges?.length) {
    gaugeHtml = `<h4 style="margin-top:16px;font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:.4px">Gauge MTF</h4>
    <table class="results-table">
      <thead><tr><th>Gauge</th><th>MTF 50%</th><th>MTF 10%</th></tr></thead>
      <tbody>
        ${r.gauges.map((g) => `<tr>
          <td>${g.gauge_id}</td>
          <td>${fmt(g.mtf_50, 2)}</td>
          <td>${fmt(g.mtf_10, 2)}</td>
        </tr>`).join("")}
      </tbody>
    </table>`;
  }
  return tableWrap(rows) + gaugeHtml;
}

function renderCtp515(r) {
  let rows = "";
  rows += tr("Oggetti visibili", `${r.n_visible ?? "–"} / ${r.n_total ?? "–"}`, null);

  let roiHtml = "";
  if (r.rois?.length) {
    roiHtml = `<h4 style="margin-top:16px;font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:.4px">ROI Low Contrast</h4>
    <table class="results-table">
      <thead><tr><th>ROI</th><th>Contrasto</th><th>CNR</th><th>Visibile</th></tr></thead>
      <tbody>
        ${r.rois.map((roi) => `<tr>
          <td>${roi.name}</td>
          <td>${fmt(roi.contrast, 3)}</td>
          <td>${fmt(roi.cnr, 2)}</td>
          <td>${roi.visible ? '<span class="pass">âœ“</span>' : '<span class="fail">âœ—</span>'}</td>
        </tr>`).join("")}
      </tbody>
    </table>`;
  }
  return tableWrap(rows) + roiHtml;
}

function renderCtp712(r) {
  let rows = "";
  rows += tr("Uniformity Index (HU)",        fmt(r.uniformity_index, 2),        null);
  rows += tr("Integral Non-Uniformity (%)",  fmt(r.integral_non_uniformity, 2), null);
  rows += tr("Dev. media (HU)",              fmt(r.dev_mean, 2),                null);
  rows += tr("Dev. std (HU)",               fmt(r.dev_std, 2),                 null);

  let roiHtml = "";
  if (r.roi_list?.length) {
    roiHtml = `<h4 style="margin-top:16px;font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:.4px">ROI Periferiche</h4>
    <table class="results-table">
      <thead><tr><th>Posizione</th><th>HU medio</th></tr></thead>
      <tbody>
        ${r.roi_list.map((roi) => `<tr>
          <td>${roi.name}</td>
          <td>${fmt(roi.mean_hu, 1)}</td>
        </tr>`).join("")}
      </tbody>
    </table>`;
  }
  return tableWrap(rows) + roiHtml;
}

function renderCtp404(r) {
  let rows = "";
  rows += tr("RÂ² linearitÃ ",              fmt(r.linearity_r2, 4),            r.linearity_passed);
  rows += tr("Slope linearitÃ ",           fmt(r.linearity_slope, 4),         null);
  rows += tr("Pixel spacing misurato",    fmt(r.pixel_spacing_measured, 4),  r.pixel_spacing_passed);
  rows += tr("Errore pixel spacing (%)",  fmt(r.pixel_spacing_error_pct, 2), r.pixel_spacing_passed);

  let insertHtml = "";
  if (r.inserts?.length) {
    insertHtml = `<h4 style="margin-top:16px;font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:.4px">Inserti</h4>
    <table class="results-table">
      <thead><tr><th>Materiale</th><th>HU misurato</th><th>HU nominale</th><th>Esito</th></tr></thead>
      <tbody>
        ${r.inserts.map((ins) => `<tr>
          <td>${ins.name}</td>
          <td>${fmt(ins.mean_hu, 1)}</td>
          <td>${fmt(ins.nominal_hu, 1)}</td>
          <td>${passIcon(ins.passed)}</td>
        </tr>`).join("")}
      </tbody>
    </table>`;
  }
  return tableWrap(rows) + insertHtml;
}

function renderCtp591(r) {
  let rows = "";
  rows += tr("MTF 50% PSF (lp/mm)",       fmt(r.psf_mtf50, 3),             null);
  rows += tr("MTF 10% PSF (lp/mm)",       fmt(r.psf_mtf10, 3),             null);
  rows += tr("Spessore nominale (mm)",     fmt(r.thickness_nominal_mm, 2),  null);
  rows += tr("Spessore misurato (mm)",     fmt(r.thickness_measured_mm, 2), r.thickness_passed);
  rows += tr("Errore spessore (%)",        fmt(r.thickness_delta_pct, 1),   r.thickness_passed);
  return tableWrap(rows);
}

function renderCtp528(r) {
  let rows = "";
  rows += tr("MTF 50% (lp/cm)", fmt(r.mtf_50, 2), null);
  rows += tr("MTF 10% (lp/cm)", fmt(r.mtf_10, 2), null);

  let gaugeHtml = "";
  if (r.gauges?.length) {
    gaugeHtml = `<h4 style="margin-top:16px;font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:.4px">Gauge</h4>
    <table class="results-table">
      <thead><tr><th>Gauge</th><th>MTF 50%</th><th>MTF 10%</th></tr></thead>
      <tbody>
        ${r.gauges.map((g) => `<tr>
          <td>${g.gauge_id}</td>
          <td>${fmt(g.mtf_50, 2)}</td>
          <td>${fmt(g.mtf_10, 2)}</td>
        </tr>`).join("")}
      </tbody>
    </table>`;
  }
  return tableWrap(rows) + gaugeHtml;
}

function renderCtp486(r) {
  let rows = "";
  rows += tr("Uniformity Index (HU)",       fmt(r.uniformity_index, 2),       null);
  rows += tr("Integral Non-Uniformity (%)", fmt(r.integral_non_uniformity, 2), null);
  rows += tr("Dev. media (HU)",             fmt(r.dev_mean, 2),               null);
  rows += tr("Dev. std (HU)",              fmt(r.dev_std, 2),                null);

  let roiHtml = "";
  if (r.roi_list?.length) {
    roiHtml = `<h4 style="margin-top:16px;font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:.4px">ROI</h4>
    <table class="results-table">
      <thead><tr><th>Posizione</th><th>HU medio</th></tr></thead>
      <tbody>
        ${r.roi_list.map((roi) => `<tr>
          <td>${roi.name}</td>
          <td>${fmt(roi.mean_hu, 1)}</td>
        </tr>`).join("")}
      </tbody>
    </table>`;
  }
  return tableWrap(rows) + roiHtml;
}

// â”€â”€â”€ Step 5: Report â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function buildStep5(data) {
  const results = data.results || {};
  const images  = data.images  || {};
  const labels  = moduleLabels();
  const colors  = moduleColors();

  // Summary cards
  const summaryEl = document.getElementById("report-summary");
  summaryEl.innerHTML = "";

  Object.entries(results).forEach(([mod, r]) => {
    if (!r) return;
    const card = document.createElement("div");
    card.className = "summary-card";
    card.style.borderLeftColor = colors[mod] || "var(--accent)";

    const kvRows = buildSummaryKVs(mod, r);
    card.innerHTML = `
      <h4>${labels[mod] || mod}</h4>
      ${kvRows.map(([k, v, cls]) =>
        `<div class="summary-kv">
          <span class="sk">${k}</span>
          <span class="sv ${cls || ""}">${v}</span>
        </div>`
      ).join("")}
    `;
    summaryEl.appendChild(card);
  });

  // Images
  const imagesEl = document.getElementById("report-images");
  imagesEl.innerHTML = "";
  Object.entries(images).forEach(([mod, b64]) => {
    if (!b64) return;
    const card = document.createElement("div");
    card.className = "report-img-card";
    card.innerHTML = `
      <h4>${labels[mod] || mod}</h4>
      <img src="${b64}" alt="${mod}" />
    `;
    imagesEl.appendChild(card);
  });

  // Open report button
  const btnOpen = document.getElementById("btn-open-report");
  if (data.html_report_path) {
    btnOpen.classList.remove("hidden");
    btnOpen.onclick = () => window.electronAPI.openFile(data.html_report_path);
  }

  // New analysis button
  document.getElementById("btn-new-analysis").onclick = () => {
    // Reset state
    state.slices = [];
    state.assignments = {};
    state.results = null;
    state.images = null;
    state.overlays = {};
    state.htmlReportPath = null;
    showStep(1);
  };

  setStatus("Report completato" + (data.db_id ? ` – DB ID: ${data.db_id}` : ""));
}

function buildSummaryKVs(mod, r) {
  const rows = [];
  switch (mod) {
    case "ctp682":
      rows.push(["RÂ² linearitÃ ",    fmt(r.linearity_r_squared, 4), r.linearity_passed === false ? "fail" : r.linearity_passed ? "pass" : ""]);
      rows.push(["Spessore (mm)",   fmt(r.mean_thickness, 2),      r.thickness_passed === false ? "fail" : r.thickness_passed ? "pass" : ""]);
      rows.push(["Eff. keV",        fmt(r.effective_kev, 1),       ""]);
      break;
    case "ctp714":
      rows.push(["MTF 50% (lp/cm)", fmt(r.mtf_50, 2), ""]);
      rows.push(["MTF 10% (lp/cm)", fmt(r.mtf_10, 2), ""]);
      break;
    case "ctp515":
      rows.push(["Visibili",        `${r.n_visible ?? "–"} / ${r.n_total ?? "–"}`, ""]);
      break;
    case "ctp712":
      rows.push(["Uniformity Index", fmt(r.uniformity_index, 2), ""]);
      rows.push(["INU (%)",          fmt(r.integral_non_uniformity, 2), ""]);
      break;
    case "ctp404":
      rows.push(["RÂ² linearitÃ ",         fmt(r.linearity_r2, 4),           r.linearity_passed === false ? "fail" : r.linearity_passed ? "pass" : ""]);
      rows.push(["Pixel spacing err (%)", fmt(r.pixel_spacing_error_pct, 2), r.pixel_spacing_passed === false ? "fail" : r.pixel_spacing_passed ? "pass" : ""]);
      break;
    case "ctp591":
      rows.push(["MTF 50% (lp/mm)",   fmt(r.psf_mtf50, 3), ""]);
      rows.push(["Spessore mis. (mm)", fmt(r.thickness_measured_mm, 2), r.thickness_passed === false ? "fail" : r.thickness_passed ? "pass" : ""]);
      break;
    case "ctp528":
      rows.push(["MTF 50% (lp/cm)", fmt(r.mtf_50, 2), ""]);
      rows.push(["MTF 10% (lp/cm)", fmt(r.mtf_10, 2), ""]);
      break;
    case "ctp486":
      rows.push(["Uniformity Index", fmt(r.uniformity_index, 2), ""]);
      rows.push(["INU (%)",          fmt(r.integral_non_uniformity, 2), ""]);
      break;
    default:
      Object.entries(r).slice(0, 4).forEach(([k, v]) => {
        rows.push([k, typeof v === "number" ? fmt(v, 3) : String(v ?? "–"), ""]);
      });
  }
  return rows;
}

// â”€â”€â”€ Init â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

window.addEventListener("DOMContentLoaded", async () => {
  // Receive config from main process
  window.electronAPI.onAppConfig(({ config, apiPort, dbPort }) => {
    state.config = config || {};
    state.apiPort = apiPort || 8700;

    // Restore last used paths
    if (config.last_input_dir) {
      state.inputDir = config.last_input_dir;
      const lbl = document.getElementById("lbl-input");
      if (lbl) { lbl.textContent = config.last_input_dir; lbl.title = config.last_input_dir; }
    }
    if (config.last_output_dir) {
      state.outputDir = config.last_output_dir;
      const lbl = document.getElementById("lbl-output");
      if (lbl) { lbl.textContent = config.last_output_dir; lbl.title = config.last_output_dir; }
    }
    if (config.last_phantom_model) {
      state.phantomModel = config.last_phantom_model;
      document.querySelectorAll('input[name="phantom"]').forEach((r) => {
        r.checked = r.value === config.last_phantom_model;
      });
      document.getElementById("phantom-badge").textContent = config.last_phantom_model;
    }

    // Enable load button if both dirs are set
    const btnLoad = document.getElementById("btn-load-dicom");
    if (btnLoad) btnLoad.disabled = !(state.inputDir && state.outputDir);
  });

  // Init step 1 interactions
  initStep1();

  // Update phantom badge
  document.getElementById("phantom-badge").textContent = state.phantomModel;

  // Add navigation to toolbar steps
  document.querySelectorAll(".step").forEach((stepEl) => {
    stepEl.style.cursor = "pointer";
    stepEl.addEventListener("click", () => {
      const stepNum = parseInt(stepEl.dataset.step);
      // Only allow navigation to completed steps or current step
      if (stepNum <= state.currentStep) {
        showStep(stepNum);
      }
    });
  });

  // Start API health polling
  waitForApi();
});

