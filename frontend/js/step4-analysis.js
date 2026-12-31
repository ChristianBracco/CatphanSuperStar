/**
 * step4-analysis.js — Step 4: Interactive analysis per module
 *
 * Two-canvas architecture:
 *   - Base canvas: DICOM image (rendered server-side with WL/WW)
 *   - Overlay canvas: interactive ROIs drawn client-side
 *
 * ROI interaction (matching old Tkinter notebook):
 *   - Drag center cross = translate all ROIs
 *   - Drag individual ROI = move it
 *   - Single click on ROI = delete it
 *   - Double-click on empty area = add new ROI (identified by HU)
 *   - Rotation slider = rotate all ROIs around center
 *   - Instant HU readout on mousemove (from backend)
 *   - Zoom keeps focus at center of viewport
 */
"use strict";

const Step4 = {
  activeTab: null,
  _ctp682HuProfile: "autoqa",
  // Per-module interactive state
  _roiState: null,
  // Persistence store: keeps PSF pins, ramp points, resolution lp/cm per module
  _persistedState: {},
  _autoAnalysisTimers: {},

  PRESETS: {
    sensitometry: [
      { label: "CT", wl: 40, ww: 400 },
      { label: "Bone", wl: 400, ww: 1800 },
      { label: "Soft", wl: 40, ww: 80 },
      { label: "Full", wl: 0, ww: 2000 },
    ],
    resolution: [
      { label: "CT", wl: 40, ww: 1500 },
      { label: "Sharp", wl: 0, ww: 800 },
      { label: "Bone", wl: 400, ww: 1800 },
      { label: "Soft", wl: 40, ww: 200 },
    ],
    lowcontrast: [
      { label: "LC", wl: 40, ww: 80 },
      { label: "LC fine", wl: 20, ww: 50 },
      { label: "CT", wl: 40, ww: 400 },
      { label: "Soft", wl: 40, ww: 150 },
    ],
    uniformity: [
      { label: "Unif", wl: 0, ww: 80 },
      { label: "Noise", wl: 0, ww: 40 },
      { label: "CT", wl: 40, ww: 400 },
      { label: "Wide", wl: 0, ww: 200 },
    ],
    slicethickness: [
      { label: "CT", wl: 40, ww: 400 },
      { label: "Bead", wl: 200, ww: 800 },
      { label: "Soft", wl: 40, ww: 150 },
      { label: "Full", wl: 0, ww: 2000 },
    ],
  },

  init() {
    document.getElementById("btn-go-report").addEventListener("click", () => {
      Step5.setup();
      UI.showStep(5);
    });
  },

  async setup() {
    await API.assignSlicesManual(AppState.assignments);
    this.buildTabs();
    const modules = AppState.moduleOrder.filter(m => m in AppState.assignments);
    if (modules.length > 0) this.showModule(modules[0]);
  },

  /**
   * Add ± buttons to all range inputs inside a container.
   * Call after rendering module UI.
   */
  _addPlusMinusButtons(container) {
    if (!container) container = document.getElementById("module-content");
    if (!container) return;
    container.querySelectorAll('input[type="range"]').forEach(slider => {
      // Skip if already has ± buttons (check parent for existing buttons)
      if (slider.dataset.pmAdded) return;
      slider.dataset.pmAdded = "1";

      const step = parseFloat(slider.step) || 1;
      const btnMinus = document.createElement("button");
      btnMinus.className = "btn btn-xs slider-pm";
      btnMinus.textContent = "−";
      btnMinus.style.cssText = "min-width:20px;padding:1px 4px;font-size:12px;line-height:1;";
      btnMinus.addEventListener("click", () => {
        const v = Math.max(parseFloat(slider.min), parseFloat(slider.value) - step);
        slider.value = v;
        slider.dispatchEvent(new Event("input", { bubbles: true }));
      });

      const btnPlus = document.createElement("button");
      btnPlus.className = "btn btn-xs slider-pm";
      btnPlus.textContent = "+";
      btnPlus.style.cssText = "min-width:20px;padding:1px 4px;font-size:12px;line-height:1;";
      btnPlus.addEventListener("click", () => {
        const v = Math.min(parseFloat(slider.max), parseFloat(slider.value) + step);
        slider.value = v;
        slider.dispatchEvent(new Event("input", { bubbles: true }));
      });

      // Insert before and after the slider
      slider.parentNode.insertBefore(btnMinus, slider);
      slider.parentNode.insertBefore(btnPlus, slider.nextSibling);
    });
  },

  buildTabs() {
    const tabBar = document.getElementById("module-tabs");
    tabBar.innerHTML = "";
    const modules = AppState.moduleOrder.filter(m => m in AppState.assignments);
    modules.forEach((mod, i) => {
      const btn = UI.el("button", {
        className: `tab-btn ${i === 0 ? "active" : ""}`,
      });
      btn.innerHTML = `${UI.getModuleLabel(mod)} <span class="tab-status pending"></span>`;
      btn.dataset.module = mod;
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        this.showModule(mod);
      });
      tabBar.appendChild(btn);
    });
  },

  async showModule(mod) {
    // Save current module state before switching
    if (this.activeTab && this._roiState) {
      this._persistedState[this.activeTab] = {
        sliceKey: this._roiState.sliceKey,
        huProfile: this._roiState.huProfile,
        roiGeometry: this.activeTab === "ctp682" ? {
          center: this._roiState.center,
          rois: this._roiState.rois,
          originalRois: this._roiState.originalRois,
        } : null,
        psfPins: this._roiState.psfPins ? [...this._roiState.psfPins] : [],
        rampPoints: this._roiState.rampPoints ? [...this._roiState.rampPoints] : [],
        ramp1Points: this._roiState.ramp1Points ? [...this._roiState.ramp1Points] : [],
        ramp2Points: this._roiState.ramp2Points ? [...this._roiState.ramp2Points] : [],
        fineRampOffsets: this._roiState.fineRampOffsets,
        thicknessRamps: this._roiState.thicknessRamps,
        rampSpacings: this.activeTab === "ctp682" ? [
          document.getElementById("bead-spacing")?.value,
          document.getElementById("bead-spacing-r2")?.value,
        ] : null,
        rotationDeg: this._roiState.rotationDeg || 0,
        mirrorH: this._roiState.mirrorH || false,
        maxVisibleLpCm: this._roiState.maxVisibleLpCm || null,
      };
    }
    this.activeTab = mod;
    this._roiState = null;
    const content = document.getElementById("module-content");
    const type = this._getModuleType(mod);
    const presets = this.PRESETS[type] || this.PRESETS.sensitometry;
    const defaultWl = presets[0].wl;
    const defaultWw = presets[0].ww;

    content.innerHTML = this._buildModuleUI(mod, type, presets);

    // Load base DICOM image (no ROI overlay — ROIs drawn client-side)
    await this._loadBaseImage(AppState.assignments[mod], defaultWl, defaultWw);

    // For modules with ROIs, fetch positions and set up interactive overlay
    const needsRoi = ["ctp682", "ctp404", "ctp712", "ctp486"];
    if (needsRoi.includes(mod)) {
      await this._initInteractiveRois(mod);
    }

    this._bindControls(mod, type, presets);

    // If this module already has results, show them
    if (AppState.results[mod]) {
      const resp = AppState.results[mod];
      const area = document.getElementById("mod-results-area");
      if (area && resp.results) area.innerHTML = this._renderResults(mod, resp.results);
      if (mod === "ctp682") this._updateThicknessSummary(this._thickness682Summary(resp.results));
      // Re-render ramp profile charts
      setTimeout(() => this._renderRampProfileCharts(), 200);
      const btn = document.getElementById("btn-analyze-mod");
      if (btn) { btn.textContent = "✓ Completato"; btn.className = "btn btn-secondary"; }
      const resetBtn = document.getElementById("btn-reset-mod");
      if (resetBtn) resetBtn.style.display = "";
      const passed = this._modulePassedOverall(resp.results);
      this._setTabStatus(mod, passed);
    }

    // Add ± buttons to all sliders
    this._addPlusMinusButtons();
  },

  _scheduleAutoAnalysis(mod, buildKwargs, delayMs = 650) {
    if (!mod || this.activeTab !== mod) return;
    if (mod === "ctp682") this._ctp682AnalysisRequest = null;
    clearTimeout(this._autoAnalysisTimers[mod]);
    this._autoAnalysisTimers[mod] = setTimeout(() => {
      if (this.activeTab !== mod) return;
      const kwargs = typeof buildKwargs === "function" ? buildKwargs() : buildKwargs;
      this._runAnalysis(mod, kwargs || null, { auto: true });
    }, delayMs);
  },

  _buildSensitometryKwargs() {
    const st = this._roiState;
    if (!st) return null;
    const kwargs = {};
    if (st.module === "ctp682") kwargs.hu_profile = st.huProfile;
    if (st.psfPins?.length > 0) kwargs.psf_pins = st.psfPins;
    if (st.rampPoints?.length >= 2) kwargs.ramp_rect = st.rampPoints;
    if (st.ramp1Points?.length >= 2) kwargs.ramp1_rect = st.ramp1Points;
    if (st.ramp2Points?.length >= 2) kwargs.ramp2_rect = st.ramp2Points;
    if (st.module === "ctp682" && st.thicknessRamps === "fine") {
      delete kwargs.ramp_rect;
      delete kwargs.ramp1_rect;
      delete kwargs.ramp2_rect;
      if (st.fineRampOffsets.some(([dr, dc]) => dr || dc)) {
        kwargs.fine_ramp_offsets = st.fineRampOffsets;
      }
    }
    if (st.module === "ctp682" && (kwargs.ramp1_rect || kwargs.ramp2_rect)) {
      kwargs.spacing_z_r1_mm = parseFloat(document.getElementById("bead-spacing")?.value || 1.0);
      kwargs.spacing_z_r2_mm = parseFloat(document.getElementById("bead-spacing-r2")?.value || 0.25);
    }
    if (st.rois?.length > 0 || st.module === "ctp682") {
      kwargs.roi_positions = st.rois.map(r => ({
        name: r.name,
        row: Math.round(r.row),
        col: Math.round(r.col),
        radius_px: r.meas_radius_px || r.radius_px || 4,
      }));
    }
    return Object.keys(kwargs).length > 0 ? kwargs : null;
  },

  _buildSliceThicknessKwargs(roiState) {
    if (!roiState) return null;
    const kwargs = {};
    if (roiState.psfPins?.length > 0) kwargs.psf_pins = roiState.psfPins;
    if (roiState.ramp1Points?.length >= 2) kwargs.ramp1_rect = roiState.ramp1Points;
    if (roiState.ramp2Points?.length >= 2) kwargs.ramp2_rect = roiState.ramp2Points;
    if (roiState.ramp1Points?.length >= 2 || roiState.ramp2Points?.length >= 2) {
      kwargs.spacing_z_r1_mm = parseFloat(document.getElementById("bead-spacing")?.value || 1.0);
      kwargs.spacing_z_r2_mm = parseFloat(document.getElementById("bead-spacing-r2")?.value || 0.25);
      kwargs.bead_threshold = parseInt(document.getElementById("bead-threshold")?.value || 50) / 100.0;
    }
    return Object.keys(kwargs).length > 0 ? kwargs : null;
  },
  _getModuleType(mod) {
    if (mod === "ctp682" || mod === "ctp404") return "sensitometry";
    if (mod === "ctp714" || mod === "ctp528") return "resolution";
    if (mod === "ctp515") return "lowcontrast";
    if (mod === "ctp712" || mod === "ctp486") return "uniformity";
    if (mod === "ctp591") return "slicethickness";
    return "sensitometry";
  },
  _buildRampGuide() {
    const is700 = AppState.phantomModel.includes("700");
    const modelNote = is700
      ? "Catphan 700: R1 a destra, R2 a sinistra."
      : "Catphan 600: R1 a destra, R2 a sinistra.";
    return `
      <div style="margin:8px 0 10px;padding:8px;background:var(--bg-surface);border:1px solid var(--border);border-radius:var(--radius);">
        <div style="font-size:11px;font-weight:700;color:var(--accent-cyan);margin-bottom:6px;">Schema DICOM bead per spessore</div>
        <svg viewBox="0 0 560 205" role="img" aria-label="Schema DICOM delle tracce bead R1 e R2" style="width:100%;max-width:680px;height:auto;display:block;">
          <defs>
            <radialGradient id="ct-soft-bg" cx="50%" cy="50%" r="70%">
              <stop offset="0%" stop-color="#8b8f8f"></stop>
              <stop offset="72%" stop-color="#747878"></stop>
              <stop offset="100%" stop-color="#4d5252"></stop>
            </radialGradient>
            <filter id="soft-dot" x="-60%" y="-60%" width="220%" height="220%">
              <feGaussianBlur stdDeviation="0.55"></feGaussianBlur>
            </filter>
          </defs>
          <rect x="1" y="1" width="558" height="203" rx="6" fill="rgba(15,23,42,.45)" stroke="#334155"></rect>
          <rect x="18" y="26" width="156" height="132" rx="4" fill="url(#ct-soft-bg)" stroke="#64748b"></rect>
          <g opacity=".22" fill="#cbd5e1">
            <circle cx="42" cy="46" r="1"></circle><circle cx="70" cy="38" r="1.2"></circle>
            <circle cx="142" cy="58" r="1"></circle><circle cx="122" cy="136" r="1.1"></circle>
            <circle cx="34" cy="122" r="1"></circle><circle cx="150" cy="105" r="1"></circle>
            <circle cx="96" cy="82" r="1"></circle><circle cx="56" cy="96" r="1.2"></circle>
          </g>
          <line x1="70" y1="34" x2="70" y2="150" stroke="#e2e8f0" stroke-width="1.2" stroke-dasharray="1 3" opacity=".85"></line>
          <line x1="122" y1="34" x2="122" y2="150" stroke="#e2e8f0" stroke-width="1.2" stroke-dasharray="2 6" opacity=".95"></line>
          <g fill="#f8fafc" filter="url(#soft-dot)">
            <circle cx="70" cy="45" r="1.4"></circle>
            <circle cx="70" cy="55" r="1.4"></circle>
            <circle cx="70" cy="65" r="1.4"></circle>
            <circle cx="70" cy="75" r="1.4"></circle>
            <circle cx="70" cy="85" r="1.4"></circle>
            <circle cx="70" cy="95" r="1.4"></circle>
            <circle cx="70" cy="105" r="1.4"></circle>
            <circle cx="70" cy="115" r="1.4"></circle>
            <circle cx="70" cy="125" r="1.4"></circle>
            <circle cx="70" cy="135" r="1.4"></circle>
            <circle cx="122" cy="49" r="2.2"></circle>
            <circle cx="122" cy="71" r="2.2"></circle>
            <circle cx="122" cy="93" r="2.2"></circle>
            <circle cx="122" cy="115" r="2.2"></circle>
            <circle cx="122" cy="137" r="2.2"></circle>
          </g>
          <rect x="54" y="30" width="32" height="124" rx="3" fill="none" stroke="#38bdf8" stroke-width="2"></rect>
          <rect x="108" y="30" width="28" height="124" rx="3" fill="none" stroke="#fb923c" stroke-width="2"></rect>
          <text x="34" y="18" fill="#cbd5e1" font-size="10">Come cercarle nel DICOM</text>
          <text x="42" y="174" fill="#38bdf8" font-size="10" font-weight="700">R2 fine: bead fitti</text>
          <text x="42" y="190" fill="#fb923c" font-size="10" font-weight="700">R1 grossolana: bead radi</text>
          <text x="230" y="36" fill="#fb923c" font-size="13" font-weight="700">Rampa 1</text>
          <text x="230" y="54" fill="#cbd5e1" font-size="11">traccia grossolana</text>
          <text x="230" y="70" fill="#cbd5e1" font-size="11">spacing bead 1.0 mm</text>
          <text x="230" y="103" fill="#38bdf8" font-size="13" font-weight="700">Rampa 2</text>
          <text x="230" y="121" fill="#cbd5e1" font-size="11">traccia fine, piu fitta</text>
          <text x="230" y="137" fill="#cbd5e1" font-size="11">spacing bead 0.25 mm</text>
          <line x1="138" y1="72" x2="218" y2="62" stroke="#fb923c" stroke-width="1.5"></line>
          <line x1="90" y1="105" x2="218" y2="112" stroke="#38bdf8" stroke-width="1.5"></line>
          <text x="230" y="174" fill="#94a3b8" font-size="10">${modelNote}</text>
          <text x="230" y="190" fill="#94a3b8" font-size="10">R1 1.0 mm; R2 0.25 mm.</text>
        </svg>
      </div>`;
  },

  _buildModuleUI(mod, type, presets) {
    const presetBtns = presets.map((p, i) =>
      `<button class="btn btn-xs preset-btn ${i === 0 ? 'active' : ''}"
              data-wl="${p.wl}" data-ww="${p.ww}">${p.label}</button>`
    ).join("");

    const leftPanel = `
      <div class="module-image-panel">
        <div class="canvas-wrap" id="canvas-wrap">
          <canvas id="mod-canvas"></canvas>
          <canvas id="mod-overlay"></canvas>
        </div>
        <div class="hu-readout" id="hu-readout">—</div>
        <div class="canvas-controls">
          <label>WL <input type="range" id="mod-wl" min="-1100" max="1100" value="${presets[0].wl}" />
            <span id="lbl-wl">${presets[0].wl}</span></label>
          <label>WW <input type="range" id="mod-ww" min="1" max="3000" value="${presets[0].ww}" />
            <span id="lbl-ww">${presets[0].ww}</span></label>
          <label>Zoom <input type="range" id="mod-zoom" min="1" max="6" step="0.5" value="1" />
            <span id="lbl-zoom">1×</span></label>
          <div class="preset-btns">${presetBtns}</div>
        </div>
      </div>`;

    let rightPanel = "";
    if (type === "sensitometry") rightPanel = this._buildSensitometryPanel(mod);
    else if (type === "resolution") rightPanel = this._buildResolutionPanel(mod);
    else if (type === "lowcontrast") rightPanel = this._buildLowContrastPanel(mod);
    else if (type === "uniformity") rightPanel = this._buildUniformityPanel(mod);
    else if (type === "slicethickness") rightPanel = this._buildSliceThicknessPanel(mod);

    return `<div class="module-layout">${leftPanel}
      <div class="module-results-panel">
        ${mod === "ctp682" ? `<section class="thickness-summary result-section">
          <div class="thickness-summary-heading">
            <h4>Spessore di strato</h4>
            <div class="thickness-summary-actions">
              <button type="button" class="btn btn-xs btn-secondary" id="btn-move-fine-ramps" aria-pressed="false" disabled>Sposta rampe fini</button>
              <button type="button" class="btn btn-xs btn-secondary" id="btn-auto-thickness">Ripristina automatico</button>
            </div>
          </div>
          <div id="fine-ramp-hint" hidden>Trascina F1 o F2 sul DICOM per correggere la posizione.</div>
          <div id="ctp682-thickness-summary" aria-live="polite">${this._thickness682Summary()}</div>
        </section>` : ""}
        ${rightPanel}
        <div id="mod-results-area">${mod === "ctp404" ? this._renderNominalThickness(mod) : ""}</div>
      </div></div>`;
  },

  _buildSensitometryPanel(mod) {
    const is700 = AppState.phantomModel.includes("700");
    const is600 = AppState.phantomModel.includes("600");
    return `
      <div class="result-section">
        <h4>${UI.getModuleLabel(mod)}</h4>
        ${mod === "ctp682" ? `<label for="ctp682-hu-profile">Riferimento HU</label>
          <select id="ctp682-hu-profile" disabled>
            <option value="autoqa">AutoQA Plus</option>
            <option value="manual">Manuale Catphan 700</option>
          </select>` : ""}
        <div style="display:flex;gap:4px;margin-bottom:8px;flex-wrap:wrap;">
          <button class="btn btn-xs mode-btn active" data-mode="roi">ROI</button>
          ${is700 ? "" : `<button class="btn btn-xs mode-btn" data-mode="distance">Pixel Spacing</button>`}
          ${is600 ? "" : `<button class="btn btn-xs mode-btn" data-mode="ramp1">Rampa 1</button>
          <button class="btn btn-xs mode-btn" data-mode="ramp2">Rampa 2</button>
          <button class="btn btn-xs mode-btn" data-mode="psf">PSF</button>`}
        </div>
        <div id="mode-instructions" class="text-muted" style="font-size:11px;margin-bottom:8px;">
          Drag centro = trasla tutto | Drag ROI = sposta | Click = rimuovi | DblClick = aggiungi
        </div>
        <div style="display:flex;gap:8px;align-items:center;margin-bottom:8px;">
          <label style="font-size:11px;">Rot°
            <input type="range" id="mod-rotation" min="-180" max="180" step="0.5" value="0"
              style="width:120px;vertical-align:middle;" />
            <span id="lbl-rot">0°</span></label>
          <button class="btn btn-xs" id="btn-rot-zero">Rot=0</button>
          <button class="btn btn-xs" id="btn-mirror">Mirror H: OFF</button>
        </div>
        <div id="distance-panel" class="hidden" style="margin-bottom:8px;padding:8px;background:var(--bg-surface);border-radius:var(--radius);">
          <p style="font-size:11px;color:var(--text-muted);margin-bottom:6px;">
            Click 2 punti sull'immagine per misurare la distanza (H o V).
            Nominale: 50mm tra i centri dei pin di riferimento.
          </p>
          <div id="distance-result" style="font-size:12px;font-weight:600;color:var(--accent-blue);"></div>
          <button class="btn btn-xs" id="btn-clear-distance" style="margin-top:4px;">✕ Reset misura</button>
        </div>
        <div id="psf-type-panel" class="hidden" style="margin-bottom:8px;display:flex;gap:8px;align-items:center;">
          <label style="font-size:11px;">Tipo pin:</label>
          <select id="psf-pin-type" style="font-size:11px;padding:2px 6px;">
            <option value="bead_0.28">Bead 0.28mm</option>
            <option value="bead_0.18">Bead 0.18mm</option>
            <option value="wire_0.05">Wire 0.05mm</option>
          </select>
          <button class="btn btn-xs" id="btn-clear-psf" style="color:var(--accent-red);">✕ Reset</button>
          ${mod === "ctp682" ? '<button class="btn btn-xs" id="btn-auto-psf">Proponi pin</button>' : ""}
        </div>
        ${mod === "ctp682" ? '<label><input id="include-water-roi" type="checkbox" disabled> Misura fiala riempita d’acqua</label>' : ""}
        <div id="ramp-status" class="hidden" style="margin-bottom:8px;font-size:11px;color:var(--accent-orange);">
          Click 2 punti per definire il rettangolo rampa.
        </div>
        ${is600 ? "" : this._buildRampGuide()}
        <div id="bead-params-panel" style="margin-bottom:8px;padding:8px;background:var(--bg-surface);border-radius:var(--radius);font-size:11px;${is600 ? 'display:none;' : ''}">
          <div style="display:flex;gap:16px;flex-wrap:wrap;align-items:center;">
            <label>Passo Z R1: <input type="number" id="bead-spacing" value="1.0" min="0.05" max="5" step="0.05" style="width:50px;font-size:11px;text-align:center;" /> mm</label>
            <label>Passo Z R2: <input type="number" id="bead-spacing-r2" value="0.25" min="0.05" max="5" step="0.05" style="width:50px;font-size:11px;text-align:center;" /> mm</label>
            ${mod === "ctp682" ? '<span>Passi Z per le ROI manuali. FWHM al 50% del picco netto.</span>' :
              '<label>Soglia: <input type="range" id="bead-threshold" min="10" max="80" value="50" step="5" style="width:80px;" /><span id="bead-threshold-val" style="margin-left:4px;">50%</span></label>'}
          </div>
        </div>
        <div id="roi-table" style="font-size:11px;max-height:180px;overflow-y:auto;margin-bottom:8px;"></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;">
          <button class="btn btn-xs btn-secondary" id="btn-auto-roi">⟳ Auto ROI</button>
          <button class="btn btn-primary" id="btn-analyze-mod">${is600 ? "Aggiorna ROI" : "Calcola geometria / PSF"}</button>
          <button class="btn btn-xs" id="btn-reset-mod" style="color:var(--accent-red);display:none;">✕ Reset</button>
        </div>
      </div>`;
  },

  _buildResolutionPanel(mod) {
    const maxGauge = (mod === "ctp528") ? 21 : 15;
    const gaugeRows = this._buildGaugeTable(mod);
    return `
      <div class="result-section">
        <h4>${UI.getModuleLabel(mod)}</h4>
        <p class="text-muted" style="font-size:11px;margin-bottom:8px;">
          Osserva le mire. Usa zoom e WL/WW per identificare l'ultima mira risolta.
        </p>
        <div class="gauge-table-wrap" style="max-height:200px;overflow-y:auto;
          margin-bottom:12px;font-size:11px;">${gaugeRows}</div>
        <div style="display:flex;align-items:center;gap:12px;margin:12px 0;
          padding:12px;background:var(--bg-surface);border-radius:var(--radius);">
          <label style="font-size:13px;font-weight:600;">Max lp/cm visibili:</label>
          <input type="number" id="resolution-value" min="0" max="${maxGauge}"
            value="0" style="width:70px;font-size:20px;text-align:center;
            font-family:var(--font-mono);font-weight:700;color:var(--accent-yellow);" />
        </div>
        <button class="btn btn-primary" id="btn-register-resolution">✔ Registra</button>
      </div>`;
  },

  _buildGaugeTable(mod) {
    const gauges = (mod === "ctp528")
      ? [[1,5.0],[2,2.5],[3,1.67],[4,1.25],[5,1.0],[6,0.83],[7,0.71],[8,0.63],
         [9,0.56],[10,0.5],[11,0.45],[12,0.42],[13,0.38],[14,0.36],[15,0.33],
         [16,0.31],[17,0.29],[18,0.28],[19,0.26],[20,0.25],[21,0.24]]
      : [[1,5.0],[2,2.5],[3,1.67],[4,1.25],[5,1.0],[6,0.83],[7,0.71],[8,0.63],
         [9,0.56],[10,0.5],[11,0.45],[12,0.42],[13,0.38],[14,0.36],[15,0.33]];
    let html = `<table class="result-table" style="font-size:11px;">
      <thead><tr><th>lp/cm</th><th>Gap (mm)</th></tr></thead><tbody>`;
    for (const [lp, gap] of gauges) {
      html += `<tr data-lp="${lp}"><td style="font-weight:600;color:var(--accent-blue);">${lp}</td>
        <td style="font-family:var(--font-mono);">${gap.toFixed(3)}</td></tr>`;
    }
    html += `</tbody></table>`;
    return html;
  },

  _buildLowContrastPanel(mod) {
    return `
      <div class="result-section">
        <h4>${UI.getModuleLabel(mod)}</h4>
        <p class="text-muted" style="font-size:11px;margin-bottom:8px;">
          Target a basso contrasto. Usa WL/WW stretto per visualizzare i target.
        </p>
        <div style="display:flex;flex-direction:column;gap:8px;margin-bottom:12px;">
          <div style="display:flex;gap:8px;align-items:center;">
            <label style="font-size:11px;">Rot°
              <input type="range" id="mod-rotation" min="-180" max="180" step="0.5" value="0"
                style="width:120px;vertical-align:middle;" />
              <span id="lbl-rot">0°</span></label>
            <button class="btn btn-xs" id="btn-rot-zero-lc">Rot=0</button>
            <button class="btn btn-xs" id="btn-mirror-lc">Mirror: OFF</button>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <label style="font-size:11px;">BG inner (mm):
              <input type="range" id="mod-bg-inner" min="40" max="72" step="1" value="62"
                style="width:100px;vertical-align:middle;" />
              <span id="lbl-bg-inner">62</span></label>
            <label style="font-size:11px;">BG outer (mm):
              <input type="range" id="mod-bg-outer" min="50" max="80" step="1" value="72"
                style="width:100px;vertical-align:middle;" />
              <span id="lbl-bg-outer">72</span></label>
          </div>
        </div>
        <div style="display:flex;gap:8px;margin-bottom:12px;">
          <button class="btn btn-primary" id="btn-analyze-mod">⚡ Analizza</button>
          <button class="btn btn-xs" id="btn-reset-mod" style="color:var(--accent-red);display:none;">✕ Reset</button>
        </div>
      </div>`;
  },

  _buildUniformityPanel(mod) {
    return `
      <div class="result-section">
        <h4>${UI.getModuleLabel(mod)}</h4>
        <p class="text-muted" style="font-size:11px;margin-bottom:8px;">
          5 ROI: centro + 4 periferiche. Drag centro per spostare. Regola raggio/distanza.
        </p>
        <div style="display:flex;flex-direction:column;gap:8px;margin-bottom:12px;">
          <label style="font-size:11px;display:flex;align-items:center;gap:4px;">
            Raggio ROI (mm):
            <input type="range" id="mod-roi-radius" min="3" max="20" step="0.5" value="10"
              style="width:100px;" />
            <span id="lbl-roi-r">10</span> mm
          </label>
          <label style="font-size:11px;display:flex;align-items:center;gap:4px;">
            Distanza (mm):
            <input type="range" id="mod-roi-dist" min="20" max="80" step="1" value="80"
              style="width:100px;" />
            <span id="lbl-roi-d">80</span> mm
          </label>
        </div>
        <div id="roi-table" style="font-size:11px;margin-bottom:8px;"></div>
        <div style="display:flex;gap:8px;margin-bottom:12px;">
          <button class="btn btn-xs btn-secondary" id="btn-auto-center">⟳ Auto centro</button>
          <button class="btn btn-primary" id="btn-analyze-mod">⚡ Analizza</button>
          <button class="btn btn-xs" id="btn-reset-mod" style="color:var(--accent-red);display:none;">✕ Reset</button>
        </div>
      </div>`;
  },

  _buildSliceThicknessPanel(mod) {
    return `
      <div class="result-section">
        <h4>CTP591 — PSF/MTF + Slice Thickness</h4>
        <div style="display:flex;gap:4px;margin-bottom:8px;flex-wrap:wrap;">
          <button class="btn btn-xs mode-btn active" data-mode="psf">✦ PSF Pin</button>
          <button class="btn btn-xs mode-btn" data-mode="ramp1">▬ Rampa 1 (1.0 mm)</button>
          <button class="btn btn-xs mode-btn" data-mode="ramp2">▬ Rampa 2 (0.25 mm)</button>
        </div>
        <div id="mode-instructions" class="text-muted" style="font-size:11px;margin-bottom:8px;">
          Click sull'immagine per posizionare i bead pin.
        </div>
        <div id="psf-type-panel" style="margin-bottom:8px;display:flex;gap:8px;align-items:center;">
          <label style="font-size:11px;">Tipo pin:</label>
          <select id="psf-pin-type" style="font-size:11px;padding:2px 6px;">
            <option value="bead_0.28">Bead 0.28mm</option>
            <option value="bead_0.18">Bead 0.18mm</option>
            <option value="wire_0.05">Wire 0.05mm</option>
          </select>
          <button class="btn btn-xs" id="btn-clear-psf" style="color:var(--accent-red);">✕ Reset pin</button>
        </div>
        <div style="margin-bottom:8px;padding:8px;background:var(--bg-surface);border-radius:var(--radius);font-size:11px;">
          <label style="display:flex;align-items:center;gap:8px;">
            Spaziatura bead R1 (mm):
            <input type="number" id="bead-spacing" value="${AppState.phantomModel.includes('700') ? '1.0' : '1.0'}" min="0.1" max="5" step="0.1"
              style="width:60px;font-size:11px;text-align:center;" />
          </label>
          <label style="display:flex;align-items:center;gap:8px;margin-top:4px;">
            Spaziatura bead R2 (mm):
            <input type="number" id="bead-spacing-r2" value="${AppState.phantomModel.includes('700') ? '0.25' : '0.25'}" min="0.1" max="5" step="0.05"
              style="width:60px;font-size:11px;text-align:center;" />
          </label>
          <label style="display:flex;align-items:center;gap:8px;margin-top:6px;">
            Soglia FWHM (%):
            <input type="range" id="bead-threshold" min="10" max="80" value="50" step="5"
              style="width:100px;" />
            <span id="bead-threshold-val" style="font-size:11px;min-width:30px;">50%</span>
          </label>
          <span class="text-muted" style="font-size:10px;margin-top:4px;display:block;">
            ${AppState.phantomModel.includes('700') ? 'Catphan 700: R1=1.0mm (8 bead), R2=0.25mm (23 bead)' : 'Catphan 600: R1 coarse=1.0mm (0.28mm bead), R2 fine=0.25mm (0.18mm bead)'}
          </span>
        </div>
        ${this._buildRampGuide()}
        <div id="placed-items" style="font-size:11px;margin-bottom:8px;color:var(--text-secondary);"></div>
        <div style="display:flex;gap:8px;margin-bottom:12px;">
          <button class="btn btn-primary" id="btn-analyze-mod">⚡ Analizza</button>
          <button class="btn btn-xs" id="btn-reset-mod" style="color:var(--accent-red);display:none;">✕ Reset</button>
        </div>
      </div>`;
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // INTERACTIVE ROI SYSTEM
  // ═══════════════════════════════════════════════════════════════════════════

  async _initInteractiveRois(mod, restoreGeometry = true) {
    try {
      const profile = mod === "ctp682" ? this._ctp682HuProfile : null;
      const data = await API.getRoiPositions(mod, profile);
      if (this.activeTab !== mod) return;
      const nomRot = data.nominal_rotation_deg || 0;
      const saved = this._persistedState[mod];
      const persisted = mod === "ctp682" && saved?.sliceKey !== data.slice_key ? null : saved;
      const current = data.slice_key && this._roiState?.sliceKey === data.slice_key ? this._roiState : null;
      const geometry = restoreGeometry ? persisted?.roiGeometry : null;
      this._roiState = {
        module: mod,
        huProfile: data.hu_profile || profile,
        sliceKey: data.slice_key,
        waterRoi: data.water_roi,
        psfSuggestions: data.psf_suggestions || [],
        psfHalfPx: data.psf_half_px,
        center: geometry ? [...geometry.center] : data.center_rc,
        phantomRadiusPx: data.phantom_radius_px,
        pixelSpacing: data.pixel_spacing_mm,
        imageShape: data.image_shape,
        rois: (geometry?.rois || data.rois).map(r => ({ ...r })),
        // Store original ROI positions for rotation recalculation
        originalRois: (geometry?.originalRois || data.rois).map(r => ({ ...r })),
        rotationDeg: nomRot,  // Start at calibrated rotation
        nominalRotationDeg: nomRot,
        mirrorH: false,
        dragging: null,  // null | "center" | index
        dragOffset: [0, 0],
        mode: "roi",  // "roi" | "ramp1" | "ramp2" | "psf" | "distance"
        psfPins: mod === "ctp682"
          ? (current?.psfPins || persisted?.psfPins || data.psf_suggestions || []).map(pin => ({ ...pin, rc: [...pin.rc] }))
          : [],
        rampPoints: [],
        ramp1Points: [],
        ramp2Points: [],
        fineRamps: data.fine_ramps || [],
        fineRampOffsets: (current?.fineRampOffsets || persisted?.fineRampOffsets || [[0, 0], [0, 0]])
          .map(offset => [...offset]),
        thicknessRamps: current?.thicknessRamps || persisted?.thicknessRamps || "fine",
        distancePoints: [],  // for pixel spacing measurement
      };
      // Restore persisted state if available
      if (persisted) {
        if (mod !== "ctp682" && persisted.psfPins && persisted.psfPins.length > 0) {
          this._roiState.psfPins = [...persisted.psfPins];
        }
        if (persisted.rampSpacings) {
          ["bead-spacing", "bead-spacing-r2"].forEach((id, index) => {
            const input = document.getElementById(id);
            if (input && persisted.rampSpacings[index]) input.value = persisted.rampSpacings[index];
          });
        }
        if (persisted.rotationDeg !== undefined && (mod !== "ctp682" || geometry)) {
          this._roiState.rotationDeg = persisted.rotationDeg;
        }
        if (persisted.mirrorH && (mod !== "ctp682" || geometry)) {
          this._roiState.mirrorH = persisted.mirrorH;
        }
      }
      const rampSource = current || persisted;
      if (rampSource) {
        for (const key of ["rampPoints", "ramp1Points", "ramp2Points"]) {
          this._roiState[key] = (rampSource[key] || []).map(point => [...point]);
        }
      }
      this._updateFineRampControls();
      const waterControl = document.getElementById("include-water-roi");
      const profileControl = document.getElementById("ctp682-hu-profile");
      if (profileControl) {
        profileControl.value = this._roiState.huProfile;
        profileControl.disabled = false;
      }
      if (waterControl) {
        waterControl.disabled = !data.water_roi;
        waterControl.checked = !!data.water_roi
          && (geometry?.rois || current?.rois || []).some(roi => roi.name === "Water");
        if (waterControl.checked && !geometry) {
          this._roiState.rois.push({ ...data.water_roi });
          this._roiState.originalRois.push({ ...data.water_roi });
        }
      }
      // Set rotation slider to the calibrated rotation
      const rotSlider = document.getElementById("mod-rotation");
      if (rotSlider) {
        const rot = this._roiState.rotationDeg || nomRot;
        rotSlider.value = rot;
        const lbl = document.getElementById("lbl-rot");
        if (lbl) lbl.textContent = `${rot.toFixed(1)}°`;
      }
      this._drawOverlay();
      this._updateRoiTable();
      this._updatePlacedItems();
      if (mod === "ctp682" && geometry && persisted.huProfile !== this._roiState.huProfile) {
        await this._remeasureAllHU();
      }
      // If persisted ramp points exist, fetch live profiles
      if ((this._roiState.ramp1Points?.length >= 2) || (this._roiState.ramp2Points?.length >= 2)) {
        setTimeout(() => this._fetchAndRenderRampProfiles(this._roiState), 300);
      }
    } catch (e) {
      console.warn("Failed to load ROI positions:", e);
    }
  },

  _drawOverlay() {
    const overlay = document.getElementById("mod-overlay");
    const base = document.getElementById("mod-canvas");
    if (!overlay || !base || !this._roiState) return;

    // If this is a slice thickness module (no rois array), delegate to its own overlay function
    const st = this._roiState;
    if (!st.rois && (st.ramp1Points !== undefined || st.ramp2Points !== undefined)) {
      this._drawSliceThicknessOverlay(st);
      return;
    }

    // Match overlay internal pixel dimensions to base canvas
    overlay.width = base.width;
    overlay.height = base.height;
    // Also match CSS display dimensions explicitly
    const baseRect = base.getBoundingClientRect();
    overlay.style.width = `${baseRect.width}px`;
    overlay.style.height = `${baseRect.height}px`;

    const ctx = overlay.getContext("2d");
    ctx.clearRect(0, 0, overlay.width, overlay.height);

    // Draw phantom outline (dashed circle)
    if (st.phantomRadiusPx > 0) {
      const [cr, cc] = st.center;
      ctx.beginPath();
      ctx.arc(cc, cr, st.phantomRadiusPx, 0, 2 * Math.PI);
      ctx.strokeStyle = "rgba(34, 211, 238, 0.4)";
      ctx.lineWidth = 1.5;
      ctx.setLineDash([6, 4]);
      ctx.stroke();
      ctx.setLineDash([]);

      // Center cross
      ctx.strokeStyle = "#22d3ee";
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.moveTo(cc - 10, cr); ctx.lineTo(cc + 10, cr);
      ctx.moveTo(cc, cr - 10); ctx.lineTo(cc, cr + 10);
      ctx.stroke();
    }

    // Draw ROIs — clean medical imaging style with text outline for contrast
    if (!st.rois) return;  // Guard: slice thickness module has no rois array
    for (const roi of st.rois) {
      const { row, col, radius_px, name, mean_hu, passed, nominal_hu } = roi;
      const rpx = radius_px || 10;

      // Color palette: green=pass, red=fail, blue=unknown
      let color = "#22c55e";
      if (passed === false) { color = "#ef4444"; }
      else if (passed === undefined || passed === null) { color = "#60a5fa"; }

      // Circle stroke — crisp, no antialiasing tricks
      ctx.beginPath();
      ctx.arc(col, row, rpx, 0, 2 * Math.PI);
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.stroke();

      // Helper: draw text with dark outline for readability on any background
      const _strokeText = (text, x, y, font, align, baseline) => {
        ctx.save();
        ctx.font = font;
        ctx.textAlign = align;
        ctx.textBaseline = baseline;
        // Dark outline (2px stroke)
        ctx.strokeStyle = "#000";
        ctx.lineWidth = 3;
        ctx.lineJoin = "round";
        ctx.strokeText(text, x, y);
        // Colored fill
        ctx.fillStyle = color;
        ctx.fillText(text, x, y);
        ctx.restore();
      };

      // Label: name above ROI
      if (name) {
        _strokeText(name, col, row - rpx - 4, "bold 10px sans-serif", "center", "bottom");
      }

      // HU value below ROI
      if (mean_hu !== undefined) {
        const delta = nominal_hu !== undefined ? mean_hu - nominal_hu : null;
        const huLabel = st.module === "ctp682"
          ? `${mean_hu.toFixed(1)} HU  Δ ${UI.fmtHuRangeDelta(roi)}`
          : delta !== null
            ? `${mean_hu.toFixed(0)} HU  Δ${delta >= 0 ? "+" : ""}${delta.toFixed(0)}`
            : `${mean_hu.toFixed(0)} HU`;
        _strokeText(huLabel, col, row + rpx + 4, "bold 9px monospace", "center", "top");
      }
    }

    // Draw PSF pins — small precise crosshair markers
    const _psfColors = { "bead_0.28": "#e879f9", "wire_0.05": st.module === "ctp682" ? "#facc15" : "#fb923c", "bead_0.18": "#38bdf8" };
    const _psfLabels = { "bead_0.28": "B.28", "wire_0.05": "W.05", "bead_0.18": "B.18" };
    for (const pin of st.psfPins) {
      const [r, c] = pin.rc;
      const ptype = pin.type || "bead_0.28";
      const color = _psfColors[ptype] || "#e879f9";
      if (st.psfHalfPx) {
        const half = st.psfHalfPx;
        const drawSquare = (stroke, width) => {
          ctx.beginPath();
          ctx.rect(c - half, r - half, 2 * half, 2 * half);
          ctx.moveTo(c - half, r - half); ctx.lineTo(c + half, r + half);
          ctx.moveTo(c - half, r + half); ctx.lineTo(c + half, r - half);
          ctx.strokeStyle = stroke;
          ctx.lineWidth = width;
          ctx.stroke();
        };
        drawSquare("#000", 2.5);
        drawSquare(color, 1);
        ctx.save();
        ctx.font = "bold 9px sans-serif";
        ctx.strokeStyle = "#000";
        ctx.fillStyle = color;
        ctx.lineWidth = 2.5;
        ctx.strokeText(_psfLabels[ptype], c + half + 3, r);
        ctx.fillText(_psfLabels[ptype], c + half + 3, r);
        ctx.restore();
        continue;
      }
      // Small circle
      ctx.beginPath(); ctx.arc(c, r, 3.5, 0, 2 * Math.PI);
      ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.stroke();
      ctx.beginPath(); ctx.arc(c, r, 3.5, 0, 2 * Math.PI);
      ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.stroke();
      // Small cross
      ctx.beginPath();
      ctx.moveTo(c - 5, r); ctx.lineTo(c + 5, r);
      ctx.moveTo(c, r - 5); ctx.lineTo(c, r + 5);
      ctx.strokeStyle = "#000"; ctx.lineWidth = 1.5; ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(c - 5, r); ctx.lineTo(c + 5, r);
      ctx.moveTo(c, r - 5); ctx.lineTo(c, r + 5);
      ctx.strokeStyle = color; ctx.lineWidth = 0.8; ctx.stroke();
      // Label — small, to the right
      ctx.save();
      ctx.font = "600 7px sans-serif";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.lineJoin = "round";
      ctx.strokeText(_psfLabels[ptype] || "", c + 7, r);
      ctx.fillStyle = color;
      ctx.fillText(_psfLabels[ptype] || "", c + 7, r);
      ctx.restore();
    }

    // Draw ramp rectangles (ramp1 + ramp2 for bead ramps, or single rampPoints for wire)
    const _drawRampRect = (pts, color, label) => {
      if (!pts || pts.length === 0) return;
      if (pts.length === 1) {
        const [r, c] = pts[0];
        ctx.beginPath(); ctx.arc(c, r, 4, 0, 2*Math.PI);
        ctx.fillStyle = color; ctx.fill();
      } else if (pts.length >= 2) {
        const [r0, c0] = pts[0]; const [r1, c1] = pts[1];
        const x = Math.min(c0,c1), y = Math.min(r0,r1), w = Math.abs(c1-c0), h = Math.abs(r1-r0);
        ctx.strokeStyle = "#000"; ctx.lineWidth = 3; ctx.setLineDash([]); ctx.strokeRect(x,y,w,h);
        ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.setLineDash([5,3]); ctx.strokeRect(x,y,w,h);
        ctx.setLineDash([]);
        if (label) { ctx.save(); ctx.font="bold 9px sans-serif"; ctx.textAlign="center"; ctx.strokeStyle="#000"; ctx.lineWidth=2; ctx.lineJoin="round"; ctx.strokeText(label,x+w/2,y-3); ctx.fillStyle=color; ctx.fillText(label,x+w/2,y-3); ctx.restore(); }
      }
    };
    const showManual = st.module !== "ctp682" || st.thicknessRamps === "manual"
      || ["ramp", "ramp1", "ramp2"].includes(st.mode);
    if (showManual) {
      _drawRampRect(st.rampPoints, "#a3e635", "");
      _drawRampRect(st.ramp1Points, "#fb923c", "R1");
      _drawRampRect(st.ramp2Points, "#22d3ee", "R2");
    } else {
      this._drawFineRamps(ctx, st);
    }

    // Draw distance measurement line
    if (st.distancePoints && st.distancePoints.length >= 1) {
      const [r0, c0] = st.distancePoints[0];
      ctx.fillStyle = "#fbbf24";
      ctx.beginPath();
      ctx.arc(c0, r0, 4, 0, 2 * Math.PI);
      ctx.fill();
      if (st.distancePoints.length >= 2) {
        const [r1, c1] = st.distancePoints[1];
        ctx.beginPath();
        ctx.arc(c1, r1, 4, 0, 2 * Math.PI);
        ctx.fill();
        // Line between points
        ctx.beginPath();
        ctx.moveTo(c0, r0);
        ctx.lineTo(c1, r1);
        ctx.strokeStyle = "#fbbf24";
        ctx.lineWidth = 2;
        ctx.setLineDash([3, 3]);
        ctx.stroke();
        ctx.setLineDash([]);
        // Distance label at midpoint
        const midC = (c0 + c1) / 2;
        const midR = (r0 + r1) / 2;
        const distPx = Math.hypot(c1 - c0, r1 - r0);
        const distMm = distPx * (st.pixelSpacing || 1);
        ctx.font = "bold 10px monospace";
        ctx.textAlign = "center";
        ctx.textBaseline = "bottom";
        ctx.shadowColor = "black";
        ctx.shadowBlur = 3;
        ctx.fillStyle = "#fbbf24";
        ctx.fillText(`${distMm.toFixed(2)} mm`, midC, midR - 6);
        ctx.shadowBlur = 0;
      }
    }
  },

  _updateRoiTable() {
    const el = document.getElementById("roi-table");
    if (!el || !this._roiState) return;
    const st = this._roiState;
    const waterControl = document.getElementById("include-water-roi");
    if (waterControl) waterControl.checked = st.rois.some(roi => roi.name === "Water");
    if (st.rois.length === 0) { el.innerHTML = ""; return; }

    let html = `<table style="width:100%;border-collapse:collapse;font-size:10px;">
      <tr style="color:var(--text-muted);"><th>Nome</th><th>HU</th><th>Nom</th>
      ${st.module === "ctp682" ? "<th>Δ dal range</th><th>Range HU</th>" : "<th>Δ</th>"}<th>Esito</th></tr>`;
    for (const roi of st.rois) {
      const delta = (roi.nominal_hu !== undefined && roi.mean_hu !== undefined)
        ? roi.mean_hu - roi.nominal_hu : null;
      const passColor = roi.passed === true ? "var(--accent-green)"
        : roi.passed === false ? "var(--accent-red)" : "var(--text-muted)";
      const passIcon = roi.passed === true ? "✓" : roi.passed === false ? "✗" : "—";
      html += `<tr>
        <td style="color:${passColor};font-weight:600;">${roi.name}</td>
        <td style="font-family:var(--font-mono);">${roi.mean_hu !== undefined ? roi.mean_hu.toFixed(st.module === "ctp682" ? 1 : 0) : "—"}</td>
        <td style="color:var(--text-muted);font-family:var(--font-mono);">${roi.nominal_hu !== undefined ? roi.nominal_hu.toFixed(0) : "—"}</td>
        <td style="font-family:var(--font-mono);color:${passColor};">${st.module === "ctp682"
          ? UI.fmtHuRangeDelta(roi) : delta !== null ? (delta >= 0 ? "+" : "") + delta.toFixed(0) : "—"}</td>
        ${st.module === "ctp682" ? `<td>[${roi.hu_min}, ${roi.hu_max}]</td>` : ""}
        <td style="color:${passColor};font-weight:700;">${st.module === "ctp682" ? UI.huRangeStatus(roi.passed) : passIcon}</td>
      </tr>`;
    }
    html += `</table>`;
    el.innerHTML = html;
  },

  _drawFineRamps(ctx, st) {
    ctx.save();
    st.fineRamps.forEach((ramp, index) => {
      const { center_rc: [row, col], axis_rc: [ar, ac],
        half_length_px: length, half_width_px: width } = ramp;
      const [dr, dc] = st.fineRampOffsets[index];
      const corners = [[-length, -width], [length, -width], [length, width], [-length, width]];
      ctx.beginPath();
      corners.forEach(([along, across], corner) => {
        const x = col + dc + along * ac + across * ar;
        const y = row + dr + along * ar - across * ac;
        if (corner === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.closePath();
      ctx.strokeStyle = "#000";
      ctx.lineWidth = 3;
      ctx.stroke();
      ctx.strokeStyle = index === 0 ? "#facc15" : "#38bdf8";
      ctx.lineWidth = 1.5;
      ctx.stroke();
      ctx.font = "bold 11px sans-serif";
      ctx.lineWidth = 3;
      ctx.strokeStyle = "#000";
      const x = col + dc - length * ac + 5;
      const y = row + dr - length * ar - 4;
      ctx.strokeText(`F${index + 1}`, x, y);
      ctx.fillStyle = index === 0 ? "#facc15" : "#38bdf8";
      ctx.fillText(`F${index + 1}`, x, y);
    });
    ctx.restore();
  },

  _updateFineRampControls() {
    const button = document.getElementById("btn-move-fine-ramps");
    if (!button) return;
    const st = this._roiState;
    const active = st?.mode === "fineRamps";
    button.disabled = !st?.fineRamps.length;
    button.setAttribute("aria-pressed", String(active));
    button.classList.toggle("btn-primary", active);
    button.classList.toggle("btn-secondary", !active);
    document.getElementById("fine-ramp-hint").hidden = !active;
    document.getElementById("mod-overlay").classList.toggle("fine-ramp-edit", active);
  },

  _bindFineRampDrag(overlay) {
    overlay.addEventListener("pointerdown", event => {
      const st = this._roiState;
      if (st?.mode !== "fineRamps" || event.button !== 0 || !event.isPrimary) return;
      const [row, col] = this._eventToPixel(event);
      const index = st.fineRamps.findIndex((ramp, i) => {
        const [r, c] = ramp.center_rc;
        const [ar, ac] = ramp.axis_rc;
        const dr = row - r - st.fineRampOffsets[i][0];
        const dc = col - c - st.fineRampOffsets[i][1];
        return Math.abs(dr * ar + dc * ac) <= ramp.half_length_px + 4
          && Math.abs(dc * ar - dr * ac) <= ramp.half_width_px + 4;
      });
      if (index < 0) return;
      st.fineRampDrag = { index, pointerId: event.pointerId, row, col, start: st.fineRampOffsets[index] };
      overlay.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    overlay.addEventListener("pointermove", event => {
      const st = this._roiState;
      const drag = st?.fineRampDrag;
      if (!drag || drag.pointerId !== event.pointerId) return;
      const [row, col] = this._eventToPixel(event);
      const ramp = st.fineRamps[drag.index];
      const [ar, ac] = ramp.axis_rc.map(Math.abs);
      const length = ramp.half_length_px;
      const width = ramp.half_width_px;
      const extents = [ar * length + ac * width, ac * length + ar * width];
      st.fineRampOffsets[drag.index] = [row - drag.row, col - drag.col].map((delta, axis) => {
        const center = ramp.center_rc[axis];
        const limit = extents[axis];
        const lower = Math.ceil(limit - center);
        const upper = Math.floor(st.imageShape[axis] - 1 - limit - center);
        return Math.max(lower, Math.min(upper, drag.start[axis] + delta));
      });
      this._drawOverlay();
    });
    const finish = event => {
      const st = this._roiState;
      const drag = st?.fineRampDrag;
      if (!drag || drag.pointerId !== event.pointerId) return;
      st.fineRampDrag = null;
      if (event.type !== "pointerup") {
        st.fineRampOffsets[drag.index] = drag.start;
        this._drawOverlay();
      } else if (st.fineRampOffsets[drag.index].some((value, i) => value !== drag.start[i])) {
        this._runAnalysis(st.module, this._buildSensitometryKwargs());
      }
    };
    overlay.addEventListener("pointerup", finish);
    overlay.addEventListener("lostpointercapture", finish);
  },

  _roiAtPoint(col, row) {
    if (!this._roiState) return -1;
    for (let i = 0; i < this._roiState.rois.length; i++) {
      const roi = this._roiState.rois[i];
      const d = Math.hypot(col - roi.col, row - roi.row);
      if (d <= (roi.radius_px || 7) + 4) return i;
    }
    return -1;
  },

  _isCenterHit(col, row) {
    if (!this._roiState || !this._roiState.center) return false;
    const [cr, cc] = this._roiState.center;
    return Math.hypot(col - cc, row - cr) <= 15;
  },

  _rotateAllRois(newDeg) {
    const st = this._roiState;
    if (!st || !st.originalRois) return;

    // Compute rotation delta from the ORIGINAL positions (not incremental)
    // Original positions were computed at nominalRotationDeg
    const deltaRad = ((newDeg - st.nominalRotationDeg) * Math.PI) / 180;
    const [cr, cc] = st.center;

    for (let i = 0; i < st.rois.length && i < st.originalRois.length; i++) {
      const orig = st.module === "ctp682"
        ? st.originalRois.find(roi => roi.name === st.rois[i].name)
        : st.originalRois[i];
      if (!orig) continue;
      const dr = orig.row - cr;
      const dc = orig.col - cc;
      const newDr = dr * Math.cos(deltaRad) - dc * Math.sin(deltaRad);
      const newDc = dr * Math.sin(deltaRad) + dc * Math.cos(deltaRad);
      st.rois[i].row = Math.round(cr + newDr);
      st.rois[i].col = Math.round(cc + newDc);
    }
    st.rotationDeg = newDeg;
    // Re-measure HU for all ROIs
    this._remeasureAllHU();
    this._drawOverlay();
    this._updateRoiTable();
    this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
  },

  async _remeasureAllHU() {
    const st = this._roiState;
    if (!st || !st.rois) return;
    const profile = st.huProfile;
    // Batch HU measurement — use circular ROI for each ROI position
    const promises = st.rois.map(roi => {
      const rpx = roi.meas_radius_px || roi.radius_px || 4;
      const material = st.module === "ctp682" ? roi.name : null;
      return API.measureRoi(st.module, Math.round(roi.row), Math.round(roi.col), rpx, material, profile)
        .then(resp => ({ roi, resp }))
        .catch(error => {
          if (material) throw error;
          return null;
        });
    });
    let responses;
    try {
      responses = await Promise.all(promises);
    } catch (error) {
      UI.setStatus(`Misura ROI non riuscita. ${error.message}`);
      return false;
    }
    if (this._roiState !== st || st.huProfile !== profile) return false;
    for (const entry of responses) {
      if (!entry) continue;
      const { roi, resp } = entry;
      roi.mean_hu = resp.mean_hu;
      if (st.module === "ctp682") {
        const { nominal_hu, hu_min, hu_max, delta_to_range_hu, passed } = resp;
        Object.assign(roi, { nominal_hu, hu_min, hu_max, delta_to_range_hu, passed });
      }
    }

    // Re-assign material names based on measured HU (greedy, most distinctive first)
    if (st.module !== "ctp682") this._reassignMaterialNames();

    this._drawOverlay();
    this._updateRoiTable();
    return true;
  },

  _reassignMaterialNames() {
    const st = this._roiState;
    if (!st || !st.rois.length) return;

    // Only reassign if we have nominal HU info (sensitometry modules)
    const hasNominals = st.rois.some(r => r.nominal_hu !== undefined);
    if (!hasNominals) return;

    // Collect all known materials with their nominal HU
    const materials = [];
    const seen = new Set();
    for (const roi of st.rois) {
      if (roi.nominal_hu !== undefined && !seen.has(roi.name)) {
        seen.add(roi.name);
        materials.push({
          name: roi.name,
          nominal_hu: roi.nominal_hu,
          tolerance: roi.tolerance || 40,
          hu_min: roi.hu_min,
          hu_max: roi.hu_max,
        });
      }
    }
    if (materials.length === 0) return;

    // Sort materials by distinctiveness (most extreme HU first)
    materials.sort((a, b) => Math.abs(b.nominal_hu) - Math.abs(a.nominal_hu));

    // Greedy assignment: for each material, find the ROI with closest HU
    const usedRois = new Set();
    const assignments = new Map(); // roi index → material

    for (const mat of materials) {
      let bestIdx = -1;
      let bestDelta = Infinity;
      for (let i = 0; i < st.rois.length; i++) {
        if (usedRois.has(i)) continue;
        if (st.rois[i].mean_hu === undefined) continue;
        const delta = Math.abs(st.rois[i].mean_hu - mat.nominal_hu);
        if (delta < bestDelta) {
          bestDelta = delta;
          bestIdx = i;
        }
      }
      if (bestIdx >= 0) {
        usedRois.add(bestIdx);
        assignments.set(bestIdx, mat);
      }
    }

    // Apply assignments
    for (const [idx, mat] of assignments) {
      st.rois[idx].name = mat.name;
      st.rois[idx].nominal_hu = mat.nominal_hu;
      st.rois[idx].tolerance = mat.tolerance;
      st.rois[idx].hu_min = mat.hu_min;
      st.rois[idx].hu_max = mat.hu_max;
      // Use range [hu_min, hu_max] if available, otherwise symmetric tolerance
      const hu = st.rois[idx].mean_hu;
      if (mat.hu_min !== undefined && mat.hu_max !== undefined) {
        st.rois[idx].passed = hu >= mat.hu_min && hu <= mat.hu_max;
      } else {
        st.rois[idx].passed = Math.abs(hu - mat.nominal_hu) <= mat.tolerance;
      }
    }
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // BIND CONTROLS
  // ═══════════════════════════════════════════════════════════════════════════

  _bindControls(mod, type, presets) {
    const idx = AppState.assignments[mod];
    const wlSlider = document.getElementById("mod-wl");
    const wwSlider = document.getElementById("mod-ww");
    const zoomSlider = document.getElementById("mod-zoom");

    // Reload base image (ROI overlay stays separate)
    const reloadImage = () => {
      const wl = parseInt(wlSlider.value);
      const ww = parseInt(wwSlider.value);
      document.getElementById("lbl-wl").textContent = wl;
      document.getElementById("lbl-ww").textContent = ww;
      this._loadBaseImage(idx, wl, ww);
    };

    let updateTimer = null;
    const debouncedReload = () => {
      clearTimeout(updateTimer);
      updateTimer = setTimeout(reloadImage, 200);
    };

    wlSlider.addEventListener("input", () => {
      document.getElementById("lbl-wl").textContent = wlSlider.value;
      debouncedReload();
    });
    wwSlider.addEventListener("input", () => {
      document.getElementById("lbl-ww").textContent = wwSlider.value;
      debouncedReload();
    });

    // Zoom — scale both canvases, keep scroll centered
    if (zoomSlider) {
      zoomSlider.addEventListener("input", () => {
        const z = parseFloat(zoomSlider.value);
        document.getElementById("lbl-zoom").textContent = `${z}×`;
        this._applyZoom(z);
      });
    }

    // Presets
    document.querySelectorAll(".preset-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".preset-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        wlSlider.value = btn.dataset.wl;
        wwSlider.value = btn.dataset.ww;
        document.getElementById("lbl-wl").textContent = btn.dataset.wl;
        document.getElementById("lbl-ww").textContent = btn.dataset.ww;
        reloadImage();
      });
    });

    // Mouse wheel zoom on overlay canvas
    const overlay = document.getElementById("mod-overlay");
    if (overlay) {
      // Prevent context menu (right-click is used for delete)
      overlay.addEventListener("contextmenu", (e) => e.preventDefault());

      // ResizeObserver: redraw overlay when canvas size changes (e.g. after results render)
      const baseCanvas = document.getElementById("mod-canvas");
      if (baseCanvas && window.ResizeObserver) {
        new ResizeObserver(() => {
          if (this._roiState) this._drawOverlay();
        }).observe(baseCanvas);
      }

      overlay.addEventListener("wheel", (e) => {
        e.preventDefault();
        if (!zoomSlider) return;
        const z = parseFloat(zoomSlider.value);
        const newZ = Math.max(1, Math.min(6, z + (e.deltaY < 0 ? 0.5 : -0.5)));
        zoomSlider.value = newZ;
        document.getElementById("lbl-zoom").textContent = `${newZ}×`;
        this._applyZoom(newZ, e);
      });

      // HU readout on mousemove (real HU from backend, debounced)
      let huTimer = null;
      overlay.addEventListener("mousemove", (e) => {
        if (this._roiState && this._roiState.dragging !== null) return;
        const [row, col] = this._eventToPixel(e);
        clearTimeout(huTimer);
        huTimer = setTimeout(() => {
          API.getPixelValue(mod, row, col).then(resp => {
            const unit = resp.is_hu ? "HU" : "px";
            document.getElementById("hu-readout").textContent =
              `(${resp.row}, ${resp.col})  ${resp.value} ${unit}`;
          }).catch(() => {});
        }, 50);
      });

      // ROI interaction events for HU sensitometry only.
      // Other modules bind their own canvas handlers and must not also add PSF pins here.
      if (type === "sensitometry") {
        overlay.addEventListener("mousedown", (e) => this._onOverlayMouseDown(e));
        overlay.addEventListener("mousemove", (e) => this._onOverlayMouseMove(e));
        overlay.addEventListener("mouseup", (e) => this._onOverlayMouseUp(e));
        overlay.addEventListener("dblclick", (e) => this._onOverlayDblClick(e));
      }
    }

    // Module-specific bindings
    if (type === "sensitometry") this._bindSensitometry(mod, idx);
    else if (type === "resolution") this._bindResolution(mod);
    else if (type === "lowcontrast") this._bindLowContrast(mod, idx);
    else if (type === "uniformity") this._bindUniformity(mod, idx);
    else if (type === "slicethickness") this._bindSliceThickness(mod, idx);
  },

  _applyZoom(z, wheelEvent = null) {
    const base = document.getElementById("mod-canvas");
    const overlay = document.getElementById("mod-overlay");
    const wrap = document.getElementById("canvas-wrap");
    if (!base || !wrap) return;

    // Get current scroll center (what pixel is at the center of the viewport)
    const prevZ = parseFloat(document.getElementById("mod-zoom")?.dataset?.prevZ) || 1;
    const wrapRect = wrap.getBoundingClientRect();

    // Point of interest: mouse position (wheel) or viewport center
    let poiX, poiY; // in viewport-relative coords
    if (wheelEvent) {
      poiX = wheelEvent.clientX - wrapRect.left;
      poiY = wheelEvent.clientY - wrapRect.top;
    } else {
      poiX = wrap.clientWidth / 2;
      poiY = wrap.clientHeight / 2;
    }

    // Convert POI to image pixel coordinates (before zoom change)
    const imgPixelX = (wrap.scrollLeft + poiX) / prevZ;
    const imgPixelY = (wrap.scrollTop + poiY) / prevZ;

    // Apply new zoom
    const natW = base.width;
    const natH = base.height;
    if (z <= 1) {
      base.style.width = "100%";
      base.style.height = "auto";
      if (overlay) { overlay.style.width = "100%"; overlay.style.height = "auto"; }
    } else {
      const w = `${natW * z}px`;
      const h = `${natH * z}px`;
      base.style.width = w;
      base.style.height = h;
      if (overlay) { overlay.style.width = w; overlay.style.height = h; }
    }

    // Scroll so the same image pixel stays under the POI
    if (z > 1) {
      requestAnimationFrame(() => {
        wrap.scrollLeft = imgPixelX * z - poiX;
        wrap.scrollTop = imgPixelY * z - poiY;
      });
    } else {
      wrap.scrollLeft = 0;
      wrap.scrollTop = 0;
    }

    // Store current zoom for next calculation
    const zoomSlider = document.getElementById("mod-zoom");
    if (zoomSlider) zoomSlider.dataset.prevZ = z;
  },

  _eventToPixel(e) {
    const overlay = document.getElementById("mod-overlay");
    if (!overlay) return [0, 0];
    const rect = overlay.getBoundingClientRect();
    // Use clientX/clientY relative to the overlay's bounding rect
    // This works correctly even when the container is scrolled
    const normX = (e.clientX - rect.left) / rect.width;
    const normY = (e.clientY - rect.top) / rect.height;
    // Convert normalized [0,1] coordinates to DICOM pixel coordinates
    const col = Math.round(normX * overlay.width);
    const row = Math.round(normY * overlay.height);
    return [row, col];
  },

  // ── Mouse handlers for ROI interaction ──────────────────────────────────

  _onOverlayMouseDown(e) {
    const st = this._roiState;
    if (!st || st.mode === "fineRamps") return;

    const [row, col] = this._eventToPixel(e);

    // Right-click or Ctrl+click = DELETE nearest item
    if (e.button === 2 || (e.button === 0 && e.ctrlKey)) {
      e.preventDefault();
      if (st.mode === "psf") {
        // Remove nearest PSF pin
        let bestIdx = -1, bestDist = 20; // max 20px hit radius
        for (let i = 0; i < st.psfPins.length; i++) {
          const [pr, pc] = st.psfPins[i].rc;
          const d = Math.hypot(col - pc, row - pr);
          if (d < bestDist) { bestDist = d; bestIdx = i; }
        }
        if (bestIdx >= 0) {
          st.psfPins.splice(bestIdx, 1);
          this._drawOverlay();
          this._updatePlacedItems();
          this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
        }
      } else if (st.mode === "ramp") {
        // Clear ramp points
        st.rampPoints = [];
        this._drawOverlay();
        const rampStatus = document.getElementById("ramp-status");
        if (rampStatus) { rampStatus.textContent = "Rampa cancellata. Click 2 punti."; rampStatus.style.color = "var(--accent-orange)"; }
        this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
      } else if (st.mode === "distance") {
        st.distancePoints = [];
        this._drawOverlay();
        const distEl = document.getElementById("distance-result");
        if (distEl) distEl.innerHTML = "";
      } else if (st.mode === "roi") {
        // Remove nearest ROI
        const idx = this._roiAtPoint(col, row);
        if (idx >= 0) {
          st.rois.splice(idx, 1);
          this._drawOverlay();
          this._updateRoiTable();
          this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
        }
      }
      return;
    }

    if (e.button !== 0) return; // only left button for add/drag

    // In PSF mode, click adds pin
    if (st.mode === "psf") {
      const pinType = document.getElementById("psf-pin-type")?.value || "bead_0.28";
      if (st.module === "ctp682") st.psfPins = st.psfPins.filter(pin => pin.type !== pinType);
      st.psfPins.push({ rc: [row, col], type: pinType });
      this._drawOverlay();
      this._updatePlacedItems();
      this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
      return;
    }

    // In ramp mode, check if clicking on existing ramp rect to start drag
    if (st.mode === "ramp" || st.mode === "ramp1" || st.mode === "ramp2") {
      const targetArr = st.mode === "ramp2" ? st.ramp2Points : (st.mode === "ramp1" ? st.ramp1Points : st.rampPoints);
      // Check if existing rect can be dragged
      if (targetArr.length >= 2) {
        const [r0, c0] = targetArr[0];
        const [r1, c1] = targetArr[1];
        const xMin = Math.min(c0, c1), xMax = Math.max(c0, c1);
        const yMin = Math.min(r0, r1), yMax = Math.max(r0, r1);
        // Hit test: inside the rectangle (with some margin)
        const margin = 8;
        if (col >= xMin - margin && col <= xMax + margin && row >= yMin - margin && row <= yMax + margin) {
          st._rampDragging = st.mode;
          st._rampDragStart = [row, col];
          st._rampDragOrigPts = [targetArr[0].slice(), targetArr[1].slice()];
          e.preventDefault();
          return;
        }
      }
      // Otherwise define new rect
      if (targetArr.length >= 2) targetArr.length = 0;
      targetArr.push([row, col]);
      if (st.module === "ctp682" && targetArr.length >= 2) st.thicknessRamps = "manual";
      this._drawOverlay();
      const rampStatus = document.getElementById("ramp-status");
      const label = st.mode === "ramp2" ? "Rampa 2" : (st.mode === "ramp1" ? "Rampa 1" : "Rampa");
      if (rampStatus) {
        rampStatus.textContent = targetArr.length >= 2
          ? `✓ ${label} definita` : `${label}: ${targetArr.length}/2 punti. Click il secondo.`;
        rampStatus.style.color = targetArr.length >= 2
          ? "var(--accent-green)" : "var(--accent-orange)";
      }
      this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
      return;
    }

    // In distance mode, click adds measurement point
    if (st.mode === "distance") {
      if (st.distancePoints.length >= 2) st.distancePoints = [];
      st.distancePoints.push([row, col]);
      this._drawOverlay();
      if (st.distancePoints.length >= 2) {
        const [r1, c1] = st.distancePoints[0];
        const [r2, c2] = st.distancePoints[1];
        API.measureDistance(st.module, r1, c1, r2, c2).then(resp => {
          const distEl = document.getElementById("distance-result");
          if (distEl) {
            const distPx = resp.dist_px;
            const psDicom = resp.pixel_spacing_mm;
            const distDicom = resp.dist_mm;
            // Reference distance: 50mm (distance between alignment pins in CTP682/CTP404)
            const refMm = 50.0;
            // Measured pixel spacing = reference_mm / distance_px
            const psMeasured = refMm / distPx;
            const psError = ((psDicom - psMeasured) / psMeasured * 100.0);
            const scalingPassed = Math.abs(psDicom - psMeasured) <= 0.02; // ±0.02mm tolerance

            distEl.innerHTML = `
              <div style="margin-bottom:4px;">
                Distanza misurata: <span style="color:var(--accent-yellow)">${distDicom.toFixed(2)} mm</span>
                (${distPx.toFixed(1)} px)
              </div>
              <div style="margin-bottom:4px;">
                PS DICOM: <b>${psDicom.toFixed(4)} mm/px</b> |
                PS misurato (rif. ${refMm}mm): <b style="color:var(--accent-cyan)">${psMeasured.toFixed(4)} mm/px</b>
              </div>
              <div style="color:${scalingPassed ? 'var(--accent-green)' : 'var(--accent-red)'}">
                Errore: ${psError >= 0 ? '+' : ''}${psError.toFixed(2)}%
                ${scalingPassed ? '✓ PASS' : '✗ FAIL'} (tol ±0.02mm)
              </div>`;
          }
        }).catch(() => {});
      }
      return;
    }

    // ROI mode: check center hit first, then individual ROI
    if (this._isCenterHit(col, row)) {
      st.dragging = "center";
      st.dragOffset = [col - st.center[1], row - st.center[0]];
      e.preventDefault();
      return;
    }

    const idx = this._roiAtPoint(col, row);
    if (idx >= 0) {
      // Single click on ROI = start drag (release without move = delete)
      st.dragging = idx;
      st.dragOffset = [col - st.rois[idx].col, row - st.rois[idx].row];
      st._dragMoved = false;
      e.preventDefault();
    }
  },

  _onOverlayMouseMove(e) {
    const st = this._roiState;
    if (!st) return;

    // Handle ramp rectangle dragging
    if (st._rampDragging) {
      const [row, col] = this._eventToPixel(e);
      const dr = row - st._rampDragStart[0];
      const dc = col - st._rampDragStart[1];
      const targetArr = st._rampDragging === "ramp2" ? st.ramp2Points :
                        (st._rampDragging === "ramp1" ? st.ramp1Points : st.rampPoints);
      if (targetArr.length >= 2 && st._rampDragOrigPts) {
        targetArr[0] = [st._rampDragOrigPts[0][0] + dr, st._rampDragOrigPts[0][1] + dc];
        targetArr[1] = [st._rampDragOrigPts[1][0] + dr, st._rampDragOrigPts[1][1] + dc];
        this._drawOverlay();
        // Debounced live profile update
        this._scheduleRampProfileUpdate(st);
      }
      return;
    }

    if (st.dragging === null) return;

    const [row, col] = this._eventToPixel(e);
    st._dragMoved = true;

    if (st.dragging === "center") {
      // Move center + all ROIs solidally
      const newCc = col - st.dragOffset[0];
      const newCr = row - st.dragOffset[1];
      const dr = newCr - st.center[0];
      const dc = newCc - st.center[1];
      st.center = [newCr, newCc];
      for (const roi of st.rois) {
        roi.row += dr;
        roi.col += dc;
      }
      // Also update originalRois so rotation works from new position
      if (st.originalRois) {
        for (const roi of st.originalRois) {
          roi.row += dr;
          roi.col += dc;
        }
      }
      this._drawOverlay();
    } else if (typeof st.dragging === "number") {
      // Move individual ROI
      const roi = st.rois[st.dragging];
      roi.row = row - st.dragOffset[1];
      roi.col = col - st.dragOffset[0];
      this._drawOverlay();
    }
  },

  _onOverlayMouseUp(e) {
    const st = this._roiState;
    if (!st) return;

    // Handle ramp rect drag end
    if (st._rampDragging) {
      if (st.module === "ctp682") st.thicknessRamps = "manual";
      st._rampDragging = null;
      st._rampDragStart = null;
      st._rampDragOrigPts = null;
      // Trigger profile update and auto-analysis
      this._fetchAndRenderRampProfiles(st);
      this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
      return;
    }

    if (st.dragging === null) return;

    if (typeof st.dragging === "number" && !st._dragMoved) {
      // Click without drag = DELETE the ROI
      st.rois.splice(st.dragging, 1);
      this._drawOverlay();
      this._updateRoiTable();
      this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
    } else if (st.dragging !== null && st._dragMoved) {
      // After drag, re-measure HU
      this._remeasureAllHU().then(() => {
        this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
      });
    }

    st.dragging = null;
    st._dragMoved = false;
  },

  _onOverlayDblClick(e) {
    const st = this._roiState;
    if (!st || st.mode !== "roi") return;

    const [row, col] = this._eventToPixel(e);

    // Don't add if clicking on existing ROI
    if (this._roiAtPoint(col, row) >= 0) return;
    if (this._isCenterHit(col, row)) return;

    // Add new ROI — measure HU with circular ROI to identify material
    const rpx = st.rois.length > 0 ? (st.rois[0].meas_radius_px || st.rois[0].radius_px || 4) : 4;
    const original = st.module === "ctp682" && st.originalRois.find(roi =>
      roi.name !== "Water" && Math.hypot(col - roi.col, row - roi.row) <= roi.radius_px
      && !st.rois.some(placed => placed.name === roi.name));
    if (st.module === "ctp682" && !original) return;
    const profile = st.huProfile;
    API.measureRoi(st.module, row, col, original?.meas_radius_px || rpx, original?.name, profile).then(resp => {
      if (this._roiState !== st || st.huProfile !== profile) return;
      const hu = resp.mean_hu;
      const name = original?.name || this._identifyMaterial(hu);
      st.rois.push({
        ...original,
        name: name,
        row: row,
        col: col,
        radius_px: st.rois.length > 0 ? st.rois[0].radius_px : 7,
        meas_radius_px: original?.meas_radius_px || rpx,
        mean_hu: hu,
        passed: resp.passed,
        ...(original && {
          nominal_hu: resp.nominal_hu, hu_min: resp.hu_min, hu_max: resp.hu_max,
          delta_to_range_hu: resp.delta_to_range_hu,
        }),
      });
      this._drawOverlay();
      this._updateRoiTable();
      this._scheduleAutoAnalysis(st.module, () => this._buildSensitometryKwargs());
    }).catch(() => {});
  },

  _identifyMaterial(hu) {
    // HU-based material identification from Catphan 600 Manual (page 18)
    // Using the measured HU ranges from 94 scans
    const materials = [
      { name: "Air", range: [-1050, -980] },
      { name: "PMP", range: [-225, -170] },
      { name: "LDPE", range: [-125, -85] },
      { name: "Polystyrene", range: [-70, -25] },
      { name: "Water", range: [-10, 10] },
      { name: "Acrylic", range: [88, 140] },
      { name: "Delrin", range: [340, 390] },
      { name: "Teflon", range: [935, 1065] },
    ];
    for (const m of materials) {
      if (hu >= m.range[0] && hu <= m.range[1]) return m.name;
    }
    return `ROI (${hu.toFixed(0)} HU)`;
  },

  // ── Module-specific bindings ────────────────────────────────────────────

  _bindSensitometry(mod, idx) {
    if (mod === "ctp682") this._bindFineRampDrag(document.getElementById("mod-overlay"));
    document.getElementById("btn-move-fine-ramps")?.addEventListener("click", () => {
      const st = this._roiState;
      if (!st?.fineRamps.length) return;
      if (st.mode === "fineRamps") {
        document.querySelector('.mode-btn[data-mode="roi"]').click();
        return;
      }
      const wasManual = st.thicknessRamps === "manual";
      st.mode = "fineRamps";
      st.thicknessRamps = "fine";
      document.querySelectorAll(".mode-btn").forEach(button => button.classList.remove("active"));
      for (const id of ["psf-type-panel", "ramp-status", "distance-panel", "mode-instructions"]) {
        document.getElementById(id)?.classList.add("hidden");
      }
      this._updateFineRampControls();
      this._drawOverlay();
      if (wasManual) this._runAnalysis(mod, this._buildSensitometryKwargs());
    });
    document.getElementById("btn-auto-thickness")?.addEventListener("click", () => {
      const st = this._roiState;
      if (st?.module !== "ctp682") return;
      st.fineRampOffsets = [[0, 0], [0, 0]];
      st.thicknessRamps = "fine";
      if (st.mode !== "fineRamps") document.querySelector('.mode-btn[data-mode="roi"]').click();
      this._drawOverlay();
      this._runAnalysis(mod, this._buildSensitometryKwargs());
    });
    if (mod === "ctp682") {
      for (const id of ["bead-spacing", "bead-spacing-r2"]) {
        document.getElementById(id)?.addEventListener("change", (event) => {
          const st = this._roiState;
          if (event.target.reportValidity() && event.target.valueAsNumber > 0
              && st?.thicknessRamps === "manual") {
            this._scheduleAutoAnalysis(mod, () => this._buildSensitometryKwargs());
          }
        });
      }
    }

    const profileControl = document.getElementById("ctp682-hu-profile");
    profileControl?.addEventListener("change", async () => {
      const st = this._roiState;
      if (st?.module !== "ctp682") return;
      const previous = st.huProfile;
      st.huProfile = profileControl.value;
      profileControl.disabled = true;
      const measured = await this._remeasureAllHU();
      if (this._roiState !== st) return;
      profileControl.disabled = false;
      if (measured) {
        this._ctp682HuProfile = st.huProfile;
        this._scheduleAutoAnalysis(mod, () => this._buildSensitometryKwargs());
      } else {
        st.huProfile = previous;
        profileControl.value = previous;
      }
    });

    // Mode buttons
    document.querySelectorAll(".mode-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".mode-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        if (this._roiState) this._roiState.mode = btn.dataset.mode;
        const instr = document.getElementById("mode-instructions");
        instr.classList.remove("hidden");
        const psfPanel = document.getElementById("psf-type-panel");
        const rampStatus = document.getElementById("ramp-status");
        const distPanel = document.getElementById("distance-panel");
        const mode = btn.dataset.mode;
        if (mode === "roi") {
          instr.textContent = "Drag centro = trasla tutto | Drag ROI = sposta | Click = rimuovi | DblClick = aggiungi";
          psfPanel?.classList.add("hidden");
          rampStatus?.classList.add("hidden");
          distPanel?.classList.add("hidden");
        } else if (mode === "ramp" || mode === "ramp1" || mode === "ramp2") {
          const label = mode === "ramp2" ? "Rampa 2" : (mode === "ramp1" ? "Rampa 1" : "Rampa");
          instr.textContent = `${label}: Click 2 punti per definire il rettangolo.`;
          psfPanel?.classList.add("hidden");
          rampStatus?.classList.remove("hidden");
          distPanel?.classList.add("hidden");
        } else if (mode === "psf") {
          instr.textContent = mod === "ctp682"
            ? "Verifica i pin proposti. Scegli un tipo e clicca al centro del pin per correggerlo."
            : "Click per posizionare pin PSF/MTF.";
          psfPanel?.classList.remove("hidden");
          rampStatus?.classList.add("hidden");
          distPanel?.classList.add("hidden");
        } else if (mode === "distance") {
          instr.textContent = "Click 2 punti per misurare la distanza (pixel spacing H/V).";
          psfPanel?.classList.add("hidden");
          rampStatus?.classList.add("hidden");
          distPanel?.classList.remove("hidden");
        }
        this._updateFineRampControls();
        this._drawOverlay();
      });
    });

    // Rotation slider
    const rotSlider = document.getElementById("mod-rotation");
    if (rotSlider) {
      rotSlider.addEventListener("input", () => {
        const deg = parseFloat(rotSlider.value);
        document.getElementById("lbl-rot").textContent = `${deg.toFixed(1)}°`;
        this._rotateAllRois(deg);
      });
    }

    // Rot=0 button — reset to nominal calibrated rotation
    document.getElementById("btn-rot-zero")?.addEventListener("click", () => {
      // Reload ROI positions from backend (which applies PHANTOM_ROTATION_DEG)
      this._initInteractiveRois(mod, false);
    });

    // Mirror button
    const mirrorBtn = document.getElementById("btn-mirror");
    if (mirrorBtn) {
      mirrorBtn.addEventListener("click", () => {
        if (!this._roiState) return;
        this._roiState.mirrorH = !this._roiState.mirrorH;
        mirrorBtn.textContent = `Mirror H: ${this._roiState.mirrorH ? "ON" : "OFF"}`;
        // Flip all ROIs AND originalRois horizontally around center
        const [cr, cc] = this._roiState.center;
        for (const roi of this._roiState.rois) {
          roi.col = Math.round(2 * cc - roi.col);
        }
        // Also flip originalRois so rotation works correctly after mirror
        if (this._roiState.originalRois) {
          for (const roi of this._roiState.originalRois) {
            roi.col = Math.round(2 * cc - roi.col);
          }
        }
        this._remeasureAllHU().then(() => {
          this._scheduleAutoAnalysis(mod, () => this._buildSensitometryKwargs());
        });
      });
    }

    // Clear PSF
    document.getElementById("btn-clear-psf")?.addEventListener("click", () => {
      if (this._roiState) {
        this._roiState.psfPins = [];
        this._drawOverlay();
        this._updatePlacedItems();
        this._scheduleAutoAnalysis(mod, () => this._buildSensitometryKwargs());
      }
    });

    document.getElementById("btn-auto-psf")?.addEventListener("click", () => {
      const st = this._roiState;
      if (!st) return;
      st.psfPins = st.psfSuggestions.map(pin => ({ ...pin, rc: [...pin.rc] }));
      this._drawOverlay();
      this._updatePlacedItems();
      UI.setStatus(`Pin PSF proposti: ${st.psfPins.length}/3. Verifica le posizioni sull’immagine.`);
      this._scheduleAutoAnalysis(mod, () => this._buildSensitometryKwargs());
    });

    document.getElementById("include-water-roi")?.addEventListener("change", (event) => {
      const st = this._roiState;
      if (!st?.waterRoi) return;
      st.rois = st.rois.filter(roi => roi.name !== "Water");
      st.originalRois = st.originalRois.filter(roi => roi.name !== "Water");
      if (event.target.checked) {
        st.rois.push({ ...st.waterRoi });
        st.originalRois.push({ ...st.waterRoi });
      }
      this._drawOverlay();
      this._updateRoiTable();
      this._scheduleAutoAnalysis(mod, () => this._buildSensitometryKwargs());
    });

    // Clear distance measurement
    document.getElementById("btn-clear-distance")?.addEventListener("click", () => {
      if (this._roiState) {
        this._roiState.distancePoints = [];
        this._drawOverlay();
        const distEl = document.getElementById("distance-result");
        if (distEl) distEl.innerHTML = "";
      }
    });

    // Auto ROI — reload from backend
    document.getElementById("btn-auto-roi")?.addEventListener("click", () => {
      this._initInteractiveRois(mod, false).then(() => {
        this._scheduleAutoAnalysis(mod, () => this._buildSensitometryKwargs());
      });
    });

    // Geometry / PSF calculation only. HU sensitometry remains tied to the live ROI table.
    document.getElementById("btn-analyze-mod")?.addEventListener("click", () => {
      if (mod === "ctp682") {
        this._runAnalysis(mod, this._buildSensitometryKwargs());
        return;
      }
      const kwargs = {};
      if (this._roiState) {
        if (mod === "ctp682") kwargs.hu_profile = this._roiState.huProfile;
        console.log("[ANALYZE] roiState ramp1:", this._roiState.ramp1Points, "ramp2:", this._roiState.ramp2Points, "psf:", this._roiState.psfPins?.length);
        if (this._roiState.psfPins.length > 0) kwargs.psf_pins = this._roiState.psfPins;
        if (this._roiState.rampPoints.length >= 2) kwargs.ramp_rect = this._roiState.rampPoints;
        if (this._roiState.ramp1Points && this._roiState.ramp1Points.length >= 2) {
          kwargs.ramp1_rect = this._roiState.ramp1Points;
        }
        if (this._roiState.ramp2Points && this._roiState.ramp2Points.length >= 2) {
          kwargs.ramp2_rect = this._roiState.ramp2Points;
        }
        // Bead ramp parameters
        if (kwargs.ramp1_rect || kwargs.ramp2_rect) {
          kwargs.spacing_z_r1_mm = parseFloat(document.getElementById("bead-spacing")?.value || 1.0);
          kwargs.spacing_z_r2_mm = parseFloat(document.getElementById("bead-spacing-r2")?.value || 0.25);
          kwargs.bead_threshold = parseInt(document.getElementById("bead-threshold")?.value || 50) / 100.0;
        }
        if (this._roiState.rois.length > 0 || mod === "ctp682") {
          kwargs.roi_positions = this._roiState.rois.map(r => ({
            name: r.name,
            row: Math.round(r.row),
            col: Math.round(r.col),
            radius_px: r.meas_radius_px || r.radius_px || 4,
            nominal_hu: r.nominal_hu,
          }));
        }
      }
      this._runAnalysis(mod, Object.keys(kwargs).length > 0 ? kwargs : null);
    });

    // Slider soglia bead: aggiorna label
    document.getElementById("bead-threshold")?.addEventListener("input", (e) => {
      document.getElementById("bead-threshold-val").textContent = `${e.target.value}%`;
    });

    // Reset button — undo analysis and restore interactive ROIs
    document.getElementById("btn-reset-mod")?.addEventListener("click", () => {
      clearTimeout(this._autoAnalysisTimers[mod]);
      delete AppState.results[mod];
      delete this._persistedState[mod];
      if (mod === "ctp682") this._roiState = null;
      this._setTabStatus(mod, null);
      document.getElementById("mod-results-area").innerHTML = mod === "ctp682" ? "" : this._renderNominalThickness(mod);
      if (mod === "ctp682") this._updateThicknessSummary(this._thickness682Summary());
      const btn = document.getElementById("btn-analyze-mod");
      if (btn) { btn.disabled = false; btn.textContent = "Calcola geometria / PSF"; btn.className = "btn btn-primary"; }
      document.getElementById("btn-reset-mod").style.display = "none";
      // Reload base image and interactive ROIs
      const wl = parseInt(document.getElementById("mod-wl")?.value || 40);
      const ww = parseInt(document.getElementById("mod-ww")?.value || 400);
      this._loadBaseImage(AppState.assignments[mod], wl, ww);
      this._initInteractiveRois(mod);
      this._checkAllDone();
      UI.setStatus(`${mod.toUpperCase()} — analisi annullata`);
    });
  },

  _bindResolution(mod) {
    const input = document.getElementById("resolution-value");
    // Restore persisted value if available
    const persisted = this._persistedState[mod];
    if (input && persisted && persisted.maxVisibleLpCm) {
      input.value = persisted.maxVisibleLpCm;
      // Highlight the row
      document.querySelectorAll("[data-lp]").forEach(row => {
        const lp = parseInt(row.dataset.lp);
        row.style.background = (lp === persisted.maxVisibleLpCm) ? "rgba(234,179,8,0.2)" : "";
      });
    }
    // Also restore from AppState.results if already analyzed
    if (input && AppState.results[mod]?.results?.max_visible_lp_cm) {
      input.value = AppState.results[mod].results.max_visible_lp_cm;
    }
    if (input) {
      input.addEventListener("input", () => {
        const val = parseInt(input.value) || 0;
        document.querySelectorAll("[data-lp]").forEach(row => {
          const lp = parseInt(row.dataset.lp);
          row.style.background = (lp === val) ? "rgba(234,179,8,0.2)" : "";
        });
      });
    }
    document.getElementById("btn-register-resolution")?.addEventListener("click", () => {
      const val = parseInt(input?.value) || 0;
      AppState.results[mod] = { results: { max_visible_lp_cm: val }, overlay_image: null };
      // Persist the registered value
      this._persistedState[mod] = { ...(this._persistedState[mod] || {}), maxVisibleLpCm: val };
      this._setTabStatus(mod, true);
      document.getElementById("mod-results-area").innerHTML = `
        <div class="result-section"><div class="summary-row pass">
          <span class="summary-label">Mire visibili</span>
          <span class="summary-value" style="color:var(--accent-yellow);font-size:16px;">${val} lp/cm</span>
        </div></div>`;
      UI.setStatus(`✓ ${mod.toUpperCase()}: ${val} lp/cm`);
      this._checkAllDone();
    });
  },

  _bindLowContrast(mod, idx) {
    const rotSlider = document.getElementById("mod-rotation");
    let mirrorLC = false;
    let phantomCenter = null; // [row, col] from backend
    const bgInner = document.getElementById("mod-bg-inner");
    const bgOuter = document.getElementById("mod-bg-outer");
    const buildLowContrastKwargs = () => {
      const kwargs = {
        rotation_deg: parseFloat(rotSlider?.value || 0),
        flip_h: mirrorLC,
        bg_inner_mm: parseFloat(bgInner?.value || 62),
        bg_outer_mm: parseFloat(bgOuter?.value || 72),
      };
      if (phantomCenter) kwargs.center_override = phantomCenter;
      return kwargs;
    };

    // Fetch phantom center from backend (same function used by analysis)
    const _fetchCenter = async () => {
      try {
        const data = await API.getRoiPositions(mod);
        if (data && data.center_rc) {
          phantomCenter = data.center_rc;
        }
      } catch (e) {
        // Fallback: use image center
        const base = document.getElementById("mod-canvas");
        if (base) phantomCenter = [base.height / 2, base.width / 2];
      }
      _previewLcRois();
    };

    // Preview ROI positions on overlay (before analysis)
    const _previewLcRois = () => {
      const overlay = document.getElementById("mod-overlay");
      const base = document.getElementById("mod-canvas");
      if (!overlay || !base) return;
      overlay.width = base.width;
      overlay.height = base.height;
      const baseRect = base.getBoundingClientRect();
      overlay.style.width = `${baseRect.width}px`;
      overlay.style.height = `${baseRect.height}px`;
      const ctx = overlay.getContext("2d");
      ctx.clearRect(0, 0, overlay.width, overlay.height);

      // Use phantom center from backend (or image center as fallback)
      const cr = phantomCenter ? phantomCenter[0] : overlay.height / 2;
      const cc = phantomCenter ? phantomCenter[1] : overlay.width / 2;
      const ps = AppState.dicomMeta?.pixel_spacing_mm || 0.5;
      const rotDeg = parseFloat(rotSlider?.value || 0);
      const rotRad = rotDeg * Math.PI / 180;

      // Draw center cross
      ctx.strokeStyle = "#22d3ee";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cc - 10, cr); ctx.lineTo(cc + 10, cr);
      ctx.moveTo(cc, cr - 10); ctx.lineTo(cc, cr + 10);
      ctx.stroke();

      // Draw BG ring
      const bgInner = parseFloat(document.getElementById("mod-bg-inner")?.value || 62);
      const bgOuter = parseFloat(document.getElementById("mod-bg-outer")?.value || 72);
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = "#fb923c";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(cc, cr, bgInner / ps, 0, 2 * Math.PI);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(cc, cr, bgOuter / ps, 0, 2 * Math.PI);
      ctx.stroke();
      ctx.setLineDash([]);

      // Draw target positions (3 arcs)
      const circleRadius = 50.0 / ps;
      const circleRaddist = [0, 19.3, 35.3, 48.7, 62.2, 74.4, 83.1, 90.0, 96.1].map(d => d * Math.PI / 180);
      const diameters = [15, 9, 8, 7, 6, 5, 4, 3, 2];
      const arcAngles = [-180, -60, 60].map(d => d * Math.PI / 180 + rotRad);
      const arcColors = ["#60a5fa", "#22c55e", "#fbbf24"]; // 1%, 0.5%, 0.3%
      const arcLabels = ["1%", "0.5%", "0.3%"];

      for (let a = 0; a < 3; a++) {
        const baseAng = arcAngles[a];
        const color = arcColors[mirrorLC ? (a === 1 ? 2 : a === 2 ? 1 : 0) : a];
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.5;
        for (let i = 0; i < circleRaddist.length; i++) {
          const ang = baseAng + circleRaddist[i];
          const objRow = cr - circleRadius * Math.cos(ang);
          const sx = mirrorLC ? -1 : 1;
          const objCol = cc + sx * circleRadius * Math.sin(ang);
          const rPx = Math.max(2, (diameters[i] / 2.0) / ps);
          ctx.beginPath();
          ctx.arc(objCol, objRow, rPx, 0, 2 * Math.PI);
          ctx.stroke();
        }
        // Arc label
        const labelAng = baseAng;
        const labelR = circleRadius * 1.15;
        ctx.font = "bold 9px sans-serif";
        ctx.fillStyle = color;
        ctx.textAlign = "center";
        ctx.fillText(arcLabels[mirrorLC ? (a === 1 ? 2 : a === 2 ? 1 : 0) : a],
          cc + (mirrorLC ? -1 : 1) * labelR * Math.sin(labelAng),
          cr - labelR * Math.cos(labelAng));
      }
    };

    if (rotSlider) {
      rotSlider.addEventListener("input", () => {
        document.getElementById("lbl-rot").textContent = `${rotSlider.value}°`;
        _previewLcRois();
        this._scheduleAutoAnalysis(mod, buildLowContrastKwargs);
      });
    }

    // Rot=0 button
    document.getElementById("btn-rot-zero-lc")?.addEventListener("click", () => {
      if (rotSlider) { rotSlider.value = 0; document.getElementById("lbl-rot").textContent = "0°"; }
      _previewLcRois();
        this._scheduleAutoAnalysis(mod, buildLowContrastKwargs);
    });

    // Mirror button
    const mirrorBtn = document.getElementById("btn-mirror-lc");
    if (mirrorBtn) {
      mirrorBtn.addEventListener("click", () => {
        mirrorLC = !mirrorLC;
        mirrorBtn.textContent = `Mirror: ${mirrorLC ? "ON" : "OFF"}`;
        mirrorBtn.classList.toggle("active", mirrorLC);
        _previewLcRois();
        this._scheduleAutoAnalysis(mod, buildLowContrastKwargs);
      });
    }

    // BG ring sliders
    if (bgInner) bgInner.addEventListener("input", () => {
      document.getElementById("lbl-bg-inner").textContent = bgInner.value;
      _previewLcRois();
        this._scheduleAutoAnalysis(mod, buildLowContrastKwargs);
    });
    if (bgOuter) bgOuter.addEventListener("input", () => {
      document.getElementById("lbl-bg-outer").textContent = bgOuter.value;
      _previewLcRois();
        this._scheduleAutoAnalysis(mod, buildLowContrastKwargs);
    });

    // ── Drag support: click+drag on cross moves all ROIs ──────────────────
    let lcDragging = false;
    let lcDragOffset = [0, 0];
    const overlay = document.getElementById("mod-overlay");
    if (overlay) {
      overlay.addEventListener("contextmenu", (e) => e.preventDefault());
      overlay.addEventListener("mousedown", (e) => {
        if (!phantomCenter) return;
        const [row, col] = this._eventToPixel(e);
        const [cr, cc] = phantomCenter;
        // Check if near center cross (within 15px)
        if (Math.hypot(col - cc, row - cr) <= 15) {
          lcDragging = true;
          lcDragOffset = [col - cc, row - cr];
          e.preventDefault();
        }
      });
      overlay.addEventListener("mousemove", (e) => {
        if (!lcDragging || !phantomCenter) return;
        const [row, col] = this._eventToPixel(e);
        phantomCenter = [row - lcDragOffset[1], col - lcDragOffset[0]];
        _previewLcRois();
      });
      overlay.addEventListener("mouseup", () => {
        const moved = lcDragging;
        lcDragging = false;
        if (moved) this._scheduleAutoAnalysis(mod, buildLowContrastKwargs);
      });
    }

    // Initial preview — fetch center from backend first
    setTimeout(_fetchCenter, 200);

    document.getElementById("btn-analyze-mod")?.addEventListener("click", () => {
      this._runAnalysis(mod, buildLowContrastKwargs());
    });
    // Reset button
    document.getElementById("btn-reset-mod")?.addEventListener("click", () => {
      delete AppState.results[mod];
      delete this._persistedState[mod];
      this._setTabStatus(mod, null);
      document.getElementById("mod-results-area").innerHTML = "";
      const btn = document.getElementById("btn-analyze-mod");
      if (btn) { btn.disabled = false; btn.textContent = "? Analizza"; btn.className = "btn btn-primary"; }
      document.getElementById("btn-reset-mod").style.display = "none";
      const wl = parseInt(document.getElementById("mod-wl")?.value || 40);
      const ww = parseInt(document.getElementById("mod-ww")?.value || 80);
      this._loadBaseImage(AppState.assignments[mod], wl, ww);
      setTimeout(_fetchCenter, 300);
      this._checkAllDone();
      UI.setStatus(`${mod.toUpperCase()} — analisi annullata`);
    });
  },

  _bindUniformity(mod, idx) {
    const rSlider = document.getElementById("mod-roi-radius");
    const dSlider = document.getElementById("mod-roi-dist");

    const _recalcUniformityRois = () => {
      const st = this._roiState;
      if (!st) return;
      const rMm = parseFloat(rSlider?.value || 10);
      const dMm = parseFloat(dSlider?.value || 80);
      const ps = st.pixelSpacing || 0.5;
      const rpx = Math.max(3, Math.round(rMm / ps));
      const dpx = Math.max(5, Math.round(dMm / ps));
      const [cr, cc] = st.center;

      // Rebuild the 5 ROIs at new radius and distance
      const positions = [
        { name: "Centro", row: cr, col: cc },
        { name: "Top", row: cr - dpx, col: cc },
        { name: "Bottom", row: cr + dpx, col: cc },
        { name: "Right", row: cr, col: cc + dpx },
        { name: "Left", row: cr, col: cc - dpx },
      ];
      st.rois = positions.map(p => ({
        ...p,
        radius_px: rpx,
        meas_radius_px: rpx,
        passed: true,
      }));
      this._drawOverlay();
      // Re-measure HU at new positions
      this._remeasureAllHU();
    };

    if (rSlider) rSlider.addEventListener("input", () => {
      document.getElementById("lbl-roi-r").textContent = rSlider.value;
      _recalcUniformityRois();
      this._scheduleAutoAnalysis(mod, () => {
        const st = this._roiState;
        const kwargs = {
          roi_radius_mm: parseFloat(rSlider?.value || 10),
          dist_mm: parseFloat(dSlider?.value || 80),
        };
        if (st?.center) kwargs.center_override = st.center;
        return kwargs;
      });
    });
    if (dSlider) dSlider.addEventListener("input", () => {
      document.getElementById("lbl-roi-d").textContent = dSlider.value;
      _recalcUniformityRois();
      this._scheduleAutoAnalysis(mod, () => {
        const st = this._roiState;
        const kwargs = {
          roi_radius_mm: parseFloat(rSlider?.value || 10),
          dist_mm: parseFloat(dSlider?.value || 80),
        };
        if (st?.center) kwargs.center_override = st.center;
        return kwargs;
      });
    });

    // Auto center button reloads ROI positions
    document.getElementById("btn-auto-center")?.addEventListener("click", () => {
      this._initInteractiveRois(mod).then(() => {
        this._scheduleAutoAnalysis(mod, () => {
          const st = this._roiState;
          const kwargs = {
            roi_radius_mm: parseFloat(rSlider?.value || 10),
            dist_mm: parseFloat(dSlider?.value || 80),
          };
          if (st?.center) kwargs.center_override = st.center;
          return kwargs;
        });
      });
    });

    // Click on overlay = move center to click position and recalculate ROIs
    const overlay = document.getElementById("mod-overlay");
    if (overlay) {
      overlay.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        const st = this._roiState;
        if (!st) return;
        const [row, col] = this._eventToPixel(e);

        // Check if clicking near center (drag mode)
        if (this._isCenterHit(col, row)) {
          st.dragging = "center";
          st.dragOffset = [col - st.center[1], row - st.center[0]];
          e.preventDefault();
          return;
        }

        // Otherwise, move center to click position
        st.center = [row, col];
        _recalcUniformityRois();
      });
      overlay.addEventListener("mousemove", (e) => {
        const st = this._roiState;
        if (!st || st.dragging !== "center") return;
        const [row, col] = this._eventToPixel(e);
        const newCc = col - st.dragOffset[0];
        const newCr = row - st.dragOffset[1];
        st.center = [newCr, newCc];
        _recalcUniformityRois();
      });
      overlay.addEventListener("mouseup", () => {
        const st = this._roiState;
        if (st) st.dragging = null;
        this._scheduleAutoAnalysis(mod, () => {
          const kwargs = {
            roi_radius_mm: parseFloat(rSlider?.value || 10),
            dist_mm: parseFloat(dSlider?.value || 80),
          };
          if (st?.center) kwargs.center_override = st.center;
          return kwargs;
        });
      });
    }

    document.getElementById("btn-analyze-mod")?.addEventListener("click", () => {
      const st = this._roiState;
      const kwargs = {
        roi_radius_mm: parseFloat(rSlider?.value || 10),
        dist_mm: parseFloat(dSlider?.value || 80),
      };
      // Pass center override if user moved it
      if (st && st.center) {
        kwargs.center_override = st.center;
      }
      this._runAnalysis(mod, kwargs);
    });

    // Reset button
    document.getElementById("btn-reset-mod")?.addEventListener("click", () => {
      delete AppState.results[mod];
      delete this._persistedState[mod];
      this._setTabStatus(mod, null);
      document.getElementById("mod-results-area").innerHTML = "";
      const btn = document.getElementById("btn-analyze-mod");
      if (btn) { btn.disabled = false; btn.textContent = "? Analizza"; btn.className = "btn btn-primary"; }
      document.getElementById("btn-reset-mod").style.display = "none";
      const wl = parseInt(document.getElementById("mod-wl")?.value || 0);
      const ww = parseInt(document.getElementById("mod-ww")?.value || 80);
      this._loadBaseImage(AppState.assignments[mod], wl, ww);
      this._initInteractiveRois(mod);
      this._checkAllDone();
      UI.setStatus(`${mod.toUpperCase()} — analisi annullata`);
    });
  },

  _bindSliceThickness(mod, idx) {
    // Restore persisted state for this module
    const persisted = this._persistedState[mod];
    const roiState = {
      mode: "psf",
      psfPins: (persisted && persisted.psfPins) ? [...persisted.psfPins] : [],
      ramp1Points: (persisted && persisted.ramp1Points) ? [...persisted.ramp1Points] : [],
      ramp2Points: (persisted && persisted.ramp2Points) ? [...persisted.ramp2Points] : [],
    };
    // Set _roiState with required fields so _drawOverlay doesn't crash
    this._roiState = {
      module: mod,
      center: null,
      phantomRadiusPx: 0,
      rois: null,
      psfPins: roiState.psfPins,
      rampPoints: [],
      ramp1Points: roiState.ramp1Points,
      ramp2Points: roiState.ramp2Points,
      mode: roiState.mode,
    };
    const syncSharedState = () => {
      if (!this._roiState) return;
      this._roiState.mode = roiState.mode;
      this._roiState.psfPins = roiState.psfPins;
      this._roiState.ramp1Points = roiState.ramp1Points;
      this._roiState.ramp2Points = roiState.ramp2Points;
    };

    document.querySelectorAll(".mode-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".mode-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        roiState.mode = btn.dataset.mode;
        syncSharedState();
        const instr = document.getElementById("mode-instructions");
        const psfPanel = document.getElementById("psf-type-panel");
        if (roiState.mode === "psf") {
          instr.textContent = "Click per posizionare i bead pin PSF.";
          psfPanel?.style.setProperty("display", "flex");
        } else if (roiState.mode === "ramp1") {
          instr.textContent = `Rampa 1 (1.0 mm): click 2 punti. (${roiState.ramp1Points.length}/2)`;
          psfPanel?.style.setProperty("display", "none");
        } else if (roiState.mode === "ramp2") {
          instr.textContent = `Rampa 2 (0.25 mm): click 2 punti. (${roiState.ramp2Points.length}/2)`;
          psfPanel?.style.setProperty("display", "none");
        }
      });
    });

    document.getElementById("btn-clear-psf")?.addEventListener("click", () => {
      roiState.psfPins = [];
      syncSharedState();
      this._updatePlacedItems();
      this._drawSliceThicknessOverlay(roiState);
      this._scheduleAutoAnalysis(mod, () => this._buildSliceThicknessKwargs(roiState));
    });

    const overlay = document.getElementById("mod-overlay");
    if (overlay) {
      // Prevent context menu on overlay
      overlay.addEventListener("contextmenu", (e) => e.preventDefault());

      overlay.addEventListener("mousedown", (e) => {
        const [row, col] = this._eventToPixel(e);

        // Right-click or Ctrl+click = DELETE nearest item
        if (e.button === 2 || (e.button === 0 && e.ctrlKey)) {
          e.preventDefault();
          if (roiState.mode === "psf") {
            let bestIdx = -1, bestDist = 20;
            for (let i = 0; i < roiState.psfPins.length; i++) {
              const [pr, pc] = roiState.psfPins[i].rc;
              const d = Math.hypot(col - pc, row - pr);
              if (d < bestDist) { bestDist = d; bestIdx = i; }
            }
            if (bestIdx >= 0) roiState.psfPins.splice(bestIdx, 1);
          } else if (roiState.mode === "ramp1") {
            roiState.ramp1Points = [];
            document.getElementById("mode-instructions").textContent = "Rampa 1 (1.0 mm): cancellata. Click 2 punti.";
          } else if (roiState.mode === "ramp2") {
            roiState.ramp2Points = [];
            document.getElementById("mode-instructions").textContent = "Rampa 2 (0.25 mm): cancellata. Click 2 punti.";
          }
          syncSharedState();
          this._updatePlacedItems();
          this._drawSliceThicknessOverlay(roiState);
          this._scheduleAutoAnalysis(mod, () => this._buildSliceThicknessKwargs(roiState));
          return;
        }

        if (e.button !== 0) return;

        // Check if dragging existing ramp rectangle
        if (roiState.mode === "ramp1" || roiState.mode === "ramp2") {
          const targetArr = roiState.mode === "ramp2" ? roiState.ramp2Points : roiState.ramp1Points;
          if (targetArr.length >= 2) {
            const [r0, c0] = targetArr[0];
            const [r1, c1] = targetArr[1];
            const xMin = Math.min(c0, c1), xMax = Math.max(c0, c1);
            const yMin = Math.min(r0, r1), yMax = Math.max(r0, r1);
            const margin = 8;
            if (col >= xMin - margin && col <= xMax + margin && row >= yMin - margin && row <= yMax + margin) {
              roiState._rampDragging = roiState.mode;
              roiState._rampDragStart = [row, col];
              roiState._rampDragOrigPts = [targetArr[0].slice(), targetArr[1].slice()];
              e.preventDefault();
              return;
            }
          }
        }

        if (roiState.mode === "psf") {
          const pinType = document.getElementById("psf-pin-type")?.value || "bead_0.28";
          roiState.psfPins.push({ rc: [row, col], type: pinType });
        } else if (roiState.mode === "ramp1") {
          if (roiState.ramp1Points.length >= 2) roiState.ramp1Points = [];
          roiState.ramp1Points.push([row, col]);
          document.getElementById("mode-instructions").textContent =
            `Rampa 1 (1.0 mm): ${roiState.ramp1Points.length}/2 punti.${roiState.ramp1Points.length >= 2 ? " ✓" : ""}`;
        } else if (roiState.mode === "ramp2") {
          if (roiState.ramp2Points.length >= 2) roiState.ramp2Points = [];
          roiState.ramp2Points.push([row, col]);
          document.getElementById("mode-instructions").textContent =
            `Rampa 2 (0.25 mm): ${roiState.ramp2Points.length}/2 punti.${roiState.ramp2Points.length >= 2 ? " ✓" : ""}`;
        }
        syncSharedState();
        this._updatePlacedItems();
        this._drawSliceThicknessOverlay(roiState);
        // Fetch live profile after ramp placement
        if ((roiState.mode === "ramp1" && roiState.ramp1Points.length >= 2) ||
            (roiState.mode === "ramp2" && roiState.ramp2Points.length >= 2)) {
          this._fetchAndRenderRampProfiles(this._roiState);
        }
        this._scheduleAutoAnalysis(mod, () => this._buildSliceThicknessKwargs(roiState));
      });

      // Ramp drag move handler for slice thickness module
      overlay.addEventListener("mousemove", (e) => {
        if (!roiState._rampDragging) return;
        const [row, col] = this._eventToPixel(e);
        const dr = row - roiState._rampDragStart[0];
        const dc = col - roiState._rampDragStart[1];
        const targetArr = roiState._rampDragging === "ramp2" ? roiState.ramp2Points : roiState.ramp1Points;
        if (targetArr.length >= 2 && roiState._rampDragOrigPts) {
          targetArr[0] = [roiState._rampDragOrigPts[0][0] + dr, roiState._rampDragOrigPts[0][1] + dc];
          targetArr[1] = [roiState._rampDragOrigPts[1][0] + dr, roiState._rampDragOrigPts[1][1] + dc];
          syncSharedState();
          this._drawSliceThicknessOverlay(roiState);
          this._scheduleRampProfileUpdate(this._roiState);
        }
      });

      // Ramp drag end handler for slice thickness module
      overlay.addEventListener("mouseup", () => {
        if (roiState._rampDragging) {
          roiState._rampDragging = null;
          roiState._rampDragStart = null;
          roiState._rampDragOrigPts = null;
          syncSharedState();
          this._fetchAndRenderRampProfiles(this._roiState);
          this._scheduleAutoAnalysis(mod, () => this._buildSliceThicknessKwargs(roiState));
        }
      });
    }

    document.getElementById("btn-analyze-mod")?.addEventListener("click", () => {
      const kwargs = {};
      if (roiState.psfPins.length > 0) kwargs.psf_pins = roiState.psfPins;
      if (roiState.ramp1Points.length >= 2) kwargs.ramp1_rect = roiState.ramp1Points;
      if (roiState.ramp2Points.length >= 2) kwargs.ramp2_rect = roiState.ramp2Points;
      // Include bead spacing for slice thickness measurement
      const beadSpacingR1 = parseFloat(document.getElementById("bead-spacing")?.value || 1.0);
      const beadSpacingR2 = parseFloat(document.getElementById("bead-spacing-r2")?.value || 0.25);
      const beadThreshold = parseInt(document.getElementById("bead-threshold")?.value || 50) / 100.0;
      if (roiState.ramp1Points.length >= 2 || roiState.ramp2Points.length >= 2) {
        kwargs.spacing_z_r1_mm = beadSpacingR1;
        kwargs.spacing_z_r2_mm = beadSpacingR2;
        kwargs.bead_threshold = beadThreshold;
      }
      this._runAnalysis(mod, Object.keys(kwargs).length > 0 ? kwargs : null);
    });

    // Slider soglia: aggiorna label
    document.getElementById("bead-threshold")?.addEventListener("input", (e) => {
      document.getElementById("bead-threshold-val").textContent = `${e.target.value}%`;
    });

    // Reset button
    document.getElementById("btn-reset-mod")?.addEventListener("click", () => {
      delete AppState.results[mod];
      this._setTabStatus(mod, null);
      document.getElementById("mod-results-area").innerHTML = "";
      const btn = document.getElementById("btn-analyze-mod");
      if (btn) { btn.disabled = false; btn.textContent = "? Analizza"; btn.className = "btn btn-primary"; }
      document.getElementById("btn-reset-mod").style.display = "none";
      roiState.psfPins = [];
      roiState.ramp1Points = [];
      roiState.ramp2Points = [];
      // Clear persisted state and _roiState
      delete this._persistedState[mod];
      if (this._roiState) {
        this._roiState.psfPins = [];
        this._roiState.ramp1Points = [];
        this._roiState.ramp2Points = [];
      }
      this._updatePlacedItems();
      this._drawSliceThicknessOverlay(roiState);
      const wl = parseInt(document.getElementById("mod-wl")?.value || 40);
      const ww = parseInt(document.getElementById("mod-ww")?.value || 400);
      this._loadBaseImage(AppState.assignments[mod], wl, ww);
      this._checkAllDone();
      UI.setStatus(`${mod.toUpperCase()} — analisi annullata`);
    });

    // Initial overlay draw and profile fetch for persisted ramp points
    this._drawSliceThicknessOverlay(roiState);
    if (roiState.ramp1Points.length >= 2 || roiState.ramp2Points.length >= 2) {
      setTimeout(() => this._fetchAndRenderRampProfiles(this._roiState), 300);
    }
  },

  _drawSliceThicknessOverlay(roiState) {
    const overlay = document.getElementById("mod-overlay");
    const base = document.getElementById("mod-canvas");
    if (!overlay || !base) return;
    overlay.width = base.width;
    overlay.height = base.height;
    const baseRect = base.getBoundingClientRect();
    overlay.style.width = `${baseRect.width}px`;
    overlay.style.height = `${baseRect.height}px`;
    const ctx = overlay.getContext("2d");
    ctx.clearRect(0, 0, overlay.width, overlay.height);

    // Helper: text with dark stroke for readability
    const _strokeText = (text, x, y, font, color, align = "center", baseline = "bottom") => {
      ctx.save();
      ctx.font = font;
      ctx.textAlign = align;
      ctx.textBaseline = baseline;
      ctx.strokeStyle = "#000";
      ctx.lineWidth = 3;
      ctx.lineJoin = "round";
      ctx.strokeText(text, x, y);
      ctx.fillStyle = color;
      ctx.fillText(text, x, y);
      ctx.restore();
    };

    // PSF pins — small precise crosshair markers
    const _psfColors = { "bead_0.28": "#e879f9", "wire_0.05": "#fb923c", "bead_0.18": "#38bdf8" };
    const _psfLabels = { "bead_0.28": "B.28", "wire_0.05": "W.05", "bead_0.18": "B.18" };
    for (const pin of roiState.psfPins) {
      const [r, c] = pin.rc;
      const ptype = pin.type || "bead_0.28";
      const color = _psfColors[ptype] || "#e879f9";
      // Small circle — dark outline then color
      ctx.beginPath(); ctx.arc(c, r, 3.5, 0, 2 * Math.PI);
      ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.stroke();
      ctx.beginPath(); ctx.arc(c, r, 3.5, 0, 2 * Math.PI);
      ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.stroke();
      // Small cross
      ctx.beginPath();
      ctx.moveTo(c - 5, r); ctx.lineTo(c + 5, r);
      ctx.moveTo(c, r - 5); ctx.lineTo(c, r + 5);
      ctx.strokeStyle = "#000"; ctx.lineWidth = 1.5; ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(c - 5, r); ctx.lineTo(c + 5, r);
      ctx.moveTo(c, r - 5); ctx.lineTo(c, r + 5);
      ctx.strokeStyle = color; ctx.lineWidth = 0.8; ctx.stroke();
      // Label — small, offset to the right
      _strokeText(_psfLabels[ptype] || "", c + 7, r - 2, "600 7px sans-serif", color, "left", "middle");
    }

    // Ramp rectangles with dark outline
    const drawRect = (pts, color, label) => {
      if (pts.length >= 2) {
        const [r0, c0] = pts[0]; const [r1, c1] = pts[1];
        const x = Math.min(c0, c1), y = Math.min(r0, r1);
        const w = Math.abs(c1 - c0), h = Math.abs(r1 - r0);
        // Dark outline
        ctx.strokeStyle = "#000"; ctx.lineWidth = 3.5; ctx.setLineDash([]);
        ctx.strokeRect(x, y, w, h);
        // Colored dashed rect
        ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.setLineDash([5, 3]);
        ctx.strokeRect(x, y, w, h);
        ctx.setLineDash([]);
        // Label
        if (label) _strokeText(label, x + w/2, y - 4, "bold 9px sans-serif", color);
      } else if (pts.length === 1) {
        const [r, c] = pts[0];
        ctx.beginPath(); ctx.arc(c, r, 5, 0, 2 * Math.PI);
        ctx.strokeStyle = "#000"; ctx.lineWidth = 3; ctx.stroke();
        ctx.beginPath(); ctx.arc(c, r, 5, 0, 2 * Math.PI);
        ctx.fillStyle = color; ctx.fill();
      }
    };
    drawRect(roiState.ramp1Points, "#fb923c", "R1");
    drawRect(roiState.ramp2Points, "#22d3ee", "R2");
  },

  /**
   * Debounced live ramp profile update during drag.
   * Fetches profiles from the backend and re-renders the profile charts inline.
   */
  _rampProfileTimer: null,
  _scheduleRampProfileUpdate(st) {
    clearTimeout(this._rampProfileTimer);
    this._rampProfileTimer = setTimeout(() => {
      this._fetchAndRenderRampProfiles(st);
    }, 120);
  },

  async _fetchAndRenderRampProfiles(st) {
    if (!st) st = this._roiState;
    // CTP682 usa il risultato completo di /analyze anche per i grafici.
    if (!st || st.module === "ctp682") return;
    const mod = st.module;
    const threshold = parseInt(document.getElementById("bead-threshold")?.value || 50) / 100.0;
    const spacingR1 = parseFloat(document.getElementById("bead-spacing")?.value || 1.0);
    const spacingR2 = parseFloat(document.getElementById("bead-spacing-r2")?.value || 0.25);

    const ramps = [];
    if (st.ramp1Points && st.ramp1Points.length >= 2) {
      ramps.push({ idx: 1, rect: st.ramp1Points, spacing: spacingR1 });
    }
    if (st.ramp2Points && st.ramp2Points.length >= 2) {
      ramps.push({ idx: 2, rect: st.ramp2Points, spacing: spacingR2 });
    }
    if (ramps.length === 0) return;

    try {
      const results = await Promise.all(ramps.map(r =>
        API.getRampProfile(mod, r.rect, r.spacing, threshold)
      ));
      if (this._roiState !== st || this.activeTab !== mod) return;

      // Update existing chart elements or create new ones in the results area
      for (let i = 0; i < ramps.length; i++) {
        const ramp = ramps[i];
        const data = results[i];
        if (!data || !data.profile || data.profile.length < 5) continue;

        const chartEl = document.getElementById(`ramp-profile-${ramp.idx}`);
        if (chartEl) {
          // Update the data attributes and re-render the chart
          chartEl.dataset.profile = JSON.stringify(data.profile);
          chartEl.dataset.peaks = JSON.stringify(data.peaks || []);
          chartEl.dataset.bg = data.bg || 0;
          chartEl.dataset.halfmax = data.half_max || 0;
          chartEl.dataset.label = `Rampa ${ramp.idx}`;
          chartEl.dataset.spacing = ramp.spacing;
          if (data.method === "fwhm") {
            chartEl.dataset.measurement = JSON.stringify({
              width: data.thickness_mm, reason: data.reason, crossings: data.crossings,
            });
          }
        } else {
          // No existing chart element — create a temporary one in results area
          const area = document.getElementById("mod-results-area");
          if (!area) continue;
          let container = document.getElementById(`ramp-live-container-${ramp.idx}`);
          if (!container) {
            container = document.createElement("div");
            container.id = `ramp-live-container-${ramp.idx}`;
            container.style.cssText = "margin:6px 0;";
            area.appendChild(container);
          }
          container.innerHTML = `<div class="ramp-profile-chart" id="ramp-profile-${ramp.idx}"
            data-profile='${JSON.stringify(data.profile)}'
            data-peaks='${JSON.stringify(data.peaks || [])}'
            data-bg='${data.bg || 0}' data-halfmax='${data.half_max || 0}'
            data-label="Rampa ${ramp.idx}" data-spacing="${ramp.spacing}"
            style="height:130px;background:var(--bg-surface);border-radius:var(--radius-sm);padding:4px;"></div>`;
          if (data.method === "fwhm") {
            container.firstElementChild.dataset.measurement = JSON.stringify({
              width: data.thickness_mm, reason: data.reason, crossings: data.crossings,
            });
          }
        }
      }

      // Re-render profile charts
      this._renderRampProfileCharts();

      // Update live thickness display
      const thicknesses = results.map((d, i) => ({
        idx: ramps[i].idx,
        thickness: d.thickness_mm || 0,
        nAbove: d.n_above || 0,
      }));
      this._updateLiveThicknessFromProfiles(thicknesses);

    } catch (err) {
      console.warn("Ramp profile fetch error:", err);
    }
  },

  _updateLiveThicknessFromProfiles(thicknesses) {
    const rampsEl = document.getElementById("live-thickness-ramps");
    const totalEl = document.getElementById("live-thickness-total");
    if (!rampsEl && !totalEl) return;

    let r1 = 0, r2 = 0;
    for (const t of thicknesses) {
      if (t.idx === 1) r1 = t.thickness;
      if (t.idx === 2) r2 = t.thickness;
    }

    // Also read existing values from DOM for the ramp we didn't update
    if (rampsEl) {
      const parts = rampsEl.textContent.replace(" mm", "").split(" / ");
      if (r1 === 0 && parts[0]) r1 = parseFloat(parts[0]) || 0;
      if (r2 === 0 && parts[1]) r2 = parseFloat(parts[1]) || 0;
      rampsEl.textContent = `${r1.toFixed(2)} / ${r2.toFixed(2)} mm`;
    }

    if (totalEl) {
      const valid = [r1, r2].filter(v => v > 0);
      const mean = valid.length > 0 ? valid.reduce((a, b) => a + b, 0) / valid.length : 0;
      if (mean > 0) {
        this._showLiveThickness(totalEl, this.activeTab, mean);

        // Persist to AppState
        const activeMod = this.activeTab;
        if (activeMod && AppState.results[activeMod]?.results) {
          AppState.results[activeMod].results.bead_thickness_r1 = r1;
          AppState.results[activeMod].results.bead_thickness_r2 = r2;
          AppState.results[activeMod].results.meas_thickness_mm = mean;
        }
      }
    }
  },

  _updatePlacedItems() {
    const el = document.getElementById("placed-items");
    if (!el) return;
    const parts = [];
    if (this._roiState?.psfPins?.length > 0) parts.push(`PSF: ${this._roiState.psfPins.length} pin`);
    if (this._roiState?.rampPoints?.length >= 2) parts.push(`Rampa: ✓`);
    el.textContent = parts.length > 0 ? parts.join("  |  ") : "";
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // SHARED UTILITIES
  // ═══════════════════════════════════════════════════════════════════════════

  async _loadBaseImage(idx, wl, ww) {
    try {
      const resp = await API.getSliceImage(idx, wl, ww, 0); // 0 = native size
      const canvas = document.getElementById("mod-canvas");
      if (!canvas || !resp.image) return;
      const ctx = canvas.getContext("2d");
      const img = new Image();
      img.onload = () => {
        canvas.width = img.width;
        canvas.height = img.height;
        ctx.drawImage(img, 0, 0);
        // Sync overlay dimensions with base canvas display size
        const overlay = document.getElementById("mod-overlay");
        if (overlay) {
          overlay.width = img.width;
          overlay.height = img.height;
          const baseRect = canvas.getBoundingClientRect();
          overlay.style.width = `${baseRect.width}px`;
          overlay.style.height = `${baseRect.height}px`;
        }
        // Redraw overlay to match new canvas size
        if (this._roiState) this._drawOverlay();
      };
      img.src = `data:image/png;base64,${resp.image}`;
    } catch (e) {
      console.warn("Base image load error:", e);
    }
  },

  _mergeLiveSensitometryResult(resp) {
    const st = this._roiState;
    if (!st || !resp || !resp.results || !Array.isArray(st.rois)) return;

    const inserts = st.rois.map(roi => ({
      name: roi.name,
      row: Math.round(roi.row),
      col: Math.round(roi.col),
      center_rc: [Math.round(roi.row), Math.round(roi.col)],
      radius_px: roi.meas_radius_px || roi.radius_px || 4,
      mean_val: roi.mean_hu,
      mean_hu: roi.mean_hu,
      hu: roi.mean_hu,
      nominal_hu: roi.nominal_hu,
      hu_min: roi.hu_min,
      hu_max: roi.hu_max,
      passed: roi.passed,
      std_val: roi.std_hu || 0,
    }));

    resp.results.inserts = inserts;
    resp.results.n_found = inserts.length;
    resp.results.n_assigned = inserts.length;

    const pairs = inserts.filter(ins =>
      Number.isFinite(ins.mean_val) && Number.isFinite(ins.nominal_hu));
    if (pairs.length < 3) return;

    const n = pairs.length;
    const sx = pairs.reduce((s, p) => s + p.nominal_hu, 0);
    const sy = pairs.reduce((s, p) => s + p.mean_val, 0);
    const sxx = pairs.reduce((s, p) => s + p.nominal_hu * p.nominal_hu, 0);
    const sxy = pairs.reduce((s, p) => s + p.nominal_hu * p.mean_val, 0);
    const meanY = sy / n;
    const denom = n * sxx - sx * sx;
    const ssTot = pairs.reduce((s, p) => s + Math.pow(p.mean_val - meanY, 2), 0);
    if (Math.abs(denom) <= 1e-9 || ssTot <= 1e-9) return;

    const a = (n * sxy - sx * sy) / denom;
    const b = (sy - a * sx) / n;
    const ssRes = pairs.reduce((s, p) =>
      s + Math.pow(p.mean_val - (a * p.nominal_hu + b), 2), 0);
    resp.results.linearity_r2 = Math.round((1 - ssRes / ssTot) * 100000) / 100000;
    resp.results.linearity_passed = resp.results.linearity_r2 >= 0.9;
  },

  async _runAnalysis(mod, kwargs = null, options = {}) {
    const is682 = mod === "ctp682";
    const roiState = this._roiState;
    const request = is682 ? Symbol() : null;
    if (is682) {
      clearTimeout(this._autoAnalysisTimers[mod]);
      this._ctp682AnalysisRequest = request;
      this._updateThicknessSummary(this._thickness682Summary(null, "Calcolo in corso…"));
    }
    const isCurrent = () => !is682 || (this._ctp682AnalysisRequest === request
      && this.activeTab === mod && this._roiState === roiState);
    const btn = document.getElementById("btn-analyze-mod");
    if (btn) { btn.disabled = true; btn.textContent = options.auto ? "Aggiorno..." : "⏳ Analisi…"; }
    UI.setStatus(options.auto ? `Aggiornamento ${mod.toUpperCase()}...` : `Analisi ${mod.toUpperCase()}…`);

    try {
      if (is682 && !roiState?.sliceKey) throw new Error("Sezione DICOM non verificata. Ricarica la serie.");
      const resp = await API.analyzeModule(mod, kwargs, is682 ? roiState.sliceKey : undefined);
      if (!isCurrent()) return;
      if (is682 && !resp.results?.bead_ramp_data?.mode) {
        throw new Error("Versione API incompatibile. Apri Catphan con launcher.bat e ricarica la serie.");
      }
      const type = this._getModuleType(mod);
      if (type === "sensitometry" && mod !== "ctp682") this._mergeLiveSensitometryResult(resp);
      AppState.results[mod] = resp;

      // For sensitometry and slicethickness: keep interactive ROIs, don't replace with overlay image
      // For other modules: show the overlay image from analysis
      if (type !== "sensitometry" && type !== "slicethickness" && resp.overlay_image) {
        const canvas = document.getElementById("mod-canvas");
        if (canvas) {
          const ctx = canvas.getContext("2d");
          const img = new Image();
          img.onload = () => {
            canvas.width = img.width;
            canvas.height = img.height;
            ctx.drawImage(img, 0, 0);
            // Clear the interactive overlay since analysis image has its own ROIs
            const overlay = document.getElementById("mod-overlay");
            if (overlay) {
              overlay.width = img.width;
              overlay.height = img.height;
              overlay.getContext("2d").clearRect(0, 0, overlay.width, overlay.height);
            }
          };
          img.src = `data:image/png;base64,${resp.overlay_image}`;
        }
      } else if (type === "sensitometry" || type === "slicethickness") {
        // Keep interactive ROIs visible — redraw overlay after layout change
        setTimeout(() => { if (this._roiState) this._drawOverlay(); }, 100);
      }

      const area = document.getElementById("mod-results-area");
      if (area) area.innerHTML = this._renderResults(mod, resp.results);
      if (is682) this._updateThicknessSummary(this._thickness682Summary(resp.results));

      // Render bead ramp profile charts after DOM insertion
      setTimeout(() => this._renderRampProfileCharts(), 200);

      const passed = this._modulePassedOverall(resp.results);
      this._setTabStatus(mod, passed);
      if (btn) { btn.textContent = "✓ Completato"; btn.className = "btn btn-secondary"; }
      // Show reset button
      const resetBtn = document.getElementById("btn-reset-mod");
      if (resetBtn) resetBtn.style.display = "";
      UI.setStatus(`✓ ${mod.toUpperCase()} completato`);
      this._checkAllDone();

      // Se siamo in sub-sessione multi-spessore, mostra bottone "Salva e torna al report"
      if (AppState._mtSubSession) {
        const mtBtn = document.createElement("button");
        mtBtn.className = "btn btn-primary";
        mtBtn.style.cssText = "margin-top:12px;display:block;width:100%;";
        mtBtn.textContent = "✓ Salva spessore e torna al Report";
        mtBtn.addEventListener("click", () => {
          if (mod === "ctp682") {
            Step5._mtOnSubSessionComplete(AppState.results[mod] || resp);
            return;
          }
          // Leggi i valori interattivi (quelli regolati con la soglia) dal DOM
          const liveRamps = document.getElementById("live-thickness-ramps");
          const liveTotal = document.getElementById("live-thickness-total");
          if (liveRamps && liveTotal) {
            const parts = liveRamps.textContent.replace(" mm", "").split(" / ");
            const r1 = parseFloat(parts[0]) || 0;
            const r2 = parseFloat(parts[1]) || 0;
            const totalText = liveTotal.textContent; // "X.XX mm ✓" or "X.XX mm ✗"
            const totalMatch = totalText.match(/([\d.]+)/);
            const total = totalMatch ? parseFloat(totalMatch[1]) : 0;
            // Sovrascrivi i valori nel response con quelli interattivi
            const override = {
              results: {
                ...resp.results,
                bead_thickness_r1: r1,
                bead_thickness_r2: r2,
                meas_thickness_mm: total,
              }
            };
            Step5._mtOnSubSessionComplete(override);
          } else {
            Step5._mtOnSubSessionComplete(resp);
          }
        });
        area?.appendChild(mtBtn);
      }
    } catch (err) {
      if (!isCurrent()) return;
      if (is682) this._updateThicknessSummary(this._thickness682Summary(null, "Calcolo non completato"));
      if (btn) { btn.disabled = false; btn.textContent = "⚡ Riprova"; }
      document.getElementById("mod-results-area").innerHTML =
        `<div class="result-section"><p style="color:var(--accent-red)">Errore: ${err.message}</p></div>`;
      this._setTabStatus(mod, false);
      UI.setStatus(`✗ ${mod}: ${err.message}`);
    }
  },

  _setTabStatus(mod, passed) {
    const btn = document.querySelector(`.tab-btn[data-module="${mod}"]`);
    if (btn) {
      const s = btn.querySelector(".tab-status");
      if (s) {
        if (passed === null || passed === undefined) s.className = "tab-status pending";
        else s.className = `tab-status ${passed ? "pass" : "fail"}`;
      }
    }
  },

  _checkAllDone() {
    const modules = AppState.moduleOrder.filter(m => m in AppState.assignments);
    const done = modules.filter(m => m in AppState.results).length;
    // Report button always visible — user can generate report at any time
    UI.show("btn-go-report");
    if (done >= modules.length) {
      document.getElementById("analysis-title").textContent = "✓ Analisi Completata";
    } else {
      document.getElementById("analysis-title").textContent = `Analisi (${done}/${modules.length})`;
    }
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // RESULT RENDERERS
  // ═══════════════════════════════════════════════════════════════════════════

  _renderResults(mod, r) {
    const type = this._getModuleType(mod);
    if (type === "sensitometry") return this._renderSensitometry(r, mod);
    if (type === "uniformity") return this._renderUniformity(r);
    if (type === "lowcontrast") return this._renderLowContrast(r);
    if (mod === "ctp591") return this._renderCtp591(r);
    return `<pre style="font-size:10px;color:var(--text-muted);max-height:250px;overflow:auto;">
      ${JSON.stringify(r, null, 2)}</pre>`;
  },

  _nominalSliceThickness(mod) {
    const value = AppState.slices[AppState.assignments[mod]]?.thickness;
    return Number.isFinite(value) && value > 0 ? value : null;
  },

  _renderNominalThickness(mod) {
    const nominal = this._nominalSliceThickness(mod);
    return `<div class="summary-row info">
      <span class="summary-label">Spessore nominale (DICOM)</span>
      <span class="summary-value">${nominal === null ? "Non disponibile" : `${UI.fmt(nominal, 2)} mm`}</span>
    </div>`;
  },

  _showLiveThickness(element, mod, measured) {
    const nominal = this._nominalSliceThickness(mod);
    const tolerance = nominal <= 5 ? 1.0 : nominal <= 10 ? 1.5 : 2.0;
    const passed = nominal === null ? null : Math.abs(measured - nominal) <= tolerance;
    const mark = passed === null ? "" : passed ? " ✓" : " ✗";
    element.textContent = `${UI.fmt(measured, 2)} mm${mark}`;
    const row = element.closest(".summary-row");
    row?.classList.toggle("pass", passed === true);
    row?.classList.toggle("fail", passed === false);
    row?.classList.toggle("info", passed === null);
  },

  _updateThicknessSummary(html) {
    const summary = document.getElementById("ctp682-thickness-summary");
    if (summary) summary.innerHTML = html;
  },

  _thickness682Summary(result, pending = "Da calcolare") {
    const data = result?.bead_ramp_data || {};
    const nominal = result?.thickness_nominal_mm ?? this._nominalSliceThickness("ctp682");
    const width = value => value > 0 ? `${UI.fmt(value, 2)} mm` : "Non misurabile";
    const ramps = [result?.bead_thickness_r1, result?.bead_thickness_r2];
    const valid = ramps.filter(value => value > 0).length;
    const automatic = data.mode === "automatic";
    const rampPrefix = automatic ? "F" : "R";
    const mode = data.mode === "manual" ? "ROI manuali"
      : data.adjusted ? "Rampe fini riposizionate" : "Rampe fini automatiche";
    const source = result?.thickness_method === "FWHM filo" ? "FWHM filo"
      : valid === 1 ? `${mode} · solo ${rampPrefix}${ramps[0] > 0 ? 1 : 2}` : mode;
    const detail = data.mode === "manual" || data.mode === "automatic"
      ? ramps.map((value, i) => `<span><b>${rampPrefix}${i + 1}</b> ${width(value)}${value > 0
        ? "" : ` · ${data[`ramp${i + 1}_reason`] || (data.mode === "manual" ? "ROI non definita" : "Profilo non disponibile")}`}</span>`).join("")
      : "";
    const comparison = data.automatic_comparison;
    return `<div class="thickness-summary-values">
      <span>Nominale DICOM <b>${nominal > 0 ? width(nominal) : "Non disponibile"}</b></span>
      <span>Misurato <b>${result ? width(result.meas_thickness_mm) : pending}</b>${result ? ` · ${source}` : ""}</span>
      </div>
      ${detail ? `<div class="thickness-summary-values">${detail}</div>` : ""}
      ${comparison ? `<div>Confronto automatico <b>${width(comparison.mean_thickness)}</b>
        · F1 ${width(comparison.ramp1_thickness)} · F2 ${width(comparison.ramp2_thickness)}</div>` : ""}`;
  },

  _renderSensitometry(r, mod = this.activeTab) {
    let html = "";
    const is682 = r.insert_ranges_passed !== undefined;
    if (r.inserts && r.inserts.length > 0) {
      html += `<div class="result-section"><h4>Inserti HU${is682 ? ` · ${UI.huProfileLabel(r.hu_profile)}` : ""}</h4>
        <table class="sensitometry-table"><thead><tr>
          <th>Materiale</th><th>Misurato</th><th>Nominale</th>
          ${is682 ? "<th>Δ dal range (HU)</th><th>Range HU</th>" : "<th>Δ</th>"}<th>Esito</th>
        </tr></thead><tbody>`;
      for (const ins of r.inserts) {
        const d = (ins.mean_val||0) - (ins.nominal_hu||0);
        // Color based on pass/fail status (uses manual range [hu_min, hu_max])
        const cls = ins.passed === true ? "ok" : ins.passed === false ? "bad" : "warn";
        html += `<tr><td class="material-name">${ins.name||"—"}</td>
          <td class="hu-value">${UI.fmt(ins.mean_val,1)}</td>
          <td class="hu-nominal">${UI.fmt(ins.nominal_hu,0)}</td>
          <td class="delta ${cls}">${is682 ? UI.fmtHuRangeDelta(ins) : (d >= 0 ? "+" : "") + UI.fmt(d,1)}</td>
          ${is682 ? `<td>[${ins.hu_min}, ${ins.hu_max}]</td>` : ""}
          <td>${is682 ? UI.huRangeStatus(ins.passed) : UI.passIcon(ins.passed)}</td></tr>`;
      }
      html += `</tbody></table>
        <div id="chart-linearity"></div></div>`;
    }
    if (r.linearity_r2 !== undefined)
      html += `<div class="summary-row info"><span class="summary-label">Linearità R²</span>
        <span class="summary-value">${UI.fmt(r.linearity_r2,5)}</span></div>`;

    if (!is682) html += this._renderNominalThickness(mod);
    if (!is682 && r.meas_thickness_mm) {
      const nominal = this._nominalSliceThickness(mod);
      const measured = r.meas_thickness_mm > 0;
      const status = !measured || nominal === null ? "info" : r.thickness_passed ? "pass" : "fail";
      const mark = !measured || nominal === null ? "" : r.thickness_passed ? " ✓" : " ✗";
      const value = measured ? `${UI.fmt(r.meas_thickness_mm, 2)} mm${mark}` : "Non misurabile";
      html += `<div class="summary-row ${status}">
        <span class="summary-label">Spessore misurato${measured && r.thickness_method ? ` (${r.thickness_method})` : ""}</span>
        <span class="summary-value" id="live-thickness-total">${value}</span></div>`;
    }
    if (!is682 && (r.bead_thickness_r1 || r.bead_thickness_r2))
      html += `<div class="summary-row info" style="font-size:10px;opacity:0.7;">
        <span class="summary-label">Bead Ramp 1 / Ramp 2</span>
        <span class="summary-value" id="live-thickness-ramps">${UI.fmt(r.bead_thickness_r1,2)} / ${UI.fmt(r.bead_thickness_r2,2)} mm</span></div>`;

    // ── Grafici profilo rampe bead ──
    if (r.bead_ramp_data) {
      const bd = r.bead_ramp_data;
      const spacings = [
        parseFloat(document.getElementById("bead-spacing")?.value || 1.0),
        parseFloat(document.getElementById("bead-spacing-r2")?.value || 0.25)
      ];
      for (let ri = 1; ri <= 2; ri++) {
        const profile = bd[`ramp${ri}_profile`];
        const peaks = bd[`ramp${ri}_peaks`];  // ALL peaks (not just above threshold)
        const bg = bd[`ramp${ri}_bg`] || 0;
        const halfMax = bd[`ramp${ri}_half_max`] || 0;
        const sp = bd[`ramp${ri}_spacing`] || spacings[ri-1] || 1.0;
        if (profile && profile.length > 5) {
          html += `<div class="ramp-profile-chart" id="ramp-profile-${ri}"
            data-profile='${JSON.stringify(profile)}'
            data-peaks='${JSON.stringify(peaks || [])}'
            data-bg='${bg}' data-halfmax='${halfMax}'
            data-label="${bd.mode === "automatic" ? `Rampa fine F${ri}` : `Rampa R${ri}`}" data-spacing="${sp}"
            ${is682 ? `data-measurement='${JSON.stringify({
              width: bd[`ramp${ri}_thickness`], reason: bd[`ramp${ri}_reason`],
              crossings: bd[`ramp${ri}_crossings`],
            })}'` : ""}
            style="height:130px;margin:6px 0;background:var(--bg-surface);border-radius:var(--radius-sm);padding:4px;"></div>`;
        }
      }
    }

    // ── Riferimenti sotto ──
    if (r.pixel_spacing_mm) {
      html += `<div style="margin-top:8px;padding:8px;background:var(--bg-surface);border-radius:var(--radius);font-size:11px;color:var(--text-muted);">
        <div style="display:flex;justify-content:space-between;"><span>Pixel Spacing (DICOM)</span><span>${UI.fmt(r.pixel_spacing_mm,4)} mm</span></div>
      </div>`;
    }

    if (r.effective_kev)
      html += `<div class="summary-row info"><span class="summary-label">Energia efficace</span>
        <span class="summary-value">${r.effective_kev} keV (R²=${UI.fmt(r.eff_r_squared,4)})</span></div>`;
    if (r.psf_mtf_50 || r.psf_mtf50)
      html += `<div class="summary-row info"><span class="summary-label">MTF50 (PSF)</span>
        <span class="summary-value">${UI.fmt(r.psf_mtf_50||r.psf_mtf50,2)} lp/cm</span></div>`;
    if (r.psf_mtf_10 || r.psf_mtf10)
      html += `<div class="summary-row info"><span class="summary-label">MTF10 (PSF)</span>
        <span class="summary-value">${UI.fmt(r.psf_mtf_10||r.psf_mtf10,2)} lp/cm</span></div>`;
    html += `<div id="chart-mtf-psf"></div>`;

    // Render charts after DOM update
    setTimeout(() => {
      if (r.inserts && r.inserts.length > 0) {
        const chart = Charts.linearityChart({ inserts: r.inserts }, {
          r2: r.linearity_r2, materialRanges: r.insert_ranges_passed !== undefined,
        });
        if (chart) document.getElementById("chart-linearity")?.appendChild(chart);
      }
      if ((r.psf_mtf_freq || r.psf_mtf_values) && (r.psf_mtf_50 || r.psf_mtf50)) {
        const chart = Charts.mtfChart({
          freq: r.psf_mtf_freq || [], mtf: r.psf_mtf_values || [],
          mtf50: r.psf_mtf_50 || r.psf_mtf50 || 0,
          mtf10: r.psf_mtf_10 || r.psf_mtf10 || 0,
          perType: r.psf_mtf_per_type,
        }, { freqUnit: "lp/cm", wireColor: r.insert_ranges_passed !== undefined ? "#facc15" : undefined });
        if (chart) document.getElementById("chart-mtf-psf")?.appendChild(chart);

        // Per-type MTF table (if available)
        if (r.psf_mtf_per_type && Object.keys(r.psf_mtf_per_type).length > 0) {
          const typeLabels = { "bead_0.28": "Bead 0.28 mm (W)", "wire_0.05": "Wire 0.05 mm (W)", "bead_0.18": "Bead 0.18 mm (W)" };
          let tbl = `<table class="result-table" style="font-size:10px;margin-top:8px;">
            <thead><tr><th>Tipo</th><th>MTF 50%</th><th>MTF 10%</th><th>MTF 2%</th></tr></thead><tbody>`;
          for (const [ptype, data] of Object.entries(r.psf_mtf_per_type)) {
            tbl += `<tr><td>${typeLabels[ptype]||ptype}</td>
              <td>${UI.fmt(data.mtf_50,2)} lp/cm</td>
              <td>${UI.fmt(data.mtf_10,2)} lp/cm</td>
              <td>${UI.fmt(data.mtf_02,2)} lp/cm</td></tr>`;
          }
          tbl += `</tbody></table>`;
          const container = document.getElementById("chart-mtf-psf");
          if (container) {
            const div = document.createElement("div");
            div.innerHTML = tbl;
            container.appendChild(div);
          }
        }
      }
    }, 50);

    return html || '<p class="text-muted">Nessun risultato</p>';
  },

  _renderUniformity(r) {
    let html = `<div class="result-section"><h4>Uniformità</h4>
      <div class="summary-row ${r.passed?'pass':'fail'}">
        <span class="summary-label">Uniformity Index</span>
        <span class="summary-value">${UI.fmt(r.uniformity_index,2)} HU</span></div>
      <div class="summary-row info">
        <span class="summary-label">INU</span>
        <span class="summary-value">${UI.fmt(r.integral_non_uniformity,4)}</span></div>`;
    if (r.noise_mean !== undefined)
      html += `<div class="summary-row ${r.noise_passed?'pass':'fail'}">
        <span class="summary-label">Rumore σ</span>
        <span class="summary-value">${UI.fmt(r.noise_mean,2)} HU</span></div>`;
    for (const name of ["roi_center","roi_top","roi_bottom","roi_left","roi_right"]) {
      const roi = r[name];
      if (roi) html += `<div class="summary-row info">
        <span class="summary-label">${roi.name||name}</span>
        <span class="summary-value">${UI.fmt(roi.mean_val,1)} ± ${UI.fmt(roi.std_val,1)} HU</span></div>`;
    }
    html += `<div id="chart-deviations"></div>`;
    html += `<div id="chart-nps"></div>`;
    html += `<div id="chart-profiles"></div>`;
    html += `</div>`;

    // Render charts after DOM update
    setTimeout(() => {
      // Deviation bar chart
      if (r.dev_top !== undefined) {
        const chart = Charts.deviationBarChart({
          labels: ["Top", "Bottom", "Left", "Right"],
          values: [r.dev_top||0, r.dev_bottom||0, r.dev_left||0, r.dev_right||0],
          tolerance: 5.0,
        });
        if (chart) document.getElementById("chart-deviations")?.appendChild(chart);
      }
      // NPS chart
      if (r.nps_freq && r.nps_values && r.nps_freq.length > 2) {
        const chart = Charts.npsChart({
          freq: r.nps_freq, nps: r.nps_values,
          nyquist: r.pixel_spacing_mm ? 0.5 / r.pixel_spacing_mm : null,
        });
        if (chart) document.getElementById("chart-nps")?.appendChild(chart);
      }
      // Profile charts (horizontal + vertical)
      if (r.profile_h && r.profile_v && r.profile_mm) {
        const profContainer = document.getElementById("chart-profiles");
        if (profContainer && r.profile_h.length > 5) {
          const chart = Charts.profileChart({
            profiles: [
              { values: r.profile_h, label: "Orizzontale", color: Charts.COLORS.blue },
              { values: r.profile_v, label: "Verticale", color: Charts.COLORS.orange },
            ],
            xMm: r.profile_mm,
            tolerance: 5.0,
            centerVal: r.roi_center?.mean_val || 0,
          }, { title: `Profili diametrali — UI(profilo) = ${UI.fmt(r.profile_ui, 2)} HU` });
          if (chart) profContainer.appendChild(chart);
        }
      }
    }, 50);

    return html;
  },

  _renderLowContrast(r) {
    let html = `<div class="result-section"><h4>Low Contrast</h4>`;
    if (r.n_visible !== undefined)
      html += `<div class="summary-row ${r.passed?'pass':'fail'}">
        <span class="summary-label">Target visibili</span>
        <span class="summary-value">${r.n_visible} / ${r.n_total||"?"}</span></div>`;
    if (r.rois && r.rois.length > 0) {
      html += `<div class="lc-grid" style="margin-top:8px;">`;
      for (const roi of r.rois.slice(0, 24)) {
        const vis = (roi.cnr||0) >= 1.0;
        html += `<div class="lc-item ${vis?'visible':'not-visible'}">
          <div class="lc-name">${roi.name||"—"}</div>
          <div class="lc-cnr">CNR ${UI.fmt(roi.cnr,2)}</div></div>`;
      }
      html += `</div>`;
      html += `<div id="chart-cnr"></div>`;
    }
    html += `</div>`;

    // Render CNR chart
    setTimeout(() => {
      if (r.rois && r.rois.length > 0) {
        const groups = {};
        for (const roi of r.rois) {
          const c = roi.nominal_contrast || (roi.name?.includes("1%") ? 1.0 : roi.name?.includes("05%") ? 0.5 : 0.3);
          if (!groups[c]) groups[c] = [];
          const dMatch = roi.name?.match(/(\d+)mm/);
          const d_mm = dMatch ? parseFloat(dMatch[1]) : 5;
          groups[c].push({ d_mm, cnr: roi.cnr || 0 });
        }
        const colors = { "1": "#60a5fa", "0.5": "#22c55e", "0.3": "#fbbf24" };
        const series = Object.entries(groups).map(([c, pts]) => ({
          label: `${c}%`, color: colors[c] || "#94a3b8", points: pts,
        }));
        const chart = Charts.cnrChart({ series, threshold: 1.0 });
        if (chart) document.getElementById("chart-cnr")?.appendChild(chart);
      }
    }, 50);

    return html;
  },

  _renderCtp591(r) {
    let html = `<div class="result-section"><h4>CTP591 — Risultati</h4>`;

    // PSF/MTF section
    if (r.psf_mtf50 || r.psf_mtf_50) {
      const mtf50 = r.psf_mtf50 || r.psf_mtf_50 || 0;
      const mtf10 = r.psf_mtf10 || r.psf_mtf_10 || 0;
      const mtf02 = r.psf_mtf02 || r.psf_mtf_02 || 0;
      const passed = r.psf_passed;

      html += `<h5 style="color:var(--accent-blue);margin:8px 0 4px;">PSF / MTF</h5>`;
      html += `<table class="report-summary-table" style="font-size:11px;">
        <tr><td>MTF 50%</td><td style="font-weight:700;color:var(--accent-yellow);">${UI.fmt(mtf50,2)} lp/cm</td></tr>
        <tr><td>MTF 10%</td><td>${UI.fmt(mtf10,2)} lp/cm</td></tr>
        <tr><td>MTF 2%</td><td>${UI.fmt(mtf02,2)} lp/cm</td></tr>
        <tr><td>Esito</td><td style="color:${passed ? 'var(--accent-green)' : 'var(--accent-red)'};">${passed ? '✓ PASS' : '✗ FAIL'}</td></tr>
      </table>`;
      html += `<div id="chart-mtf-591"></div>`;

      // Per-type breakdown
      if (r.psf_mtf_per_type && Object.keys(r.psf_mtf_per_type).length > 0) {
        html += `<table class="result-table" style="font-size:10px;margin-top:6px;">
          <thead><tr><th>Tipo pin</th><th>MTF50</th><th>MTF10</th><th>MTF2%</th></tr></thead><tbody>`;
        for (const [ptype, data] of Object.entries(r.psf_mtf_per_type)) {
          html += `<tr><td>${ptype}</td>
            <td>${UI.fmt(data.mtf_50,3)}</td>
            <td>${UI.fmt(data.mtf_10,3)}</td>
            <td>${UI.fmt(data.mtf_02,3)}</td></tr>`;
        }
        html += `</tbody></table>`;
      }
    }

    // Slice thickness section
    if (r.thickness_measured_mm || r.meas_thickness_mm) {
      const measured = r.thickness_measured_mm || r.meas_thickness_mm || 0;
      const nominal = r.thickness_nominal_mm || 0;
      const delta_pct = r.thickness_delta_pct || 0;
      const passed = r.thickness_passed;

      html += `<h5 style="color:var(--accent-orange);margin:12px 0 4px;">Slice Thickness</h5>`;
      html += `<table class="report-summary-table" style="font-size:11px;">
        <tr><td>Nominale</td><td>${UI.fmt(nominal,2)} mm</td></tr>
        <tr><td>Misurato</td><td style="font-weight:700;">${UI.fmt(measured,2)} mm</td></tr>
        <tr><td>Deviazione</td><td>${UI.fmt(delta_pct,1)}%</td></tr>
        <tr><td>Esito</td><td style="color:${passed ? 'var(--accent-green)' : 'var(--accent-red)'};">${passed ? '✓ PASS' : '✗ FAIL'}</td></tr>
      </table>`;

      // Per-ramp detail
      if (r.thickness_ramp1_mm || r.bead_thickness_r1) {
        const r1 = r.thickness_ramp1_mm || r.bead_thickness_r1 || 0;
        const r2 = r.thickness_ramp2_mm || r.bead_thickness_r2 || 0;
        html += `<div style="font-size:10px;color:var(--text-muted);margin-top:4px;">
          Rampa 1: ${UI.fmt(r1,2)} mm | Rampa 2: ${UI.fmt(r2,2)} mm</div>`;
      }
    }

    if (!r.psf_mtf50 && !r.psf_mtf_50 && !r.thickness_measured_mm && !r.meas_thickness_mm) {
      html += `<p class="text-muted">Nessun pin/rampa fornito. Posiziona almeno un bead pin o definisci le rampe.</p>`;
    }

    html += `</div>`;

    // Render MTF chart for CTP591
    setTimeout(() => {
      if (r.psf_freq && r.psf_mtf && r.psf_freq.length > 2) {
        const chart = Charts.mtfChart({
          freq: r.psf_freq, mtf: r.psf_mtf,
          mtf50: r.psf_mtf50 || r.psf_mtf_50 || 0,
          mtf10: r.psf_mtf10 || r.psf_mtf_10 || 0,
          perType: r.psf_mtf_per_type,
        });
        if (chart) document.getElementById("chart-mtf-591")?.appendChild(chart);
      }
    }, 50);

    return html;
  },

  _modulePassedOverall(r) {
    if (!r) return false;
    if (r.insert_ranges_passed === false) return false;
    if (r.linearity_passed !== undefined) return r.linearity_passed;
    if (r.passed !== undefined) return r.passed;
    if (r.max_visible_lp_cm !== undefined) return true;
    return true;
  },

  /**
   * Renders line plots for bead ramp profiles (inline Canvas) with draggable threshold.
   * Called after analysis results are inserted into DOM.
   */
  _renderRampProfileCharts() {
    const charts = document.querySelectorAll(".ramp-profile-chart");
    console.log("[RAMP CHARTS] Found", charts.length, "chart elements");
    charts.forEach(el => {
      try {
        const profile = JSON.parse(el.dataset.profile || "[]");
        const allPeaks = JSON.parse(el.dataset.peaks || "[]");
        const bg = parseFloat(el.dataset.bg || "0");
        const halfMax = parseFloat(el.dataset.halfmax || "0");
        const label = el.dataset.label || "";
        const spacing = parseFloat(el.dataset.spacing || "1.0");
        const measurement = el.dataset.measurement ? JSON.parse(el.dataset.measurement) : null;

        if (profile.length < 5) return;

        // Forza dimensioni se l'elemento non ha ancora larghezza
        const elWidth = el.clientWidth || el.offsetWidth || 400;
        const elHeight = el.clientHeight || el.offsetHeight || 130;

        const canvas = document.createElement("canvas");
        canvas.width = elWidth;
        canvas.height = elHeight;
        canvas.style.width = "100%";
        canvas.style.height = "100%";
        if (!measurement) canvas.style.cursor = "ns-resize";
        el.innerHTML = "";
        el.appendChild(canvas);

        const ctx = canvas.getContext("2d");
        const w = canvas.width;
        const h = canvas.height;
        const n = profile.length;

        // Profilo netto
        const profNet = profile.map(v => Math.max(0, v - bg));
        const peakMax = Math.max(...profNet);

        // Stato locale: soglia mobile
        let thresholdPct = 0.5; // default 50%
        const resultLabel = document.createElement("div");
        resultLabel.style.cssText = "font-size:11px;color:var(--accent-green);font-weight:600;margin-top:2px;text-align:center;";
        el.appendChild(resultLabel);

        function draw() {
          const margin = { top: 16, bottom: 4, left: 4, right: 4 };
          const plotW = w - margin.left - margin.right;
          const plotH = h - margin.top - margin.bottom;
          const pMin = Math.min(...profile);
          const pMax = Math.max(...profile);
          const range = pMax - pMin || 1;
          const xScale = (i) => margin.left + (i / (n - 1)) * plotW;
          const yScale = (v) => margin.top + plotH - ((v - pMin) / range) * plotH;

          ctx.clearRect(0, 0, w, h);

          // Baseline
          ctx.strokeStyle = "rgba(100,116,139,0.5)";
          ctx.setLineDash([3, 3]);
          ctx.beginPath();
          ctx.moveTo(margin.left, yScale(bg));
          ctx.lineTo(w - margin.right, yScale(bg));
          ctx.stroke();
          ctx.setLineDash([]);

          // Threshold line (draggable)
          const threshAbs = measurement ? halfMax : bg + peakMax * thresholdPct;
          ctx.strokeStyle = "rgba(251,146,60,0.9)";
          ctx.lineWidth = 2;
          ctx.setLineDash([5, 3]);
          ctx.beginPath();
          ctx.moveTo(margin.left, yScale(threshAbs));
          ctx.lineTo(w - margin.right, yScale(threshAbs));
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.lineWidth = 1;

          // Profile line
          ctx.strokeStyle = "#3b82f6";
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          for (let i = 0; i < n; i++) {
            const x = xScale(i);
            const y = yScale(profile[i]);
            if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          }
          ctx.stroke();
          ctx.lineWidth = 1;

          // Peak markers — only those above threshold
          let nAbove = 0;
          for (const pi of allPeaks) {
            if (pi >= 0 && pi < n) {
              const amp = profNet[pi];
              const above = amp >= peakMax * thresholdPct;
              if (above) nAbove++;
              ctx.fillStyle = above ? "#ef4444" : "rgba(239,68,68,0.25)";
              ctx.beginPath();
              ctx.arc(xScale(pi), yScale(profile[pi]), above ? 4 : 2, 0, Math.PI * 2);
              ctx.fill();
            }
          }

          if (measurement) {
            if (measurement.crossings) {
              const [left, right] = measurement.crossings;
              ctx.strokeStyle = "#22c55e";
              ctx.lineWidth = 2;
              ctx.beginPath();
              ctx.moveTo(xScale(left), yScale(threshAbs));
              ctx.lineTo(xScale(right), yScale(threshAbs));
              ctx.stroke();
            }
            ctx.fillStyle = "#94a3b8";
            ctx.font = "10px sans-serif";
            ctx.fillText(`${label} · passo Z ${spacing} mm · FWHM 50%`, 6, 12);
            resultLabel.textContent = measurement.width > 0
              ? `${UI.fmt(measurement.width, 2)} mm`
              : measurement.reason || "Spessore non misurabile";
            return;
          }

          // Label + thickness calculation
          const thickness = (nAbove * spacing).toFixed(2);
          ctx.fillStyle = "#94a3b8";
          ctx.font = "10px sans-serif";
          ctx.fillText(`${label}: ${nAbove} bead × ${spacing}mm = ${thickness}mm  [soglia ${Math.round(thresholdPct*100)}%]`, 6, 12);
          resultLabel.textContent = `→ ${thickness} mm`;

          // Aggiorna i valori nel pannello risultati in tempo reale
          const rampIdx = label.includes("1") ? "1" : "2";

          // Aggiorna "Bead Ramp 1 / Ramp 2" nella card
          const rampsEl = document.getElementById("live-thickness-ramps");
          if (rampsEl) {
            // Leggi l'altro valore dal DOM
            const currentText = rampsEl.textContent; // "X.XX / Y.YY mm"
            const parts = currentText.replace(" mm", "").split(" / ");
            if (rampIdx === "1") parts[0] = thickness;
            else parts[1] = thickness;
            rampsEl.textContent = `${parts[0]} / ${parts[1]} mm`;

            // Aggiorna anche "Spessore misurato" (media delle due rampe valide)
            const v1 = parseFloat(parts[0]) || 0;
            const v2 = parseFloat(parts[1]) || 0;
            const valid = [v1, v2].filter(v => v > 0);
            const mean = valid.length > 0 ? (valid.reduce((a, b) => a + b, 0) / valid.length) : 0;
            const totalEl = document.getElementById("live-thickness-total");
            if (totalEl && mean > 0) {
              Step4._showLiveThickness(totalEl, Step4.activeTab, mean);
            }

            // Aggiorna AppState.results per persistenza tra step
            const activeMod = Step4.activeTab;
            if (activeMod && AppState.results[activeMod]?.results) {
              AppState.results[activeMod].results.bead_thickness_r1 = v1;
              AppState.results[activeMod].results.bead_thickness_r2 = v2;
              if (mean > 0) AppState.results[activeMod].results.meas_thickness_mm = mean;
            }
          }
        }

        draw();
        if (measurement) return;

        // Drag threshold: mousedown on canvas → track vertical movement
        let dragging = false;
        canvas.addEventListener("mousedown", (e) => { dragging = true; });
        canvas.addEventListener("mousemove", (e) => {
          if (!dragging) return;
          const rect = canvas.getBoundingClientRect();
          const y = e.clientY - rect.top;
          const margin = { top: 16, bottom: 4 };
          const plotH = h - margin.top - margin.bottom;
          // y → value in profile space
          const pMin = Math.min(...profile);
          const pMax = Math.max(...profile);
          const range = pMax - pMin || 1;
          const val = pMin + (1 - (y - margin.top) / plotH) * range;
          // Convert to threshold percentage
          const netVal = val - bg;
          const newPct = Math.max(0.05, Math.min(0.95, netVal / peakMax));
          thresholdPct = newPct;
          draw();
          // Update slider if present
          const slider = document.getElementById("bead-threshold");
          if (slider) {
            slider.value = Math.round(newPct * 100);
            const valSpan = document.getElementById("bead-threshold-val");
            if (valSpan) valSpan.textContent = `${Math.round(newPct*100)}%`;
          }
        });
        canvas.addEventListener("mouseup", () => { dragging = false; });
        canvas.addEventListener("mouseleave", () => { dragging = false; });

        // Listen to slider changes too
        const slider = document.getElementById("bead-threshold");
        if (slider) {
          slider.addEventListener("input", () => {
            thresholdPct = parseInt(slider.value) / 100;
            draw();
          });
        }

      } catch (e) {
        console.warn("Ramp profile chart error:", e);
      }
    });
  },
};
