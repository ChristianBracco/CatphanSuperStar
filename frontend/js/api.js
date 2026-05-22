/**
 * api.js — HTTP client per il backend FastAPI
 */
"use strict";

const API = {
  baseUrl: "http://127.0.0.1:8700",

  async fetch(path, opts = {}) {
    const url = `${this.baseUrl}${path}`;
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
  },

  get(path) {
    return this.fetch(path);
  },

  post(path, body) {
    return this.fetch(path, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  // ── Endpoints ──────────────────────────────────────────────────────────

  health() {
    return this.get("/health");
  },

  browseFolder(path = "") {
    return this.get(`/browse-folder?path=${encodeURIComponent(path)}`);
  },

  loadDicom(inputDir, phantomModel = null) {
    return this.post("/load-dicom", {
      input_dir: inputDir,
      phantom_model: phantomModel === "auto" ? null : phantomModel,
    });
  },

  getSlices() {
    return this.get("/slices");
  },

  getSliceImage(idx, wl = 40, ww = 400, size = 0) {
    return this.get(`/slice-image/${idx}?wl=${wl}&ww=${ww}&size=${size}`);
  },

  getThumbnails(wl = 40, ww = 400, size = 128) {
    return this.get(`/slice-thumbnails?wl=${wl}&ww=${ww}&size=${size}`);
  },

  assignSlices(referenceIdx = 0, phantomModel = null) {
    return this.post("/assign-slices", {
      reference_idx: referenceIdx,
      phantom_model: phantomModel,
    });
  },

  assignSlicesManual(assignments) {
    return this.post("/assign-slices-manual", { assignments });
  },

  analyzeModule(module, kwargs = null) {
    return this.post("/analyze", { module, kwargs });
  },

  analyzeAll() {
    return this.post("/analyze-all", {});
  },

  setMetaInfo(info) {
    return this.post("/meta-info", info);
  },

  getModuleConfig(phantomModel) {
    return this.get(`/module-config/${encodeURIComponent(phantomModel)}`);
  },

  getDicomMeta() {
    return this.get("/dicom-meta");
  },

  previewRoi(module, wl = 40, ww = 400) {
    return this.get(`/preview-roi/${module}?wl=${wl}&ww=${ww}`);
  },

  generateReport(outputDir = null, excludedModules = [], maxVisibleLpCm = null, hospital = null, paramOverrides = null) {
    return this.post("/generate-report", {
      output_dir: outputDir,
      excluded_modules: excludedModules,
      max_visible_lp_cm: maxVisibleLpCm,
      hospital: hospital,
      param_overrides: paramOverrides || {},
    });
  },

  saveToDatabase() {
    return this.post("/save-to-database", {});
  },

  getPixelValue(module, row, col) {
    return this.get(`/pixel-value/${module}?row=${row}&col=${col}`);
  },

  measureRoi(module, row, col, radiusPx = 4) {
    return this.get(`/measure-roi/${module}?row=${row}&col=${col}&radius_px=${radiusPx}`);
  },

  measureDistance(module, r1, c1, r2, c2) {
    return this.get(`/measure-distance/${module}?r1=${r1}&c1=${c1}&r2=${r2}&c2=${c2}`);
  },

  getRoiPositions(module) {
    return this.get(`/roi-positions/${module}`);
  },
};
