/**
 * step5-report.js — Step 5: Full report with HTML generation, DB save,
 * module exclusion, and detailed per-module results.
 */
"use strict";

const Step5 = {
  excludedModules: new Set(),
  /** Per-parameter overrides: { "mod.paramKey": { excluded: bool, value: string|null } } */
  paramOverrides: {},

  init() {
    document.getElementById("btn-new-analysis").addEventListener("click", () => {
      AppState.reset();
      UI.showStep(1);
      UI.setStatus("Pronto per una nuova analisi");
      UI.setPhantomBadge("—");
    });

    document.getElementById("btn-export-pdf").addEventListener("click", () => {
      this.generateHtmlReport();
    });
  },

  setup() {
    this.excludedModules.clear();
    this.paramOverrides = {};
    this.renderReport();
  },

  /**
   * Helper: creates a kv-item with an exclude checkbox and optionally editable value.
   * @param {string} mod - module key (e.g. "ctp682")
   * @param {string} paramKey - unique param identifier within the module
   * @param {string} label - display label
   * @param {string} displayValue - formatted value to show
   * @param {object} opts - { editable: bool, rawValue: string|number, suffix: string }
   */
  _kvItemEditable(mod, paramKey, label, displayValue, opts = {}) {
    const fullKey = `${mod}.${paramKey}`;
    const override = this.paramOverrides[fullKey];
    const excluded = override?.excluded || false;
    const editedVal = override?.value;
    const editable = opts.editable !== false;
    const suffix = opts.suffix || "";
    const rawVal = editedVal !== undefined && editedVal !== null ? editedVal : (opts.rawValue ?? displayValue);

    const excludedClass = excluded ? " kv-excluded" : "";
    const checkedAttr = excluded ? "" : "checked";

    if (editable) {
      return `<div class="kv-item kv-item-interactive${excludedClass}" data-param="${fullKey}">
        <div class="kv-item-toolbar">
          <input type="checkbox" class="param-include-chk" data-param="${fullKey}" ${checkedAttr} title="Includi nel report" />
        </div>
        <span class="kv-lbl">${label}</span>
        <span class="kv-val">
          <input type="text" class="param-edit-input" data-param="${fullKey}" value="${rawVal}" title="Modifica valore" />${suffix ? `<span class="kv-suffix">${suffix}</span>` : ""}
        </span>
      </div>`;
    } else {
      return `<div class="kv-item kv-item-interactive${excludedClass}" data-param="${fullKey}">
        <div class="kv-item-toolbar">
          <input type="checkbox" class="param-include-chk" data-param="${fullKey}" ${checkedAttr} title="Includi nel report" />
        </div>
        <span class="kv-lbl">${label}</span>
        <span class="kv-val">${displayValue}${suffix ? `<span class="kv-suffix">${suffix}</span>` : ""}</span>
      </div>`;
    }
  },

  /** Bind event listeners for param checkboxes and edit inputs after DOM render */
  _bindParamControls() {
    document.querySelectorAll(".param-include-chk").forEach(chk => {
      chk.addEventListener("change", () => {
        const key = chk.dataset.param;
        if (!this.paramOverrides[key]) this.paramOverrides[key] = {};
        this.paramOverrides[key].excluded = !chk.checked;
        const item = chk.closest(".kv-item-interactive");
        if (item) item.classList.toggle("kv-excluded", !chk.checked);
      });
    });
    document.querySelectorAll(".param-edit-input").forEach(inp => {
      inp.addEventListener("change", () => {
        const key = inp.dataset.param;
        if (!this.paramOverrides[key]) this.paramOverrides[key] = {};
        this.paramOverrides[key].value = inp.value;
        inp.classList.add("param-edited");
      });
    });
    // Also bind insert row checkboxes
    document.querySelectorAll(".insert-include-chk").forEach(chk => {
      chk.addEventListener("change", () => {
        const key = chk.dataset.param;
        if (!this.paramOverrides[key]) this.paramOverrides[key] = {};
        this.paramOverrides[key].excluded = !chk.checked;
        const row = chk.closest("tr");
        if (row) row.classList.toggle("row-excluded", !chk.checked);
      });
    });
  },

  renderReport() {
    const container = document.getElementById("report-container");
    container.innerHTML = "";

    // ── Header card ──────────────────────────────────────────────────────
    const headerCard = this._createCard("grid-column: 1 / -1;");
    const hospital = AppState.hospital || "mauriziano";
    const logoFile = hospital === "sanluigi" ? "logoSanLuigiOrbassano.png" : "logo-mauriziano.jpg";
    const logoLabel = hospital === "sanluigi" ? "A.O.U. San Luigi Gonzaga · Orbassano" : "A.O. Ospedale Mauriziano · Torino";
    const sciLabel = "S.C.I. Fisica Sanitaria";
    headerCard.innerHTML = `
      <div class="report-card-header">
        <div style="display:flex;align-items:center;gap:12px;">
          <img src="../${logoFile}" alt="Logo" style="height:44px;border-radius:4px;" onerror="this.style.display='none'" />
          <div>
            <div style="font-size:10px;color:var(--text-muted);">${sciLabel}</div>
            <h3>Report QC — ${AppState.phantomModel}</h3>
            <div style="font-size:10px;color:var(--text-muted);">${logoLabel}</div>
          </div>
        </div>
        <span class="status-badge ${this._overallPassed() ? 'pass' : 'fail'}">
          ${this._overallPassed() ? '✓ CONFORME' : '✗ NON CONFORME'}
        </span>
      </div>
      <h4 style="font-size:12px;margin:8px 0 4px;color:var(--text-secondary);border-bottom:1px solid var(--border);padding-bottom:4px;">Apparecchiatura</h4>
      ${this._buildEquipmentTable()}
      <h4 style="font-size:12px;margin:12px 0 4px;color:var(--text-secondary);border-bottom:1px solid var(--border);padding-bottom:4px;">Informazioni controllo</h4>
      ${this._buildInfoTable()}
      <h4 style="font-size:12px;margin:12px 0 4px;color:var(--text-secondary);border-bottom:1px solid var(--border);padding-bottom:4px;">Parametri di analisi</h4>
      <div style="font-size:11px;color:var(--text-muted);padding:6px 0;">
        Tolleranza HU: ±40.0 HU &nbsp;|&nbsp; Scaling: ±1.0 mm &nbsp;|&nbsp; Spessore: ±1.0 mm (adattiva) &nbsp;|&nbsp; CNR soglia: 1.0 &nbsp;|&nbsp; Uniformità: ±5.0 HU
      </div>
    `;
    container.appendChild(headerCard);

    // ── Module cards with exclude checkboxes ─────────────────────────────
    const modules = AppState.moduleOrder.filter(m => m in AppState.results);
    for (const mod of modules) {
      const data = AppState.results[mod];
      if (!data || data.error) continue;
      container.appendChild(this._buildModuleCard(mod, data));
    }

    // ── Notes card ───────────────────────────────────────────────────────
    if (AppState.metaInfo.note) {
      const noteCard = this._createCard();
      noteCard.innerHTML = `
        <div class="report-card-header"><h3>📝 Note</h3></div>
        <p style="color:var(--text-secondary);font-size:13px;">${AppState.metaInfo.note}</p>`;
      container.appendChild(noteCard);
    }

    // ── Action buttons card ──────────────────────────────────────────────
    const actionsCard = this._createCard("grid-column: 1 / -1;");
    actionsCard.innerHTML = `
      <div style="display:flex;gap:12px;flex-wrap:wrap;justify-content:center;padding:8px;">
        <button class="btn btn-primary" id="btn-gen-html">📄 Genera Report HTML</button>
        <button class="btn btn-secondary" id="btn-save-db">💾 Salva nel Database</button>
        <button class="btn btn-secondary" id="btn-print">🖨 Stampa</button>
      </div>
      <div id="report-actions-status" style="text-align:center;margin-top:8px;font-size:12px;
        color:var(--text-muted);"></div>`;
    container.appendChild(actionsCard);

    // ── Multi-Thickness panel ────────────────────────────────────────────
    const mtCard = this._createCard("grid-column: 1 / -1;");
    mtCard.id = "multi-thickness-panel";
    mtCard.innerHTML = `
      <div class="report-card-header">
        <h3>📐 Multi-Spessore</h3>
        <button class="btn btn-secondary btn-sm" id="btn-add-thickness">+ Aggiungi serie per spessore</button>
      </div>
      <div id="mt-workflow" style="display:none;margin:12px 0;padding:12px;background:var(--bg-secondary);border-radius:var(--radius-sm);border:1px solid var(--border);">
        <div id="mt-step-folder">
          <label style="font-size:12px;color:var(--text-secondary);">Cartella serie assiale:</label>
          <div style="display:flex;gap:8px;margin-top:4px;">
            <input type="text" id="mt-folder-input" placeholder="Percorso cartella DICOM..." style="flex:1;padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);font-size:12px;background:var(--bg-primary);color:var(--text-primary);" />
            <button class="btn btn-secondary btn-sm" id="btn-mt-load">Carica</button>
          </div>
        </div>
        <div id="mt-step-params" style="display:none;margin-top:12px;">
          <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;">
            <div>
              <label style="font-size:11px;color:var(--text-muted);">Spessore nominale (mm)</label>
              <input type="number" id="mt-nominal" step="0.1" min="0.1" value="1.0" style="width:100%;padding:4px 6px;border:1px solid var(--border);border-radius:var(--radius-sm);font-size:12px;background:var(--bg-primary);color:var(--text-primary);" />
            </div>
            <div>
              <label style="font-size:11px;color:var(--text-muted);">Spacing R1 (mm)</label>
              <input type="number" id="mt-spacing-r1" step="0.01" value="1.0" style="width:100%;padding:4px 6px;border:1px solid var(--border);border-radius:var(--radius-sm);font-size:12px;background:var(--bg-primary);color:var(--text-primary);" />
            </div>
            <div>
              <label style="font-size:11px;color:var(--text-muted);">Spacing R2 (mm)</label>
              <input type="number" id="mt-spacing-r2" step="0.01" value="0.25" style="width:100%;padding:4px 6px;border:1px solid var(--border);border-radius:var(--radius-sm);font-size:12px;background:var(--bg-primary);color:var(--text-primary);" />
            </div>
          </div>
          <div id="mt-series-info" style="margin-top:8px;font-size:11px;color:var(--text-muted);"></div>
          <div style="margin-top:8px;display:flex;gap:8px;">
            <button class="btn btn-primary btn-sm" id="btn-mt-analyze">Analizza spessore</button>
            <button class="btn btn-secondary btn-sm" id="btn-mt-cancel">Annulla</button>
          </div>
        </div>
        <div id="mt-status" style="margin-top:8px;font-size:12px;"></div>
      </div>
      <div id="mt-buffer-table" style="margin-top:8px;"></div>
    `;
    container.appendChild(mtCard);

    // Bind action buttons
    document.getElementById("btn-gen-html")?.addEventListener("click", () => this.generateHtmlReport());
    document.getElementById("btn-save-db")?.addEventListener("click", () => this.saveToDatabase());
    document.getElementById("btn-print")?.addEventListener("click", () => window.print());

    // Bind multi-thickness buttons
    document.getElementById("btn-add-thickness")?.addEventListener("click", () => this._mtShowWorkflow());
    document.getElementById("btn-mt-load")?.addEventListener("click", () => this._mtLoadSeries());
    document.getElementById("btn-mt-analyze")?.addEventListener("click", () => this._mtAnalyze());
    document.getElementById("btn-mt-cancel")?.addEventListener("click", () => this._mtHideWorkflow());

    // Render existing buffer if any
    this._mtRenderBuffer();

    // Render MTF charts after DOM is ready
    setTimeout(() => {
      this._bindParamControls();
      document.querySelectorAll(".report-mtf-chart").forEach(el => {
        try {
          const freq = JSON.parse(el.dataset.freq || "[]");
          const mtf = JSON.parse(el.dataset.mtf || "[]");
          const mtf50 = parseFloat(el.dataset.mtf50 || 0);
          const mtf10 = parseFloat(el.dataset.mtf10 || 0);
          const perType = JSON.parse(el.dataset.pertype || "{}");
          if (freq.length > 2) {
            const chart = Charts.mtfChart({ freq, mtf, mtf50, mtf10, perType }, { freqUnit: "lp/mm" });
            if (chart) el.appendChild(chart);
          }
        } catch (e) { console.warn("MTF chart render error:", e); }
      });
    }, 50);
  },

  _buildInfoTable() {
    const m = AppState.metaInfo;
    return `<div class="report-kv-grid">
      <div class="kv-item"><span class="kv-lbl">Modello phantom</span><span class="kv-val">${AppState.phantomModel}</span></div>
      <div class="kv-item"><span class="kv-lbl">Tipo di controllo</span><span class="kv-val">${m.tipo_controllo || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Operatori</span><span class="kv-val">${m.operatori || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Presidio</span><span class="kv-val">${m.presidio || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Sala / TC</span><span class="kv-val">${m.sala || "—"}</span></div>
    </div>`;
  },

  _buildEquipmentTable() {
    const d = AppState.dicomMeta;
    if (!d) return "";
    return `<div class="report-kv-grid" style="margin-top:10px;">
      <div class="kv-item"><span class="kv-lbl">Produttore</span><span class="kv-val">${d.manufacturer || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Modello</span><span class="kv-val">${d.model || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Numero di serie</span><span class="kv-val">${d.serial_number || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Istituzione</span><span class="kv-val">${d.institution || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Sala / Stazione</span><span class="kv-val">${d.station || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Data esame DICOM</span><span class="kv-val">${d.study_date || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">kVp</span><span class="kv-val">${d.kvp || "—"} kV</span></div>
      <div class="kv-item"><span class="kv-lbl">Corrente tubo</span><span class="kv-val">${d.ma || "—"} mA</span></div>
      <div class="kv-item"><span class="kv-lbl">Tempo esposizione</span><span class="kv-val">${d.exposure_time || "—"} ms</span></div>
      <div class="kv-item"><span class="kv-lbl">Protocollo</span><span class="kv-val">${d.protocol || "—"}</span></div>
      <div class="kv-item"><span class="kv-lbl">Pixel Spacing</span><span class="kv-val">${d.pixel_spacing_mm || "—"} mm</span></div>
      <div class="kv-item"><span class="kv-lbl">Spessore strato</span><span class="kv-val">${d.slice_thickness_mm || "—"} mm</span></div>
    </div>`;
  },

  _buildModuleCard(mod, data) {
    const card = this._createCard();
    const passed = Step4._modulePassedOverall(data.results);
    const results = data.results || {};
    const sliceInfo = data.slice_info || {};

    // Slice metadata line (matching PDF: "Slice: I150  z=72.5 mm  Scala: HU")
    const sliceMeta = sliceInfo.filename
      ? `<div class="report-slice-meta">Slice: <code>${sliceInfo.filename || "—"}</code> &nbsp; z=${UI.fmt(sliceInfo.z, 1)} mm &nbsp; Scala: ${sliceInfo.is_hu ? "HU" : "0-255"}</div>`
      : "";

    card.innerHTML = `
      <div class="report-card-header">
        <div style="display:flex;align-items:center;gap:8px;">
          <label style="font-size:11px;cursor:pointer;" title="Includi/escludi dal report">
            <input type="checkbox" class="mod-include-chk" data-mod="${mod}" checked />
          </label>
          <h3>${UI.getModuleLabel(mod)}</h3>
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="status-badge-lg ${passed ? 'pass' : 'fail'}">
            ${passed ? '✓ PASS' : '✗ FAIL'}
          </span>
        </div>
      </div>
      ${sliceMeta}
      ${this._renderDetailedResults(mod, results)}
      ${data.overlay_image ? `<img src="data:image/png;base64,${data.overlay_image}"
        alt="${mod}" style="width:100%;border-radius:var(--radius-sm);margin-top:8px;" />` : ""}
    `;

    // Exclude checkbox handler
    const chk = card.querySelector(".mod-include-chk");
    if (chk) {
      chk.addEventListener("change", () => {
        if (chk.checked) this.excludedModules.delete(mod);
        else this.excludedModules.add(mod);
        card.style.opacity = chk.checked ? "1" : "0.4";
      });
    }

    return card;
  },

  _renderDetailedResults(mod, r) {
    // Attach module key so detail renderers can use it for param keys
    r._mod = mod;
    if (mod === "ctp682" || mod === "ctp404") return this._detailSensitometry(r);
    if (mod === "ctp712" || mod === "ctp486") return this._detailUniformity(r);
    if (mod === "ctp714" || mod === "ctp528") return this._detailResolution(r);
    if (mod === "ctp515") return this._detailLowContrast(r);
    if (mod === "ctp591") return this._detailCtp591(r);
    return `<table class="report-summary-table">
      <tr><td>Stato</td><td>${r.passed !== undefined ? (r.passed ? "PASS" : "FAIL") : "—"}</td></tr>
    </table>`;
  },

  _detailSensitometry(r) {
    const mod = r._mod || "ctp682"; // set by caller
    let html = "";
    // KV-grid summary with editable/excludable items
    let kvItems = "";
    if (r.phantom_center_rc) {
      const [cr, cc] = r.phantom_center_rc || [0, 0];
      kvItems += this._kvItemEditable(mod, "center", "Centro trovato", `row ${cr} col ${cc}`, { editable: false });
    }
    const linR2 = r.linearity_r2;
    const effR2 = r.eff_r_squared;
    if (r.linearity_passed !== undefined) {
      const r2str = linR2 ? ` (R²=${UI.fmt(linR2, 4)})` : "";
      kvItems += this._kvItemEditable(mod, "linearity", "Linearità HU", `${UI.passIcon(r.linearity_passed)}${r2str}`, { editable: false });
    }
    if (r.effective_kev) {
      const effR2str = effR2 ? UI.fmt(effR2, 4) : "—";
      kvItems += this._kvItemEditable(mod, "eff_kev", "Energia efficace fascio", `${r.effective_kev} keV (R²=${effR2str})`, { editable: false });
    }
    if (r.meas_thickness_mm) {
      kvItems += this._kvItemEditable(mod, "thickness_meas", "Spessore misurato", UI.fmt(r.meas_thickness_mm, 2), { editable: true, rawValue: UI.fmt(r.meas_thickness_mm, 2), suffix: " mm" });
    }
    if (r.thickness_nominal_mm || r.slice_thickness_mm) {
      const nom = r.thickness_nominal_mm || r.slice_thickness_mm || "—";
      kvItems += this._kvItemEditable(mod, "thickness_nom", "Spessore nominale", UI.fmt(nom, 1), { editable: false, suffix: " mm" });
      kvItems += this._kvItemEditable(mod, "thickness_pass", "Spessore", UI.passIcon(r.thickness_passed), { editable: false });
    }
    const ps = r.pixel_spacing_mm || r.scaling_measured_mm;
    if (ps) {
      kvItems += this._kvItemEditable(mod, "pixel_spacing", "Pixel Spacing (DICOM)", UI.fmt(ps, 4), { editable: false, suffix: " mm" });
    }
    if (r.bead_thickness_r1 > 0) {
      kvItems += this._kvItemEditable(mod, "bead_r1", `Bead Ramp 1 (${r.bead_n_peaks_r1 || "?"} picchi)`, UI.fmt(r.bead_thickness_r1, 2), { editable: true, rawValue: UI.fmt(r.bead_thickness_r1, 2), suffix: " mm" });
    }
    if (r.bead_thickness_r2 > 0) {
      kvItems += this._kvItemEditable(mod, "bead_r2", `Bead Ramp 2 (${r.bead_n_peaks_r2 || "?"} picchi)`, UI.fmt(r.bead_thickness_r2, 2), { editable: true, rawValue: UI.fmt(r.bead_thickness_r2, 2), suffix: " mm" });
    }
    if (kvItems) {
      html += `<div class="report-kv-grid">${kvItems}</div>`;
    }

    // Inserts table with per-row exclude checkbox
    if (r.inserts && r.inserts.length > 0) {
      html += `<h4 style="font-size:12px;margin:10px 0 4px;color:var(--text-secondary);">Valori ROI materiali</h4>`;
      html += `<table class="sensitometry-table" style="font-size:11px;">
        <thead><tr><th style="width:24px;"></th><th>Materiale</th><th>Nom. HU</th><th>Toll.</th><th>Misurato (HU)</th><th>Δ HU</th><th>Esito</th></tr></thead><tbody>`;
      for (let i = 0; i < r.inserts.length; i++) {
        const ins = r.inserts[i];
        const d = ins.delta_hu !== undefined ? ins.delta_hu : ((ins.mean_val||0) - (ins.nominal_hu||0));
        const tol = ins.hu_tolerance || 40;
        const paramKey = `${mod}.insert_${i}`;
        const excluded = this.paramOverrides[paramKey]?.excluded || false;
        const rowClass = excluded ? "row-excluded" : "";
        const checkedAttr = excluded ? "" : "checked";
        html += `<tr class="${rowClass}">
          <td><input type="checkbox" class="insert-include-chk" data-param="${paramKey}" ${checkedAttr} title="Includi nel report" /></td>
          <td>${ins.name||"—"}</td>
          <td>${UI.fmt(ins.nominal_hu,1)}</td>
          <td>±${UI.fmt(tol,0)}</td>
          <td>${UI.fmt(ins.mean_val,1)} HU</td>
          <td>${UI.fmt(Math.abs(d),1)}</td>
          <td>${UI.passIcon(ins.passed)}</td></tr>`;
      }
      html += `</tbody></table>`;
    }

    // PSF/MTF summary if available
    if (r.psf_mtf_50) {
      html += `<h4 style="font-size:12px;margin:10px 0 4px;color:var(--text-secondary);">PSF / MTF</h4>`;
      html += `<table class="report-summary-table"><tbody>`;
      html += `<tr><td>MTF50</td><td>${UI.fmt(r.psf_mtf_50 * 10, 2)} lp/cm</td></tr>`;
      if (r.psf_mtf_10) html += `<tr><td>MTF10</td><td>${UI.fmt(r.psf_mtf_10 * 10, 2)} lp/cm</td></tr>`;
      html += `</tbody></table>`;
      html += `<div class="report-mtf-chart" data-freq='${JSON.stringify(r.psf_mtf_freq || [])}'
        data-mtf='${JSON.stringify(r.psf_mtf_values || [])}'
        data-mtf50='${r.psf_mtf_50 || 0}' data-mtf10='${r.psf_mtf_10 || 0}'
        data-pertype='${JSON.stringify(r.psf_mtf_per_type || {})}'></div>`;
    }
    return html;
  },

  _detailUniformity(r) {
    const mod = r._mod || "ctp712";
    let html = `<div class="report-kv-grid">`;
    html += this._kvItemEditable(mod, "ui", "Uniformity Index (ROI)", `${UI.fmt(r.uniformity_index,1)} HU`, { editable: true, rawValue: UI.fmt(r.uniformity_index,1), suffix: " HU" });
    html += this._kvItemEditable(mod, "inu", "INU", `${UI.fmt(r.integral_non_uniformity,4)} %`, { editable: false });
    html += this._kvItemEditable(mod, "tol_ui", "Tolleranza UI", "±5.0 HU", { editable: false });
    if (r.dev_mean !== undefined) {
      html += this._kvItemEditable(mod, "dev_mean", "Dev. media centro-periferia", `${r.dev_mean >= 0 ? "+" : ""}${UI.fmt(r.dev_mean,2)} ± ${UI.fmt(r.dev_std,2)} HU`, { editable: false });
    }
    if (r.noise_mean !== undefined) {
      html += this._kvItemEditable(mod, "noise", "Noise (σ periferiche)", `${UI.fmt(r.noise_mean,2)} HU ${UI.passIcon(r.noise_passed)}`, { editable: true, rawValue: UI.fmt(r.noise_mean,2), suffix: " HU" });
    }
    if (r.mean_ct_center !== undefined) {
      html += this._kvItemEditable(mod, "mean_ct", "Mean CT# (centro)", `${UI.fmt(r.mean_ct_center,1)} HU ${UI.passIcon(r.mean_ct_passed)}`, { editable: true, rawValue: UI.fmt(r.mean_ct_center,1), suffix: " HU" });
    }
    html += `</div>`;

    // ROI detail table
    html += `<h4 style="font-size:12px;margin:10px 0 4px;color:var(--text-secondary);">Valori ROI</h4>`;
    const rois = ["roi_center","roi_top","roi_bottom","roi_right","roi_left"];
    html += `<table class="result-table" style="font-size:11px;">
      <thead><tr><th style="width:24px;"></th><th>ROI</th><th>Media ± std</th><th>Δ da centro</th></tr></thead><tbody>`;
    for (let i = 0; i < rois.length; i++) {
      const name = rois[i];
      const roi = r[name];
      if (roi) {
        const dev = name === "roi_center" ? "—" : `${((r.roi_center?.mean_val||0) - (roi.mean_val||0)).toFixed(1)}`;
        const paramKey = `${mod}.roi_${i}`;
        const excluded = this.paramOverrides[paramKey]?.excluded || false;
        const rowClass = excluded ? "row-excluded" : "";
        const checkedAttr = excluded ? "" : "checked";
        html += `<tr class="${rowClass}">
          <td><input type="checkbox" class="insert-include-chk" data-param="${paramKey}" ${checkedAttr} /></td>
          <td>${roi.name||name.replace("roi_","").charAt(0).toUpperCase()+name.replace("roi_","").slice(1)}</td>
          <td>${UI.fmt(roi.mean_val,1)} ± ${UI.fmt(roi.std_val,1)} HU</td>
          <td>${dev === "—" ? "—" : (dev >= 0 ? "+" : "") + dev}</td></tr>`;
      }
    }
    html += `</tbody></table>`;
    return html;
  },

  _detailResolution(r) {
    const mod = r._mod || "ctp714";
    let html = `<div class="report-kv-grid">`;
    if (r.max_visible_lp_cm !== undefined) {
      html += this._kvItemEditable(mod, "visible_lp", "Mire visibili (operatore)", r.max_visible_lp_cm, { editable: true, rawValue: r.max_visible_lp_cm, suffix: " lp/cm" });
    }
    if (r.best_freq_lp_cm) html += this._kvItemEditable(mod, "best_freq", "Best freq (auto)", `${UI.fmt(r.best_freq_lp_cm,1)} lp/cm`, { editable: false });
    if (r.recon_filter) html += this._kvItemEditable(mod, "filter", "Filtro/Protocollo", r.recon_filter, { editable: false });
    const d = AppState.dicomMeta;
    if (d && d.pixel_spacing_mm) {
      html += this._kvItemEditable(mod, "ps", "Pixel spacing", `${d.pixel_spacing_mm} mm`, { editable: false });
      const nyq = (0.5 / d.pixel_spacing_mm * 10).toFixed(1);
      html += this._kvItemEditable(mod, "nyquist", "Freq. di Nyquist", `${nyq} lp/cm`, { editable: false });
    }
    html += `</div>`;
    return html;
  },

  _detailLowContrast(r) {
    const mod = r._mod || "ctp515";
    let html = `<div class="report-kv-grid">`;
    if (r.n_visible !== undefined) html += this._kvItemEditable(mod, "n_visible", "Oggetti visibili", `${r.n_visible} / ${r.n_total||r.rois?.length||"?"}`, { editable: true, rawValue: r.n_visible });
    html += this._kvItemEditable(mod, "cnr_thr", "Soglia CNR", "1.0", { editable: false });
    if (r.d50_mm !== undefined && r.d50_mm !== null) {
      html += this._kvItemEditable(mod, "d50", "d50 (diam. min. rilevabile)", UI.fmt(r.d50_mm, 1), { editable: true, rawValue: UI.fmt(r.d50_mm, 1), suffix: " mm" });
    } else {
      html += this._kvItemEditable(mod, "d50", "d50 (diam. min. rilevabile)", "—", { editable: false });
    }
    if (r.cd_constant) html += this._kvItemEditable(mod, "cd_const", "Costante CD (k = C × D)", UI.fmt(r.cd_constant, 1), { editable: false });
    html += `</div>`;

    // Visible ROIs detail table
    if (r.rois && r.rois.length > 0) {
      const visibleRois = r.rois.filter(roi => (roi.cnr||0) >= 1.0);
      if (visibleRois.length > 0) {
        html += `<h4 style="font-size:12px;margin:10px 0 4px;color:var(--text-secondary);">Dettaglio ROI — solo oggetti visibili (CNR ≥ 1.0)</h4>`;
        html += `<table class="result-table" style="font-size:10px;">
          <thead><tr><th style="width:24px;"></th><th>Inserto</th><th>CNR</th><th>ΔHU/BG %</th><th>d' (Rose)</th><th>PC (erf)</th><th>Visibile</th></tr></thead><tbody>`;
        for (let i = 0; i < Math.min(visibleRois.length, 30); i++) {
          const roi = visibleRois[i];
          const manual = roi.manual ? " man." : "";
          const paramKey = `${mod}.lc_roi_${i}`;
          const excluded = this.paramOverrides[paramKey]?.excluded || false;
          const rowClass = excluded ? "row-excluded" : "";
          const checkedAttr = excluded ? "" : "checked";
          html += `<tr class="${rowClass}">
            <td><input type="checkbox" class="insert-include-chk" data-param="${paramKey}" ${checkedAttr} /></td>
            <td>${roi.name||"—"}${manual}</td>
            <td style="font-weight:600;color:var(--accent-green)">${UI.fmt(roi.cnr,2)}</td>
            <td>${roi.contrast_pct !== undefined ? (roi.contrast_pct >= 0 ? "+" : "") + UI.fmt(roi.contrast_pct,2) + "%" : "—"}</td>
            <td>${UI.fmt(roi.d_index,3)}</td>
            <td>${UI.fmt(roi.pc,3)}</td>
            <td>${UI.passIcon(true)}</td></tr>`;
        }
        html += `</tbody></table>`;
      }
    }
    return html;
  },

  _detailCtp591(r) {
    const mod = r._mod || "ctp591";
    let html = `<div class="report-kv-grid">`;
    if (r.psf_mtf50) html += this._kvItemEditable(mod, "mtf50", "MTF50", `${UI.fmt(r.psf_mtf50,3)} lp/mm ${UI.passIcon(r.psf_passed)}`, { editable: false });
    if (r.psf_mtf10) html += this._kvItemEditable(mod, "mtf10", "MTF10", `${UI.fmt(r.psf_mtf10,3)} lp/mm`, { editable: false });
    if (r.thickness_measured_mm) html += this._kvItemEditable(mod, "thickness_meas", "Spessore misurato", UI.fmt(r.thickness_measured_mm,2), { editable: true, rawValue: UI.fmt(r.thickness_measured_mm,2), suffix: " mm" });
    if (r.thickness_nominal_mm) html += this._kvItemEditable(mod, "thickness_nom", "Spessore nominale", UI.fmt(r.thickness_nominal_mm,2), { editable: false, suffix: " mm" });
    if (r.thickness_delta_pct) html += this._kvItemEditable(mod, "thickness_delta", "Deviazione", `${UI.fmt(r.thickness_delta_pct,1)}%`, { editable: false });
    html += `</div>`;
    return html;
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // ACTIONS
  // ═══════════════════════════════════════════════════════════════════════════

  async generateHtmlReport() {
    const statusEl = document.getElementById("report-actions-status");
    if (statusEl) statusEl.textContent = "Generazione report HTML…";
    UI.setStatus("Generazione report HTML…");

    // Get max_visible_lp_cm from resolution module results
    const resMod = AppState.results["ctp714"] || AppState.results["ctp528"];
    const maxLpCm = resMod?.results?.max_visible_lp_cm || null;
    const hospital = AppState.hospital || "mauriziano";

    // Collect parameter overrides (excluded params and edited values)
    const paramOverrides = {};
    for (const [key, val] of Object.entries(this.paramOverrides)) {
      if (val.excluded || val.value !== undefined) {
        paramOverrides[key] = val;
      }
    }

    try {
      const resp = await API.generateReport(
        AppState.outputDir || null,
        Array.from(this.excludedModules),
        maxLpCm,
        hospital,
        paramOverrides
      );
      if (statusEl) {
        statusEl.innerHTML = `✓ Report generato: <code style="font-size:11px;">${resp.html_path}</code>`;
        statusEl.style.color = "var(--accent-green)";
      }
      UI.setStatus(`✓ Report HTML salvato: ${resp.html_path}`);

      // Open in new tab if possible
      if (window.electronAPI && window.electronAPI.openFile) {
        window.electronAPI.openFile(resp.html_path);
      }
    } catch (err) {
      if (statusEl) {
        statusEl.textContent = `✗ Errore: ${err.message}`;
        statusEl.style.color = "var(--accent-red)";
      }
      UI.setStatus(`✗ Errore report: ${err.message}`);
    }
  },

  async saveToDatabase() {
    const statusEl = document.getElementById("report-actions-status");
    if (statusEl) statusEl.textContent = "Salvataggio nel database…";
    UI.setStatus("Salvataggio risultati…");

    try {
      const resp = await API.saveToDatabase();
      if (statusEl) {
        const msg = resp.controllo_id
          ? `✓ Salvato nel DB (ID: ${resp.controllo_id})`
          : `✓ ${resp.note || "Salvato"}`;
        statusEl.innerHTML = msg;
        statusEl.style.color = "var(--accent-green)";
      }
      UI.setStatus("✓ Risultati salvati");
    } catch (err) {
      if (statusEl) {
        statusEl.textContent = `✗ Errore: ${err.message}`;
        statusEl.style.color = "var(--accent-red)";
      }
      UI.setStatus(`✗ Errore salvataggio: ${err.message}`);
    }
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // MULTI-THICKNESS WORKFLOW
  // ═══════════════════════════════════════════════════════════════════════════

  _mtShowWorkflow() {
    const wf = document.getElementById("mt-workflow");
    if (wf) {
      wf.style.display = "block";
      document.getElementById("mt-step-folder").style.display = "block";
      document.getElementById("mt-step-params").style.display = "none";
      document.getElementById("mt-status").textContent = "";
    }
  },

  _mtHideWorkflow() {
    const wf = document.getElementById("mt-workflow");
    if (wf) wf.style.display = "none";
  },

  async _mtLoadSeries() {
    const folder = document.getElementById("mt-folder-input")?.value?.trim();
    if (!folder) {
      document.getElementById("mt-status").textContent = "⚠ Inserisci un percorso cartella";
      document.getElementById("mt-status").style.color = "var(--accent-yellow, #ca8a04)";
      return;
    }

    document.getElementById("mt-status").textContent = "Caricamento serie…";
    document.getElementById("mt-status").style.color = "var(--text-muted)";

    try {
      const resp = await API.loadAdditionalSeries(folder);
      AppState.additionalSeriesLoaded = true;
      AppState.additionalSeriesMeta = resp;

      // Mostra parametri
      document.getElementById("mt-step-params").style.display = "block";
      if (resp.nominal_thickness_mm > 0) {
        document.getElementById("mt-nominal").value = resp.nominal_thickness_mm;
      }
      const infoEl = document.getElementById("mt-series-info");
      infoEl.textContent = `✓ ${resp.n_slices} slice caricate — Serie: ${resp.series_description || "N/A"} — Nominale DICOM: ${resp.nominal_thickness_mm > 0 ? resp.nominal_thickness_mm + " mm" : "non disponibile"}`;
      infoEl.style.color = "var(--accent-green, #16a34a)";
      document.getElementById("mt-status").textContent = "";
    } catch (err) {
      document.getElementById("mt-status").textContent = `✗ ${err.message}`;
      document.getElementById("mt-status").style.color = "var(--accent-red, #dc2626)";
    }
  },

  async _mtAnalyze() {
    const nominal = parseFloat(document.getElementById("mt-nominal")?.value || "0");
    if (nominal <= 0) {
      document.getElementById("mt-status").textContent = "⚠ Spessore nominale deve essere > 0";
      document.getElementById("mt-status").style.color = "var(--accent-yellow, #ca8a04)";
      return;
    }

    const spacingR1 = parseFloat(document.getElementById("mt-spacing-r1")?.value || "1.0");
    const spacingR2 = parseFloat(document.getElementById("mt-spacing-r2")?.value || "0.25");

    document.getElementById("mt-status").textContent = "Analisi spessore in corso…";
    document.getElementById("mt-status").style.color = "var(--text-muted)";

    try {
      const resp = await API.analyzeAdditionalThickness({
        nominal_thickness_mm: nominal,
        spacing_r1_mm: spacingR1,
        spacing_r2_mm: spacingR2,
      });

      AppState.thicknessBuffer.push(resp.entry);
      this._mtHideWorkflow();
      this._mtRenderBuffer();

      document.getElementById("mt-status").textContent = "";
      UI.setStatus(`✓ Spessore misurato: ${resp.entry.measured_mm} mm (${resp.entry.passed ? "PASS" : "FAIL"})`);
    } catch (err) {
      document.getElementById("mt-status").textContent = `✗ ${err.message}`;
      document.getElementById("mt-status").style.color = "var(--accent-red, #dc2626)";
    }
  },

  _mtRenderBuffer() {
    const container = document.getElementById("mt-buffer-table");
    if (!container) return;

    if (AppState.thicknessBuffer.length === 0) {
      container.innerHTML = `<p style="font-size:11px;color:var(--text-muted);text-align:center;padding:8px;">Nessuna misura aggiuntiva. Clicca "Aggiungi serie" per verificare lo spessore su altri protocolli.</p>`;
      return;
    }

    const globalPassed = AppState.thicknessBuffer.every(e => e.passed);
    let rows = "";
    for (const e of AppState.thicknessBuffer) {
      const sign = (e.measured_mm - e.nominal_mm) >= 0 ? "+" : "";
      const delta = (e.measured_mm - e.nominal_mm).toFixed(2);
      rows += `<tr>
        <td>${e.index + 1}</td>
        <td style="max-width:140px;overflow:hidden;text-overflow:ellipsis;">${e.series_description || "—"}</td>
        <td>${e.nominal_mm.toFixed(2)}</td>
        <td>${e.measured_mm.toFixed(2)}</td>
        <td>${sign}${delta}</td>
        <td>±${e.tolerance_mm.toFixed(1)}</td>
        <td><span class="status-badge-sm ${e.passed ? 'pass' : 'fail'}">${e.passed ? '✓' : '✗'}</span></td>
        <td><button class="btn-icon-sm mt-remove-btn" data-idx="${e.index}" title="Rimuovi">×</button></td>
      </tr>`;
    }

    container.innerHTML = `
      <table class="result-table" style="font-size:11px;width:100%;">
        <thead><tr><th>#</th><th>Serie</th><th>Nom.</th><th>Mis.</th><th>Δ</th><th>Toll.</th><th>Esito</th><th></th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      <div style="margin-top:6px;font-size:12px;font-weight:600;color:${globalPassed ? 'var(--accent-green,#16a34a)' : 'var(--accent-red,#dc2626)'};">
        Esito globale: ${globalPassed ? '✓ PASS' : '✗ FAIL'} (${AppState.thicknessBuffer.length} misure)
      </div>
    `;

    // Bind remove buttons
    container.querySelectorAll(".mt-remove-btn").forEach(btn => {
      btn.addEventListener("click", async () => {
        const idx = parseInt(btn.dataset.idx);
        try {
          await API.deleteThicknessEntry(idx);
          AppState.thicknessBuffer = AppState.thicknessBuffer.filter((_, i) => i !== idx);
          // Re-index
          AppState.thicknessBuffer.forEach((e, i) => e.index = i);
          this._mtRenderBuffer();
        } catch (err) {
          console.warn("Remove thickness entry failed:", err);
        }
      });
    });
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // HELPERS
  // ═══════════════════════════════════════════════════════════════════════════

  _createCard(style = "") {
    const card = document.createElement("div");
    card.className = "report-card";
    if (style) card.style.cssText = style;
    return card;
  },

  _overallPassed() {
    for (const mod of Object.keys(AppState.results)) {
      if (this.excludedModules.has(mod)) continue;
      const data = AppState.results[mod];
      if (data && data.results && !Step4._modulePassedOverall(data.results)) {
        return false;
      }
    }
    return true;
  },
};
