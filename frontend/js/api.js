/**
 * api.js — HTTP client per il backend FastAPI
 */
"use strict";

const API = {
  baseUrl: window.location.protocol === "file:" ? "http://127.0.0.1:8700" : window.location.origin,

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

  pickFolder(purpose, initialPath) {
    return this.post("/pick-folder", { purpose, initial_path: initialPath });
  },

  loadDicom(inputDir, phantomModel = null, seriesUid = null) {
    return this.post("/load-dicom", {
      input_dir: inputDir,
      phantom_model: phantomModel === "auto" ? null : phantomModel,
      series_uid: seriesUid,
    });
  },

  scanSeries(inputDir) {
    return this.post("/scan-series", { input_dir: inputDir });
  },

  getSlices() {
    return this.get("/slices");
  },

	getSliceImage(idx, wl = null, ww = null, size = 0) {

	  let url = `/slice-image/${idx}?size=${size}`;

	  if (wl !== null && wl !== undefined) {
		url += `&wl=${wl}`;
	  }

	  if (ww !== null && ww !== undefined) {
		url += `&ww=${ww}`;
	  }

	  return this.get(url);
	},

	getThumbnails(wl = null, ww = null, size = 128) {

	  let url = `/slice-thumbnails?size=${size}`;

	  if (wl !== null && wl !== undefined) {
		url += `&wl=${wl}`;
	  }

	  if (ww !== null && ww !== undefined) {
		url += `&ww=${ww}`;
	  }

	  return this.get(url);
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

  analyzeModule(module, kwargs = null, sliceKey = undefined) {
    return this.post("/analyze", { module, kwargs, slice_key: sliceKey });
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

previewRoi(module, wl = null, ww = null) {

  let url = `/preview-roi/${module}`;

  const params = [];

  if (wl !== null && wl !== undefined) {
    params.push(`wl=${wl}`);
  }

  if (ww !== null && ww !== undefined) {
    params.push(`ww=${ww}`);
  }

  if (params.length > 0) {
    url += `?${params.join("&")}`;
  }

  return this.get(url);
},

  generateReport(outputDir = null, excludedModules = [], maxVisibleLpCm = null, hospital = null, paramOverrides = null, exportPdf = false) {
    return this.post("/generate-report", {
      output_dir: outputDir,
      excluded_modules: excludedModules,
      max_visible_lp_cm: maxVisibleLpCm,
      hospital: hospital,
      param_overrides: paramOverrides || {},
      export_pdf: exportPdf,
    });
  },

  saveToDatabase() {
    return this.post("/save-to-database", {});
  },

  saveMainState() {
    return this.post("/save-main-state", {});
  },

  restoreMainState() {
    return this.post("/restore-main-state", {});
  },

  // ── Multi-Thickness endpoints ─────────────────────────────────────────

  loadAdditionalSeries(inputDir) {
    return this.post("/load-additional-series", { input_dir: inputDir });
  },

  analyzeAdditionalThickness(params) {
    return this.post("/analyze-additional-thickness", params);
  },

  getThicknessBuffer() {
    return this.get("/thickness-buffer");
  },

  deleteThicknessEntry(index) {
    return this.fetch(`/thickness-buffer/${index}`, { method: "DELETE" });
  },

  getAdditionalSeriesImage(sliceIdx, wl = null, ww = null, size = 0) {
    let url = `/additional-series-image/${sliceIdx}?size=${size}`;
    if (wl !== null) url += `&wl=${wl}`;
    if (ww !== null) url += `&ww=${ww}`;
    return this.get(url);
  },

  getPixelValue(module, row, col) {
    return this.get(`/pixel-value/${module}?row=${row}&col=${col}`);
  },

  measureRoi(module, row, col, radiusPx = 4, material = null, huProfile = null) {
    const materialQuery = material ? `&material=${encodeURIComponent(material)}` : "";
    const profileQuery = huProfile ? `&hu_profile=${encodeURIComponent(huProfile)}` : "";
    return this.get(`/measure-roi/${module}?row=${row}&col=${col}&radius_px=${radiusPx}${materialQuery}${profileQuery}`);
  },

  measureDistance(module, r1, c1, r2, c2) {
    return this.get(`/measure-distance/${module}?r1=${r1}&c1=${c1}&r2=${r2}&c2=${c2}`);
  },

  getRoiPositions(module, huProfile = null) {
    const query = huProfile ? `?hu_profile=${encodeURIComponent(huProfile)}` : "";
    return this.get(`/roi-positions/${module}${query}`);
  },

  getRampProfile(module, rect, spacingZMm = 1.0, threshold = 0.5) {
    return this.post(`/ramp-profile/${module}`, {
      rect,
      spacing_z_mm: spacingZMm,
      threshold,
    });
  },
};
